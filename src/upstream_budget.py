"""Meter the official worker's HTTP attempts in the original project's ledger."""
import fcntl
import hashlib
import json
import os
import re
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import httpx
from dotenv import dotenv_values

from src.model import (BUDGET, CONTEXT_LIMIT, INPUT_CACHE_HIT, INPUT_CACHE_MISS,
                       EXCEPTION_RESERVE, MODEL, OUTPUT, SHARED_ROOT, URL, append_event)

# Complete shared-ledger prefix at the December 2 authorization, including outstanding holds.
ARCHIVE_BYTES = 12_168_893
ARCHIVE_SHA256 = "25eadc44db3cdff5deef16804fb1ca5f62159c3a24c9c4878ea6655c86d14b3a"
PREFIX = "context_integrity/"
STAGE_LIMITS = {"p0": 0, "p1": 800_000_000, "p2": 4_000_000_000,
                "p3": 3_000_000_000, "p4": 3_000_000_000, "p5": 1_000_000_000}
MAX_OUTPUT = 2048


class MeterError(RuntimeError):
    pass


def shared_files():
    project = SHARED_ROOT
    ledger = project / "artifacts/raw/api_costs.jsonl"
    with ledger.open("rb") as fd:
        if hashlib.sha256(fd.read(ARCHIVE_BYTES)).hexdigest() != ARCHIVE_SHA256:
            raise MeterError("Shared ledger does not have its verified archive prefix.")
    return ledger, project / ".env"


