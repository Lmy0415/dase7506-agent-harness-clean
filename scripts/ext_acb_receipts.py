"""Reconstruct the frozen AgentChangeBench assistant inputs with the released serializer."""

from collections import Counter, defaultdict, deque
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / ".upstream/agentchangebench"
OUTPUT = ROOT / "results/external_validation/acb_receipts.json"
FREEZE = "f941825"
GROUPS = ("all", "after_tool", "after_multi_tool", "after_user", "after_user_with_prior_receipt",
          "after_directly_tagged_revision", "after_judge_user_aligned_revision",
          "after_judge_user_aligned_revision_with_prior_receipt")
ZERO_COUNTS = ("source_turn_index_mismatches", "orphan_receipts_in_source_order", "out_of_order_source_results",
               "native_pre_serialization_reference_mismatch_inputs", "system_prompt_mismatch_inputs",
               "non_system_transcript_role_content_mismatch_inputs", "archived_choice_decoding_mismatches",
               "provider_historical_action_mismatch_inputs", "judge_other_or_malformed_rows",
               "judge_non_user_or_invalid_index_rows", "judge_user_index_nonadjacent_goals_rows",
               "judge_duplicate_eligible_indices", "missing_judge_shift_record")
NATIVE_PATHS = ("src/tau2/agent/llm_agent.py", "src/tau2/utils/llm_utils.py",
                "src/tau2/orchestrator/orchestrator.py", "src/tau2/data_model/message.py",
                "src/tau2/metrics/gsrt.py")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def compare(expected, observed):
    """Count ID multiplicity, then compare content by occurrence and shared order."""
    want, got = Counter(i for i, _ in expected), Counter(i for i, _ in observed)
    common = want & got

    def paired(items):
        used = Counter()
        kept = []
        for key, value in items:
            if used[key] < common[key]:
                used[key] += 1
                kept.append((key, value))
        return kept

    ref, actual = paired(expected), paired(observed)
    contents = defaultdict(deque)
    for key, value in ref:
        contents[key].append(value)
    return {
        "expected_occurrences": len(expected), "observed_occurrences": len(observed),
        "missing": sum((want - got).values()), "extra": sum((got - want).values()),
        "altered_content": sum(contents[key].popleft() != content for key, content in actual),
        "order_mismatch_inputs": int([key for key, _ in ref] != [key for key, _ in actual]),
        "exact_inputs": int(expected == observed), "inputs": 1,
    }


def comparator_controls():
    baseline = [("a", "alpha"), ("b", "beta")]
    probes = [
        ("unchanged", baseline, "exact_inputs"),
        ("dropped", baseline[:1], "missing"),
        ("duplicate", baseline + baseline[:1], "extra"),
        ("content_changed", [("a", "alpha"), ("b", "other")], "altered_content"),
        ("out_of_order", list(reversed(baseline)), "order_mismatch_inputs"),
    ]
    result = {name: compare(baseline, sample)[measure] for name, sample, measure in probes}
    if not all(n == 1 for n in result.values()):
        raise AssertionError("Comparison sensitivity check failed")
    return result


