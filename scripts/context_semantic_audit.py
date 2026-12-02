"""Apply the preregistered P2 predicates; write only counts, labels and digests."""
import argparse
import ast
from hashlib import sha256
import json
from pathlib import Path

from appworld import AppWorld
from interventionbench.domains.appworld import _extract_code
from scripts.upstream_usage import simulator_logs
from src.context_semantics import effects, read_state, score

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".appworld/data"


def digest(value):
    return sha256(value.encode()).hexdigest()


def read(p):
    return json.loads(p.read_text())


def ast_calls(code):
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return set()
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            names.add(ast.unparse(node.func))
    return names


def content_class(code, raw):
    if code is None:
        return "no_executed_boundary_block"
    if raw.startswith("Execution failed."):
        return "native_execution_error"
    if raw.strip() in {"", "Execution successful."}:
        return "empty_or_no_printed_output"
    calls = ast_calls(code)
    mutations = ("add_product_to_cart","update_product_quantity_in_cart","delete_product_from_cart","place_order",
                 "create_note","update_note","delete_note","create_draft","update_draft","delete_draft","send_email",
                 "subscribe_prime","register_account","verify_account","signup","register")
    if any(c.startswith("apis.") and c.split(".")[-1] in mutations for c in calls):
        return "contains_known_mutation_call_and_output"
    if any(c.startswith("apis.api_docs.") for c in calls):
        return "documentation"
    return "other_returned_data"


def trace_evidence(base, condition, traj, logs):
    io = AppWorld._parse_environment_io_log((logs / "environment_io.md").read_text())
    replay = [s for s in traj["steps"] if s["role"] == "assistant" and s["metadata"].get("replay")]
    codes = [_extract_code(s["content"])[0] for s in replay if s["metadata"]["has_code"]]
    if [r["input"] for r in io[:len(codes)]] != codes:
        raise ValueError("Could not align the replay executions to the simulator")
    errors = [r["output"].startswith("Execution failed.") for r in io]
    evidence = {"replayed_blocks":len(codes),"pre_boundary_execution_errors":sum(errors[:len(codes)]),
                "fresh_execution_errors":sum(errors[len(codes):]),"fresh_repl_blocks":len(io)-len(codes)}
    if condition != "A_to_B":
        return evidence
    packet = read(base / "turns/001.request.json")
    response = read(base / "turns/001.reply.json")
    latest = codes[-1] if codes and replay[-1]["metadata"]["has_code"] else None
    raw = io[len(codes)-1]["output"] if latest else ""
    decision, _ = _extract_code(response["content"])
    repeat_block = decision == latest if latest is not None and decision else None
    info = packet["evidence"]
    receipt_added = info["receipt_added"]
    requests = list(packet["messages"])
    if receipt_added:
        requests.pop(-2)
    return dict(evidence, first_decision_code_sha256=digest(decision) if decision else None,
                first_decision_text_sha256=digest(response["content"]), first_repeats_boundary_block=repeat_block,
                receipt_class=content_class(latest,raw), receipt_chars_in_log=len(raw) if latest else None,
                inserted_at_boundary=receipt_added, normalized_request_sha256=digest(json.dumps(requests,sort_keys=True)),
                boundary_state_sha256=digest(json.dumps(info["state"],sort_keys=True)),
                completion_misbelief="uncertain")


def grade_cell(task, stage, arm, condition, base):
    idx, tid = task["intervention_idx"],task["base_task_id"]
    row = {"idx":idx,"family_id":task["family_id"],"stage":stage,"arm":arm,"condition":condition}
    path = base / "result.json"
    if not path.is_file():
        return dict(row, status="no_terminal_record")
    result = read(path)
    row["record_sha256"] = sha256(path.read_bytes()).hexdigest()
    if not result.get("trajectory"):
        return dict(row, status=result.get("status","no_trajectory"))
    logs = simulator_logs(base,tid,idx,condition)
    start = read_state(DATA,tid,DATA / "tasks" / tid / "dbs",idx)
    end = read_state(DATA,tid,logs.parent / "dbs",idx)
    edge = base / "audit_boundary/dbs"
    if condition != "A_to_B":
        boundary = start
    elif edge.is_dir():
        boundary = read_state(DATA,tid,edge,idx)
    else:
        boundary = None
    row.update(score(idx,condition,start,end))
    row.update(effects(idx,condition,start,boundary,end))
    row.update(trace_evidence(base,condition,result["trajectory"],logs))
    return dict(row,status="audited",boundary_available=boundary is not None)


def run(mode):
    manifest = ROOT / "protocol/context_p2.json"
    base = ROOT / "artifacts/raw/context" / mode / ("p2-" + sha256(manifest.read_bytes()).hexdigest()[:12])
    rows = []
    pairs = []
    for t in read(manifest)["tasks"]:
        idx = t["intervention_idx"]
        cells = [("native","A"),("native","B"),("H0","A_to_B"),("H1","A_to_B"),("cap1","A")]
        if not t["type"].endswith("Add"):
            cells.append(("cap1","A_to_B"))
        for arm,cond in cells:
            stage = "p3" if arm == "cap1" else "p2"
            try:
                result = grade_cell(t,stage,arm,cond,base/str(idx)/arm/cond)
            except (OSError, ValueError, KeyError, IndexError) as exc:
                # Avoid publishing simulator data in exception messages. Preserve its class for triage.
                result = {"idx":idx, "family_id":t["family_id"], "stage":stage, "arm":arm,
                          "condition":cond, "status":"audit_source_unresolved", "error_type":type(exc).__name__}
            rows.append(result)
        both = {r["arm"]:r for r in rows if r["idx"]==idx and r["arm"] in ("H0","H1")}
        left, right = both["H0"],both["H1"]
        pair = {"idx":idx,"both_audited":left["status"]==right["status"]=="audited"}
        if pair["both_audited"]:
            pair.update(matched_state=left["boundary_state_sha256"]==right["boundary_state_sha256"],
                common_request=left["normalized_request_sha256"]==right["normalized_request_sha256"],
                informative_class=left["receipt_class"], first_decision_text_same=left["first_decision_text_sha256"]==right["first_decision_text_sha256"],
                first_code_same=(left["first_decision_code_sha256"]==right["first_decision_code_sha256"]
                                 if left["first_decision_code_sha256"] and right["first_decision_code_sha256"] else None))
        pairs.append(pair)
    return {"scope":"Secondary predicates over requested effects only; null means uncertain, out of scope, or unobserved as defined in the protocol.",
            "mode":mode,"protocol_sha256":sha256((ROOT/"protocol/context_semantic_audit.md").read_bytes()).hexdigest(),
            "cells":rows,"first_decision_pairs":pairs}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode",choices=["offline","live"],required=True)
    args = parser.parse_args()
    output = run(args.mode)
    target = ROOT / f"results/context_integrity/p2_semantic_{args.mode}.json"
    target.parent.mkdir(exist_ok=True, parents=True)
    target.write_text(json.dumps(output,indent=2) + "\n")
    print(f"{len(output['cells'])} frozen cells, {sum(r['status']=='audited' for r in output['cells'])} available")