@contextmanager
def locked(path, *, write=False):
    with path.open("r+" if write else "r", encoding="utf-8") as fd:
        fcntl.flock(fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        yield fd


def records(fd):
    rows = {}
    for line in fd:
        event = json.loads(line)
        rid = event["request_id"]
        if rid not in rows and event["status"] != "reserved":
            raise MeterError("Ledger has an event without an initial reservation.")
        row = rows.setdefault(rid, {})
        row.update(event)
        amount = row["amount_nano_usd"]
        if type(amount) is not int or amount < 0:
            raise MeterError("Cannot establish the cost of a ledger event.")
    return rows.values()


def summary(rows):
    settled = Counter()
    outstanding = Counter()
    for row in rows:
        counter = settled if row["status"] in ("settled_peak_price", "rejected") else outstanding
        counter["attempts"] += 1
        counter["amount"] += row["amount_nano_usd"]
    return {
        "settled_or_rejected": settled["attempts"], "settled_nano_usd": settled["amount"],
        "open_attempts": outstanding["attempts"], "held_nano_usd": outstanding["amount"],
        "available_nano_usd": BUDGET - settled["amount"] - outstanding["amount"],
    }


def credential(env_file):
    return (os.getenv("DEEPSEEK_API_KEY") or
            dotenv_values(env_file, interpolate=False).get("DEEPSEEK_API_KEY") or "").strip()


def preflight():
    path, env_file = shared_files()
    with locked(path) as fd:
        rows = list(records(fd))
    snapshot = summary(rows)
    stages = {k: summary([r for r in rows if r.get("purpose", "").startswith(f"{PREFIX}{k}/")])
              for k in STAGE_LIMITS}
    for k, stage in stages.items():
        stage["limit_nano_usd"] = STAGE_LIMITS[k]
        stage["available_nano_usd"] = STAGE_LIMITS[k] - stage["settled_nano_usd"] - stage["held_nano_usd"]
    return {**snapshot, "limit_nano_usd": BUDGET, "exception_reserve_nano_usd": EXCEPTION_RESERVE,
            "routine_available_nano_usd": snapshot["available_nano_usd"] - EXCEPTION_RESERVE,
            "stages": stages, "deepseek_credential_present": bool(credential(env_file))}


def cell_usage():
    """Sanitized per-cell metrics from official and comparator dispatches on this branch."""
    path, _ = shared_files()
    result = {}
    with locked(path) as fd:
        for row in records(fd):
            purpose = row.get("purpose", "")
            if not purpose.startswith(PREFIX):
                continue
            cell = result.setdefault(purpose[len(PREFIX):], {
                "attempts": 0, "settled": 0, "open": 0, "settled_nano_usd": 0,
                "held_nano_usd": 0, "input_tokens": 0, "output_tokens": 0,
                "cache_hit_tokens": 0, "models": set(), "fingerprints": set(),
            })
            cell["attempts"] += 1
            if row["status"] == "settled_peak_price":
                cell["settled"] += 1
                cell["settled_nano_usd"] += row["amount_nano_usd"]
                usage = row["usage"]
                cell["input_tokens"] += usage["prompt_tokens"]
                cell["output_tokens"] += usage["completion_tokens"]
                cell["cache_hit_tokens"] += usage["prompt_cache_hit_tokens"]
                cell["models"].add(row["model"])
                if row.get("system_fingerprint"):
                    cell["fingerprints"].add(row["system_fingerprint"])
            else:
                cell["open"] += 1
                cell["held_nano_usd"] += row["amount_nano_usd"]
    for cell in result.values():
        cell["models"] = sorted(cell["models"])
        cell["fingerprints"] = sorted(cell["fingerprints"])
    return result


def stage_for(purpose):
    if not isinstance(purpose, str) or not purpose.startswith(PREFIX):
        raise MeterError("Dispatch requires a study phase and stable cell identifier.")
    parts = purpose[len(PREFIX):].split("/", 1)
    if (len(parts) != 2 or parts[0] not in STAGE_LIMITS or
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,145}", parts[1])):
        raise MeterError("Unknown study phase or malformed cell identifier.")
    return parts[0]


def reserve(path, purpose, amount, max_calls):
    stage = stage_for(purpose)
    if type(amount) is not int or amount <= 0 or type(max_calls) is not int or max_calls <= 0:
        raise MeterError("A positive integer reservation and call limit are required.")
    with locked(path, write=True) as fd:
        used = 0
        attempts = 0
        stage_used = 0
        for row in records(fd):
            used += row["amount_nano_usd"]
            if row.get("purpose", "").startswith(f"{PREFIX}{stage}/"):
                stage_used += row["amount_nano_usd"]
            if row.get("purpose") == purpose:
                attempts += 1
                if row["status"] != "settled_peak_price":
                    raise MeterError("This cell has a previous unresolved or rejected dispatch.")
        if attempts >= max_calls:
            raise MeterError("Cell dispatch limit reached.")
        if used + amount > BUDGET:
            raise MeterError("Project hard limit cannot cover this reservation.")
        if used + amount > BUDGET - EXCEPTION_RESERVE:
            raise MeterError("Routine allowance exhausted. The exception reserve is protected.")
        if stage_used + amount > STAGE_LIMITS[stage]:
            raise MeterError("Stage allowance cannot cover this reservation.")
        rid = uuid4().hex
        append_event(fd, request_id=rid, purpose=purpose, status="reserved", amount_nano_usd=amount)
    return rid


def record(path, rid, status, **fields):
    with locked(path, write=True) as fd:
        append_event(fd, request_id=rid, status=status, **fields)


def charge(data, cap):
    if data.get("model") != MODEL:
        raise MeterError("Unpriced or missing provider response identity.")
    usage = data["usage"]
    inp, out = usage["prompt_tokens"], usage["completion_tokens"]
    hit = usage.get("prompt_cache_hit_tokens", 0)
    if not (all(type(v) is int for v in (inp, out, hit)) and
            0 <= hit <= inp <= CONTEXT_LIMIT and 0 <= out <= cap):
        raise MeterError("Provider usage missing or outside reserved limits.")
    amount = hit * INPUT_CACHE_HIT + (inp - hit) * INPUT_CACHE_MISS + out * OUTPUT
    return amount, dict(prompt_tokens=inp, completion_tokens=out, prompt_cache_hit_tokens=hit)


class LedgerTransport(httpx.BaseTransport):
    """One reservation immediately before each synchronous, non-retrying wire dispatch."""

    def __init__(self, inner, path, purpose, max_calls, max_output_tokens):
        if type(max_calls) is not int or max_calls <= 0:
            raise ValueError("Expected a positive call limit.")
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= MAX_OUTPUT:
            raise ValueError("Expected a positive bounded output limit.")
        if not isinstance(purpose, str) or not purpose or len(purpose) > 160:
            raise ValueError("Use a short, non-secret experiment cell label.")
        self.inner = inner
        self.path = path
        self.purpose = PREFIX + purpose
        stage_for(self.purpose)
        self.max_calls = max_calls
        self.max_output = max_output_tokens

    def handle_request(self, request):
        if request.method != "POST" or str(request.url) != URL:
            raise MeterError("Unexpected provider endpoint or HTTP method.")
        body = json.loads(request.read())
        allowed = {"model", "messages", "temperature", "max_tokens", "thinking",
                   "tools", "tool_choice", "response_format"}
        if set(body) - allowed or body.get("model") != MODEL:
            raise MeterError("Unsupported request fields or unpriced model.")
        if any(tool.get("type") != "function" for tool in body.get("tools", [])):
            raise MeterError("Only local simulation function tools are allowed.")
        if not isinstance(body.get("messages"), list) or any(
            not isinstance(m, dict) or (m.get("content") is not None and
                                        not isinstance(m["content"], str))
            for m in body["messages"]
        ):
            raise MeterError("Only inline text histories are priced.")
        if body.get("thinking", {"type": "disabled"}) != {"type": "disabled"}:
            raise MeterError("Expected non-thinking model mode.")
        body["thinking"] = {"type": "disabled"}
        cap = body.get("max_tokens")
        if type(cap) is not int or not 1 <= cap <= self.max_output:
            raise MeterError("Absent or out-of-protocol output limit.")
        headers = request.headers.copy()
        headers.pop("content-length", None)
        wire = httpx.Request("POST", URL, headers=headers, json=body, extensions=request.extensions)
        upper = CONTEXT_LIMIT * INPUT_CACHE_MISS + cap * OUTPUT
        rid = reserve(self.path, self.purpose, upper, self.max_calls)
        try:
            response = self.inner.handle_request(wire)
            try:
                response.read()
                if response.status_code != 200:
                    raise MeterError(f"Provider HTTP {response.status_code}")
                data = response.json()
                amount, usage = charge(data, cap)
            finally:
                response.close()
        except Exception as error:
            record(self.path, rid, "unconfirmed_transport", error_type=type(error).__name__,
                   http_status=response.status_code if "response" in locals() else None)
            # No provider error body, prompt, endpoint query or credentials in worker logs.
            raise MeterError("Provider request unconfirmed. Reservation retained.") from None
        record(self.path, rid, "settled_peak_price", amount_nano_usd=amount, usage=usage,
               model=data["model"], response_id=data.get("id"), created=data.get("created"),
               system_fingerprint=data.get("system_fingerprint"))
        # Return a buffered response to the pinned upstream HTTP parser.
        return httpx.Response(200, content=response.content, headers={"Content-Type": "application/json"})

    def close(self):
        self.inner.close()


def make_http_client(purpose, *, max_calls, max_output_tokens=MAX_OUTPUT):
    """Host-side client for native function calling or the official REPL client."""
    path, env_file = shared_files()
    key = credential(env_file)
    if not key:
        raise MeterError("DeepSeek credential missing.")
    wire = httpx.HTTPTransport(retries=0, trust_env=False)
    transport = LedgerTransport(wire, path, purpose, max_calls, max_output_tokens)
    return httpx.Client(transport=transport, headers={"Authorization": f"Bearer {key}"},
                        follow_redirects=False, trust_env=False, timeout=120.0)


def make_client(purpose, *, max_calls, max_output_tokens=MAX_OUTPUT):
    """Use only in the trusted broker. Keep upstream's chat serialization and parsing."""
    from interventionbench.models.api import OpenAICompatibleClient
    client = OpenAICompatibleClient(base_url="https://api.deepseek.com", api_key="",
                                    model=MODEL, max_retries=0)
    client._http.close()
    client._http = make_http_client(purpose, max_calls=max_calls, max_output_tokens=max_output_tokens)
    # The official client builds its own authorization header.
    client.api_key = client._http.headers["Authorization"].removeprefix("Bearer ")
    return client


if __name__ == "__main__":
    print(json.dumps(preflight(), indent=2))
