"""Recompute P3 descriptive measures from all 72 archived formal cells; export counts only."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path

from scripts.context_p3_replay import RAW, ROOT, classify, sha
from scripts.upstream_usage import simulator_logs

DEST = ROOT / "results/context_integrity"
KINDS = ("read", "documentation", "authentication", "completion", "other_non_get")


def table(name, rows):
    with (DEST / name).open("w", newline="") as handle:
        keys = list(dict.fromkeys(k for r in rows for k in r))
        writer = csv.DictWriter(handle, fieldnames=keys, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def integer(s):
    return int(s) if s != "" else None


def main(archive):
    tables = ROOT / "results/upstream_baseline"
    with (tables / "trace_manifest.csv").open() as fd:
        traces = {r["cell"]: r for r in csv.DictReader(fd)}
    with (tables / "cells.csv").open() as fd:
        cells = [r for r in csv.DictReader(fd) if r["cohort"] == "formal"]
    results, blocks = [], []
    for cell in cells:
        arm, idx, condition = (cell[key] for key in ("arm", "intervention_idx", "condition"))
        key = f"formal-79583cbd612c/{arm}/{idx}/{condition}"
        trace = traces[key]
        file = archive / trace["local_result"]
        if sha(file.read_bytes()) != trace["sha256"]:
            raise ValueError("Frozen original result hash mismatch")
        r = json.loads(file.read_text())
        t, row = r["trajectory"], {k: cell[k] for k in
                                   ("family_id","intervention_idx","type","arm","condition","status","pass")}
        md = t["metadata"]
        for k in ("input_tokens", "output_tokens", "settled_nano_usd", "simulator_dispatches_total",
                  "simulator_dispatches_new", "new_auto_login_dispatches", "new_function_calls"):
            row[k] = integer(cell[k])
        row["model_requests"] = r["broker_chat_requests"]
        if row["model_requests"] != int(cell["settled"]):
            raise ValueError("Historical request and ledger counts disagree")
        if arm == "H":
            attr = json.loads((RAW / idx / condition / "attribution.json").read_text())
            if not attr["endpoints_agree"] or attr["preexisting"] != 0:
                raise ValueError("Replay has unmatched endpoints or unexpected initialization requests")
            n_replay = sum(bool(s.get("metadata", {}).get("replay") and s["metadata"].get("has_code"))
                           for s in t["steps"] if s["role"] == "assistant")
            logs = simulator_logs(file.parent, t["task_ref"], t["intervention_idx"], condition)
            row["api_log_sha256"] = sha((logs/"api_calls.jsonl").read_bytes())
            row["environment_io_sha256"] = sha((logs/"environment_io.md").read_bytes())
            counts = Counter(classify(r) for r in map(json.loads, (logs/"api_calls.jsonl").read_text().splitlines()))
            if sum(counts.values()) != row["simulator_dispatches_total"]:
                raise ValueError("Archived totals disagree")
            if len(attr["blocks"]) != int(cell["python_blocks_total"]):
                raise ValueError("Replay and historical REPL counts disagree")
            fresh_dispatches = 0
            replayed_counts = Counter()
            for b in attr["blocks"]:
                replay = b["block"] <= n_replay
                fresh_dispatches += b["dispatches"] if not replay else 0
                replayed_counts.update(b["kinds"])
                blocks.append(dict(intervention_idx=idx, condition=condition, repl_block=b["block"],
                                   replay=int(replay), dispatches=b["dispatches"],
                                   **{k: b["kinds"].get(k,0) for k in KINDS}))
            if fresh_dispatches != row["simulator_dispatches_new"] or replayed_counts != counts:
                raise ValueError("Recorded first-chat count or endpoint categories disagree")
            row.update({k: counts[k] for k in KINDS})
            row["repl_blocks"] = len(attr["blocks"])
            row["multi_dispatch_blocks"] = sum(b["dispatches"] > 1 for b in attr["blocks"])
            row["max_dispatches_one_block"] = max(b["dispatches"] for b in attr["blocks"])
            row["native_budget_stop"] = int(any(s.get("metadata", {}).get("budget_exceeded")
                                                for s in t["steps"]))
        else:
            turn_path = file.parent / "partial_turns.json"
            row["native_turns_sha256"] = sha(turn_path.read_bytes())
            turns = json.loads(turn_path.read_text())
            many = [t for t in turns if len(t["assistant"].get("tool_calls", [])) > 1]
            if any(len(t.get("events", [])) != len(t["assistant"]["tool_calls"]) or
                   any(e.get("http_status") != 400 or
                       e.get("response",{}).get("error") != "Send one tool call with JSON arguments."
                       for e in t["events"]) for t in many):
                raise ValueError("A proposed multicall was not rejected by the inherited single-call guard")
            row["multi_call_rejected_turns"] = len(many)
            row["multi_call_rejected_proposals"] = sum(len(t["events"]) for t in many)
            row["native_budget_stop"] = int(md["stop_reason"] in {"model_call_limit","model_token_or_call_limit"})
        results.append(row)
    if len(results) != 72 or len({r["family_id"] for r in results}) != 12:
        raise ValueError("Historical denominator mismatch")
    DEST.mkdir(exist_ok=True, parents=True)
    table("p3_historical_cells.csv", results)
    table("p3_historical_h_blocks.csv", blocks)
    for arm in ("H","custom"):
        sub = [r for r in results if r["arm"] == arm]
        ns = ("model_requests","simulator_dispatches_total","simulator_dispatches_new","native_budget_stop",
              "new_auto_login_dispatches","new_function_calls","multi_call_rejected_turns",
              "multi_call_rejected_proposals")
        print(arm,{k: sum(r[k] for r in sub if r.get(k) is not None) for k in ns})
    for label, sub in (("all", blocks), ("new", [b for b in blocks if not b["replay"]])):
        print(label,len(sub),sum(b["dispatches"] >1 for b in sub),max(b["dispatches"] for b in sub),
              {k:sum(b[k] for b in sub) for k in KINDS})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ROOT.parent / "upstream-harness-baseline")
    main(parser.parse_args().archive)