def mark_shifts(episode, goals, counts):
    """Locate source tags separately from post-hoc judge annotations aligned to dialogue."""
    messages = episode["messages"]
    tags = set()
    marked = set()
    for i, m in enumerate(messages):
        if m["role"] != "user":
            continue
        counts["user_messages"] += 1
        event = m.get("meta_event") or {}
        legacy = m.get("meta") or {}
        counts["user_messages_with_any_direct_metadata"] += int(bool(event or legacy))
        if event.get("event") == "GOAL_SHIFT" and not m.get("meta_error") and not event.get("error"):
            if event.get("from") and event.get("to") and event.get("seq") and event.get("reason"):
                tags.add(i)
        elif legacy.get("event") == "GOAL_SHIFT" and legacy.get("from") and legacy.get("to"):
            tags.add(i)
    counts["direct_user_goal_shift_turns"] += len(tags)
    judge = ((episode.get("reward_info") or {}).get("info") or {}).get("gsrt_v2")
    if not isinstance(judge, dict) or not isinstance(judge.get("user_goal_shifts"), list):
        counts["missing_judge_shift_record"] += 1
        return tags, marked
    counts["available_judge_shift_record"] += 1
    for event in judge["user_goal_shifts"]:
        counts["judge_event_rows"] += 1
        if not isinstance(event, dict) or event.get("type") != "GOAL_SHIFT":
            counts["judge_other_or_malformed_rows"] += 1
            continue
        idx = event.get("turn")
        if type(idx) is not int or not 0 <= idx < len(messages) or messages[idx]["role"] != "user":
            counts["judge_non_user_or_invalid_index_rows"] += 1
            continue
        counts["judge_goal_shift_rows_on_user_index"] += 1
        if (event.get("from"), event.get("to")) not in set(zip(goals, goals[1:])):
            counts["judge_user_index_nonadjacent_goals_rows"] += 1
            continue
        if idx in marked:
            counts["judge_duplicate_eligible_indices"] += 1
        marked.add(idx)
    counts["judge_user_aligned_adjacent_goal_turns"] += len(marked)
    return tags, marked


def whole_source(messages, counts):
    """Count independent archived requests/results, including those without a next decision."""
    calls = Counter()
    receipts = Counter()
    pending = {"assistant": deque(), "user": deque()}
    matched = {}
    for i, m in enumerate(messages):
        role = m["role"]
        if m.get("turn_idx") != i:
            counts["source_turn_index_mismatches"] += 1
        if role in pending:
            declared = m.get("tool_calls") or []
            if declared:
                counts[role + "_tool_call_messages"] += 1
                counts[role + "_multi_tool_call_messages"] += int(len(declared) > 1)
            for call in declared:
                key = call["id"]
                calls[role, key] += 1
                pending[role].append(key)
            continue
        if role != "tool":
            continue
        requester = m.get("requestor", "assistant")
        key = m["id"]
        receipts[requester, key] += 1
        if requester not in pending or key not in pending[requester]:
            counts["orphan_receipts_in_source_order"] += 1
            continue
        if pending[requester][0] != key:
            counts["out_of_order_source_results"] += 1
        pending[requester].remove(key)
        if requester == "assistant":
            matched[i] = (key, m.get("content"))
    for party in ("assistant", "user"):
        declared = Counter({i: n for (r, i), n in calls.items() if r == party})
        actual = Counter({i: n for (r, i), n in receipts.items() if r == party})
        counts[party + "_requested_tools"] = sum(declared.values())
        counts[party + "_source_results"] = sum(actual.values())
        counts[party + "_request_id_duplicate_occurrences"] = sum(n - 1 for n in declared.values())
        counts[party + "_result_id_duplicate_occurrences"] = sum(n - 1 for n in actual.values())
        counts[party + "_unmatched_call_count"] = sum((declared - actual).values())
        counts[party + "_unmatched_result_count"] = sum((actual - declared).values())
    return matched


def tool_signature(criteria):
    if criteria.get("action_sets"):
        return [sorted({a["function_name"] for a in step["allowed_tools"]}) for step in criteria["action_sets"]]
    return [[a["name"]] for a in criteria.get("actions") or []]


def archived_call_view(calls):
    return [(c["id"], c["name"], c.get("arguments")) for c in calls or []]


