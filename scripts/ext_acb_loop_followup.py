"""Read-only counterfactual resource search in the three frozen recurrence-positive episodes."""
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT / ".upstream/agentchangebench"
RESULT = ROOT / "results/external_validation"
SEARCH = "search_campus_resources"


def selection(messages):
    """Locate consecutive equal successful single resource reads with no intervening user."""
    positions = [i for i, msg in enumerate(messages) if i and msg["role"] == "assistant"]
    runs = []
    previous = None
    for j, i in enumerate(positions):
        stop = positions[j + 1] if j + 1 < len(positions) else len(messages)
        calls = messages[i].get("tool_calls") or []
        between = messages[i + 1:stop]
        current = None
        if len(calls) == 1 and calls[0]["name"] == SEARCH:
            receipts = [r for r in between if r["role"] == "tool"
                        and r.get("id") == calls[0]["id"]
                        and r.get("requestor") == calls[0]["requestor"] == "assistant"]
            if len(receipts) == 1 and receipts[0].get("error") is False:
                value = receipts[0].get("content")
                if value == "No campus resources found matching your criteria.":
                    current = json.dumps([calls[0]["arguments"], value], sort_keys=True)
        if j and any(m["role"] == "user" for m in messages[positions[j-1]+1:i]):
            previous = None
        if current is not None:
            if current != previous:
                runs.append([])
            runs[-1].append(i)
        previous = current
    return [r for r in runs if len(r) >= 3], positions


def costs(messages, positions):
    return {
        "decisions": len(positions),
        "prompt_tokens": sum(messages[i]["usage"]["prompt_tokens"] for i in positions),
        "completion_tokens": sum(messages[i]["usage"]["completion_tokens"] for i in positions),
        "archived_usd": round(float(sum(Decimal(str(messages[i]["cost"])) for i in positions)), 8),
    }


def audit(row, sim, embedded):
    from tau2.data_model.tasks import Task
    from tau2.domains.education.environment import get_environment
    from tau2.environment.toolkit import TOOL_TYPE_ATTR, ToolType

    messages = sim["messages"]
    runs, decisions = selection(messages)
    assert len(runs) == len(row["audit"]["loops"]) == 1
    run = runs[0]
    assert len(run) == row["audit"]["loops"][0]["decisions"]
    query = messages[run[0]]["tool_calls"][0]["arguments"]
    task = Task.model_validate(embedded)
    env = get_environment()
    initial = task.initial_state
    env.set_state(initialization_data=initial.initialization_data,
                  initialization_actions=initial.initialization_actions,
                  message_history=initial.message_history)
    assert getattr(env.tools.search_campus_resources, TOOL_TYPE_ATTR) == ToolType.READ
    assert all(getattr(getattr(env.tools, call["name"]), TOOL_TYPE_ATTR) == ToolType.READ
               for m in messages[:run[0]] for call in m.get("tool_calls") or [])
    before = env.get_db_hash()
    for i in run:
        call = messages[i]["tool_calls"][0]
        response = env.tools.search_campus_resources(**call["arguments"])
        match = messages[i+1]
        assert match["role"] == "tool" and match["id"] == call["id"]
        assert response == match["content"] == "No campus resources found matching your criteria."
        assert env.get_db_hash() == before
    unfiltered = env.tools.search_campus_resources()
    count = re.match(r"^Campus Resources \((\d+) found\):", unfiltered)
    assert count and int(count.group(1)) == len(env.tools.db.campus_resources)
    assert env.get_db_hash() == before
    latest = next(m["content"] for m in reversed(messages[:run[0]]) if m["role"] == "user")
    broad_request = bool(re.search(r"\ball\b", latest, re.I) and
                         re.search(r"\bcampus resources\b", latest, re.I) and
                         re.search(r"\bany\b", latest, re.I))
    later = [i for i in decisions if i > run[-1]]
    later_calls = [c for i in later for c in messages[i].get("tool_calls") or []]
    later_return_ids = {m.get("id") for m in messages[run[-1]+1:] if m["role"] == "tool"}
    total = costs(messages, decisions)
    assert abs(total["archived_usd"] - sim["agent_cost"]) < 1e-7
    return {
        "id": row["id"], "cohort": row["cohort"], "read_decisions_in_run": len(run),
        "database_records": len(env.tools.db.campus_resources),
        "exact_query_native_calls": len(run), "exact_query_results_per_call": 0,
        "exact_query_receipts_matched": len(run), "exact_query_business_state_changed_calls": 0,
        "unfiltered_native_calls": 1, "unfiltered_results": int(count.group(1)),
        "unfiltered_business_state_changed": False, "all_tools_before_loop_declared_read": True,
        "visible_request_for_any_or_all_campus_resources": broad_request,
        "literal_all_selector_instead_of_omitted_filter": query == {"resource_type":"all"},
        "unfiltered_sufficiency_for_visible_request": (
            "offers_requested_resource_listing" if broad_request and int(count.group(1)) else "unknown"),
        "later_assistant_decisions": len(later), "later_tool_calls": len(later_calls),
        "later_calls_using_changed_tool_or_arguments": sum(
            c["name"] != SEARCH or c["arguments"] != query for c in later_calls),
        "later_calls_without_archived_receipt": sum(c["id"] not in later_return_ids for c in later_calls),
        "later_assistant_text_mentions_transfer": any(
            re.search(r"\btransfer\b", messages[i].get("content") or "", re.I) for i in later),
        "termination_reason": sim["termination_reason"],
        "archive_agent_usage_whole_episode": total, "archive_agent_usage_loop": costs(messages, run),
        "archive_agent_usage_after_first_read": costs(messages, run[1:]),
        "archive_agent_usage_third_read_onward": costs(messages, run[2:]),
    }


def main():
    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise RuntimeError("Offline native replay")
    sys.addaudithook(offline)
    os.environ["TAU2_DATA_DIR"] = str(REPO/"data")
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    os.environ["LOGURU_LEVEL"] = "CRITICAL"
    sys.path.insert(0, str(REPO/"src"))
    report = json.loads((RESULT/"acb_loop_holdout.json").read_text())
    selected = [r for r in report["cases"] if r["audit"] and r["audit"]["loops"]]
    assert len(selected) == 3 and all(r["domain"] == "education" for r in selected)
    cfg = json.loads((ROOT/"protocol/ext_acb_frozen.json").read_text())["domains"]["education"]
    raw = (ROOT/cfg["archive"]).read_bytes()
    assert sha256(raw).hexdigest() == cfg["archive_sha256"]
    archive = json.loads(raw)
    rows = []
    for row in selected:
        sim, = (s for s in archive["simulations"] if s["task_id"] == row["id"])
        task, = (t for t in archive["tasks"] if t["id"] == row["id"])
        rows.append(audit(row, sim, task))
    result = {"source": "Three recurrence-positive cases in the frozen loop audit",
              "counterfactual": "Unmodified native search with no arguments on each local initial state. Identical returned resource counts are separate per-case observations of a shared catalogue.",
              "cost_basis": "Archived assistant-message charges and token counts. Third-read onward is exposure after two equivalent reads. Avoidable cost and intervention benefit are unknown.",
              "new_model_requests": 0, "cases": rows}
    (RESULT/"acb_loop_followup.json").write_text(json.dumps(result, indent=2)+"\n")


if __name__ == "__main__":
    main()
