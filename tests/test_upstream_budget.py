import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from src import upstream_budget as budget


BODY = {"model": budget.MODEL, "messages": [{"role": "user", "content": "private test text"}],
        "max_tokens": 2048, "temperature": 0.0}
RESPONSE = {"model": budget.MODEL, "choices": [{"message": {"content": "test"}}],
            "usage": {"prompt_tokens": 100, "prompt_cache_hit_tokens": 20, "completion_tokens": 8}}


def harness(path, callback, calls=2, purpose="sample"):
    path.touch(exist_ok=True)
    transport = budget.LedgerTransport(httpx.MockTransport(callback), path, purpose, calls, 2048)
    return httpx.Client(transport=transport, headers={"Authorization": "Bearer local-test-secret"})


def balances(path):
    with budget.locked(path) as fd:
        return budget.summary(budget.records(fd))


def test_native_parser(path, monkeypatch):
    from interventionbench.models.base import ChatMessage

    def handler(request):
        assert json.loads(request.content)["thinking"] == {"type": "disabled"}
        assert balances(path)["held_nano_usd"] == 317_030_400
        return httpx.Response(200, json=RESPONSE)

    test_client = harness(path, handler)
    monkeypatch.setattr(budget, "make_http_client", lambda *a, **kw: test_client)
    client = budget.make_client("sample", max_calls=2)
    r = client.chat([ChatMessage(role="user", content="private test text")], max_tokens=2048,
                    temperature=0.0)
    assert r.content == "test" and r.usage["completion_tokens"] == 8
    assert balances(path)["settled_nano_usd"] == 33_720
    assert balances(path)["held_nano_usd"] == 0
    assert "private test text" not in path.read_text() and "local-test-secret" not in path.read_text()


@pytest.fixture
def path(tmp_path):
    return tmp_path / "ledger.jsonl"


@pytest.mark.parametrize("changes", [
    {"model": "unpriced"}, {"max_tokens": None}, {"max_tokens": 2049}, {"stream": True},
    {"tools": [{"type": "web_search"}]}, {"thinking": {"type": "enabled"}},
    {"messages": [{"role": "user", "content": [{"type": "image_url"}]}]},
])
def test_invalid_body_never_dispatches(path, changes):
    client = harness(path, lambda req: pytest.fail("unexpected dispatch"))
    with pytest.raises(budget.MeterError):
        client.post(budget.URL, json={**BODY, **changes})
    assert not path.read_text()


@pytest.mark.parametrize("mode", ["timeout", "retryable_http", "absent_usage", "model_mismatch"])
def test_uncertain_charge_held_and_retry_blocked(path, mode):
    attempts = []

    def handler(request):
        attempts.append(True)
        if mode == "timeout":
            raise httpx.ReadTimeout("private test text")
        if mode == "retryable_http":
            return httpx.Response(503, text="private test text")
        return httpx.Response(200, json=({"model": budget.MODEL} if mode == "absent_usage"
                                        else {**RESPONSE, "model": "unpriced"}))

    for _ in range(2):
        with pytest.raises(budget.MeterError) as err:
            harness(path, handler).post(budget.URL, json=BODY)
        assert "private test text" not in str(err.value)
    assert len(attempts) == 1
    assert balances(path)["held_nano_usd"] == 317_030_400


def test_cap_atomic_across_two_cells(path):
    amount = budget.CONTEXT_LIMIT * budget.INPUT_CACHE_MISS + 2048 * budget.OUTPUT
    path.write_text(json.dumps({"request_id": "earlier", "status": "reserved",
                                "amount_nano_usd": budget.BUDGET-amount}) + "\n")

    def dispatch(cell):
        try:
            return budget.reserve(path, cell, amount, 2)
        except budget.MeterError:
            return None

    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(dispatch, ["first", "second"]))
    assert sum(x is not None for x in ids) == 1
    assert balances(path)["available_nano_usd"] == 0


def test_dispatch_limit_persists(path):
    client = harness(path, lambda _: httpx.Response(200, json=RESPONSE), calls=1)
    client.post(budget.URL, json={**BODY, "tools": [{"type": "function", "function": {"name": "read"}}]})
    with pytest.raises(budget.MeterError, match="dispatch limit"):
        client.post(budget.URL, json=BODY)
    assert balances(path)["settled_or_rejected"] == 1