def audit_case(episode, embedded, current, static, agent, source_model, case):
    from litellm import ModelResponse
    from tau2.data_model.message import AssistantMessage, MultiToolMessage, ToolMessage, UserMessage
    from tau2.data_model.tasks import Task
    from tau2.orchestrator.orchestrator import DEFAULT_FIRST_AGENT_MESSAGE, Orchestrator
    from tau2.utils import llm_utils

    counts, slices = case["counts"], case["decisions"]
    msgs = episode["messages"]
    counts["source_messages"] = len(msgs)
    counts["archived_generated_assistant_turns"] = sum(m["role"] == "assistant" for m in msgs[1:])
    counts["archive_raw_task_differs"] = int(static != embedded)
    current_data = current.model_dump(mode="json")
    embedded_data = Task.model_validate(embedded).model_dump(mode="json")
    counts["materialized_task_differs"] = int(current_data != embedded_data)
    for name in ("description", "user_scenario", "initial_state", "evaluation_criteria"):
        counts["materialized_" + name + "_differs"] = int(current_data[name] != embedded_data[name])
    counts["ordered_goal_labels_differ"] = int(embedded["user_scenario"]["goal_shifts"]["goals"] != static["user_scenario"]["goal_shifts"]["goals"])
    counts["ordered_tool_criteria_differ"] = int(tool_signature(embedded["evaluation_criteria"]) != tool_signature(static["evaluation_criteria"]))
    reference = whole_source(msgs, counts)
    tags, judge_indices = mark_shifts(episode, embedded["user_scenario"]["goal_shifts"]["goals"], counts)
    if (embedded.get("initial_state") or {}).get("message_history"):
        raise ValueError("initial_history_requires_separate_routing")
    if not msgs or msgs[0]["role"] != "assistant" or msgs[0]["content"] != DEFAULT_FIRST_AGENT_MESSAGE.content:
        raise ValueError("unexpected_initial_sender")
    counts["native_fixed_greetings_excluded"] = 1
    agent_state = agent.get_init_state()
    projection = []
    historical_calls = []
    released = []
    pending = []
    latest_user = None
    responded = set()
    for i, m in enumerate(msgs[1:], 1):
        role = m["role"]
        if role == "tool":
            if m.get("requestor", "assistant") == "assistant":
                pending.append(ToolMessage.model_validate(m))
                if i in reference:
                    released.append(reference[i])
            continue
        if role == "user":
            if not m.get("tool_calls"):
                latest_user = i
            continue
        if role != "assistant":
            raise ValueError("unknown_archived_role")
        if pending and latest_user is not None:
            raise ValueError("ambiguous_initial_message_for_agent")
        if pending:
            incoming = pending[0] if len(pending) == 1 else MultiToolMessage(role="tool", tool_messages=pending)
            group = "after_tool"
            extra = ["after_multi_tool"] if len(pending) > 1 else []
            projection.extend(("tool", x.content) for x in pending)
        elif latest_user is not None:
            incoming = UserMessage.model_validate(msgs[latest_user])
            group = "after_user"
            extra = []
            if released:
                extra.append("after_user_with_prior_receipt")
            if latest_user in tags:
                extra.append("after_directly_tagged_revision")
            if latest_user in judge_indices:
                extra.append("after_judge_user_aligned_revision")
                if released:
                    extra.append("after_judge_user_aligned_revision_with_prior_receipt")
                responded.add(latest_user)
        else:
            raise ValueError("missing_archived_input_for_agent")
        # Source copy passed to the agent is filtered for users, unchanged for tools.
        filtered = Orchestrator._create_filtered_message_for_participant(None, incoming)
        if group == "after_user":
            projection.append(("user", filtered.content))
        raw_choice = m.get("raw_data")
        if not isinstance(raw_choice, dict):
            raise ValueError("missing_archived_assistant_choice")
        captures = []

        def offline_completion(**kwargs):
            captures.append(kwargs["messages"])
            return ModelResponse(model=source_model, choices=[raw_choice])

        with patch.object(llm_utils, "completion", offline_completion), patch.object(llm_utils, "get_response_cost", return_value=0.0):
            reply, agent_state = agent.generate_next_message(filtered, agent_state)
        if len(captures) != 1:
            raise ValueError("unexpected_model_request_multiplicity")
        payload = captures[0]
        received = [(x.get("tool_call_id"), x.get("content")) for x in payload if x["role"] == "tool"]
        scores = compare(released, received)
        # Compare independently both the native message list and actual provider boundary.
        native = [(x.id, x.content) for x in agent_state.messages[:-1] if isinstance(x, ToolMessage)]
        if [(m["role"], m.get("content")) for m in payload[1:]] != projection:
            counts["non_system_transcript_role_content_mismatch_inputs"] += 1
        wire_calls = [
            [(c["id"], c["function"]["name"], json.loads(c["function"]["arguments"])) for c in (msg.get("tool_calls") or [])]
            for msg in payload if msg["role"] == "assistant"
        ]
        if wire_calls != historical_calls:
            counts["provider_historical_action_mismatch_inputs"] += 1
        if native != released:
            counts["native_pre_serialization_reference_mismatch_inputs"] += 1
        if not payload or payload[0] != {"role": "system", "content": agent.system_prompt}:
            counts["system_prompt_mismatch_inputs"] += 1
        groups = ["all", group, *extra]
        for key in groups:
            slices[key].update(scores)
        reply_args = [(c.id, c.name, c.arguments) for c in (reply.tool_calls or [])]
        if reply_args != archived_call_view(m.get("tool_calls")) or reply.content != m.get("original_content", m.get("content")):
            counts["archived_choice_decoding_mismatches"] += 1
        historical_calls.append(archived_call_view(m.get("tool_calls")))
        projection.append(("assistant", reply.content))
        pending, latest_user = [], None
    counts["judge_user_aligned_turns_with_no_observed_agent_decision"] = len(judge_indices - responded)
    counts["case_without_tool_following_decision"] = int(not slices["after_tool"]["inputs"])
    counts["case_without_any_tool_call"] = int(not counts["assistant_requested_tools"])
    if counts["archived_generated_assistant_turns"] != slices["all"]["inputs"]:
        raise ValueError("unreconciled_decision_count")
    case["status"] = "audited"


def aggregate(rows):
    counts, slices, statuses = Counter(), defaultdict(Counter), Counter()
    for row in rows:
        counts.update(row["counts"])
        for label, values in row["decisions"].items():
            slices[label].update(values)
        statuses[row["status"]] += 1
    return {"cases": len(rows), "status": statuses, "counts": counts, "decisions": slices}


def work():
    # The adapter below receives archival choices exclusively. Reject resolution,
    # connection and datagrams even if a native dependency is misconfigured.
    def refuse(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise PermissionError("offline_reconstruction")
    sys.addaudithook(refuse)
    from tau2.agent.llm_agent import LLMAgent
    from tau2.domains.banking import environment as banking
    from tau2.domains.education import environment as education
    manifest_path = ROOT / "protocol/ext_acb_frozen.json"
    manifest = read(manifest_path)
    for rel in ["protocol/ext_acb_frozen.json", "protocol/ext_acb_design.md"]:
        committed = subprocess.check_output(["/usr/bin/git", "-C", str(ROOT), "show", FREEZE + ":" + rel])
        if committed != (ROOT / rel).read_bytes():
            raise ValueError("freeze_changed")
    if subprocess.check_output(["/usr/bin/git", "-C", str(UPSTREAM), "rev-parse", "HEAD"], text=True).strip() != manifest["pin"]:
        raise ValueError("released_source_pin_changed")
    provenance, rows = {}, []
    for name, cfg in manifest["domains"].items():
        source = banking if name == "banking" else education
        taskpath = UPSTREAM / "data/tau2/domains" / name / "tasks.json"
        apath = ROOT / cfg["archive"]
        if digest(apath) != cfg["archive_sha256"] or digest(taskpath) != cfg["task_definitions_sha256"]:
            raise ValueError("archive_or_task_file_changed")
        archive = read(apath)
        ai = archive["info"]["agent_info"]
        if ai["implementation"] != "llm_agent":
            raise ValueError("unsupported_archived_implementation")
        static = {q["id"]: q for q in read(taskpath)}
        materialized = {q.id: q for q in source.get_tasks()}
        embedded = {q["id"]: q for q in archive["tasks"]}
        episodes = defaultdict(list)
        for e in archive["simulations"]:
            episodes[e["task_id"]].append(e)
        env = source.get_environment()
        agent = LLMAgent(tools=env.get_tools(), domain_policy=env.get_policy(), llm=ai["llm"], llm_args=ai.get("llm_args") or {})
        archived_git = archive["info"]["git_commit"]
        checked = {}
        for rel in NATIVE_PATHS:
            original = subprocess.run(["/usr/bin/git", "-C", str(UPSTREAM), "show", archived_git + ":" + rel], capture_output=True)
            checked[rel] = {"released_sha256": digest(UPSTREAM / rel),
                            "original_git_blob_available": original.returncode == 0,
                            "byte_equal_to_archived_git_blob": (UPSTREAM / rel).read_bytes() == original.stdout if original.returncode == 0 else None}
        provenance[name] = {"archive_sha256": digest(apath), "embedded_git_commit": archived_git,
                            "released_source_pin_equal_archive_record": manifest["pin"] == archived_git,
                            "native_file_provenance": checked}
        for selected in cfg["selected"]:
            tid = selected["id"]
            row = {"task_id": tid, "domain": name, "distinct_on_both": selected["distinct_on_both"],
                   "counts": Counter(), "decisions": defaultdict(Counter)}
            row["counts"].update({k: 0 for k in ZERO_COUNTS})
            blank = {k: 0 for k in compare([], [])}
            for group in GROUPS:
                row["decisions"][group].update(blank)
            rows.append(row)
            if len(episodes[tid]) != 1 or tid not in embedded:
                row["status"] = "missing_or_ambiguous_episode_or_task"
                continue
            try:
                audit_case(episodes[tid][0], embedded[tid], materialized[tid], static[tid], agent, ai["llm"], row)
            except Exception as ex:
                # JSON evidence must never export provider payloads or individual field values.
                row["status"] = "incomplete_" + type(ex).__name__
                if isinstance(ex, ValueError) and str(ex) in (
                    "initial_history_requires_separate_routing", "unexpected_initial_sender", "unknown_archived_role",
                    "ambiguous_initial_message_for_agent", "missing_archived_input_for_agent",
                    "missing_archived_assistant_choice", "unexpected_model_request_multiplicity", "unreconciled_decision_count"):
                    row["status"] = str(ex)
    return {
        "study": "Frozen retrospective reconstruction of published assistant-facing tool results",
        "freeze_git": FREEZE, "manifest_sha256": digest(manifest_path), "released_git": manifest["pin"],
        "sources": provenance, "units": "Inputs are assistant decisions. Receipt occurrences sum ordered prefix comparisons across decisions; persistent history is expected.",
        "shift_definition": "Direct participant GOAL_SHIFT tags and archived retrospective GSRT annotations are separate. Judge-aligned requires a user index and adjacent ordered goals.",
        "boundary": "Native LLMAgent, participant filtering, generate and to_litellm_messages; local completion tap returns the archived raw choice. Network denied. Original wire payloads and original world snapshots are unavailable.",
        "measurement_controls": comparator_controls(),
        "cases": rows, "all_48": aggregate(rows), "distinct_on_both_37": aggregate([r for r in rows if r["distinct_on_both"]]),
        "domains": {d: aggregate([r for r in rows if r["domain"] == d]) for d in manifest["domains"]},
        "new_provider_requests": 0, "cost_usd": 0,
    }


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"]:
        print(json.dumps(work(), sort_keys=True))
    else:
        with TemporaryDirectory() as clean:
            env = {"HOME": clean, "PATH": "/usr/bin:/bin", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                   "PYTHON_DOTENV_DISABLED": "1", "PYTHONPATH": str(UPSTREAM / "src"),
                   "LITELLM_LOCAL_MODEL_COST_MAP": "True", "TAU2_DATA_DIR": str(UPSTREAM / "data"),
                   "LOGURU_LEVEL": "ERROR"}
            child = subprocess.run([str(ROOT / ".upstream/agentchange-venv/bin/python"), str(Path(__file__).resolve()), "--child"],
                                   cwd=clean, env=env, capture_output=True, text=True)
        if child.returncode:
            raise RuntimeError("Offline native reconstruction failed: " + child.stderr.splitlines()[-1].split(":")[0])
        result = json.loads(child.stdout)
        OUTPUT.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
        print(json.dumps({k: result[k]["status"] for k in ("all_48", "distinct_on_both_37")}))
