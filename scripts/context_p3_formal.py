"""Verify the frozen 4 initial and 2 post-update P3 comparisons from private logs."""
import argparse
import json
import re
from itertools import product

from scripts.context_p3_history import table
from scripts.context_p3_replay import ROOT, classify, sha
from scripts.upstream_usage import simulator_logs

LIMIT_ERROR = "number of requests exceeded the limit of 1."


def get(path):
    return json.loads(path.read_text())


def changed_tables(task_id, directory, hashes):
    # Each JSONL stream starts with the immutable fixture. Recover the two
    # broker-observed whole-database digests from prefixes of the saved streams.
    fixture = ROOT / ".appworld/data/tasks" / task_id / "dbs"
    files = sorted(directory.glob("*.jsonl"))
    ranges, streams = [], []
    for f in files:
        start = (fixture / f.name).read_bytes()
        end = f.read_bytes()
        if not end.startswith(start):
            raise ValueError("Terminal database is not an extension of its task fixture")
        lines = end.splitlines(keepends=True)
        ranges.append([(n,sha(b"".join(lines[:n]))) for n in range(len(start.splitlines()),len(lines)+1)])
        streams.append(lines)
    matched = {}
    for combination in product(*ranges):
        manifest = {f.stem:digest for f,(_,digest) in zip(files,combination)}
        digest = sha(json.dumps(manifest,sort_keys=True,separators=(",",":")).encode())
        if digest in hashes:
            matched[digest] = [n for n,_ in combination]
        if len(matched)==len(set(hashes)):
            break
    if set(matched)!=set(hashes):
        raise ValueError("One or both observed whole-database fingerprints could not be reconstructed")
    changes=[]
    for f,lines,before,after in zip(files,streams,matched[hashes[0]],matched[hashes[1]]):
        if after < before:
            raise ValueError("Non-monotone model-facing database streams")
        for line in lines[before:after]:
            sql = json.loads(line)[0]
            match = re.match(r"(INSERT INTO|UPDATE|DELETE FROM) (\w+)",sql)
            if not match:
                raise ValueError("Unexpected SQL operation in verified changed stream")
            verb,table = match.groups()
            changes.append(f"{f.stem}.{table}:{verb.split()[0]}")
    return changes


def extract(directory, arm, task, condition, ledger):
    result = directory / "result.json"
    if not result.exists():
        return dict(status="pending", scored=False, first_state=None)
    data = get(result)
    traj = data.get("trajectory")
    if not traj:
        return dict(status=data["status"],scored=False,first_state=None)
    packets = [get(path)["evidence"] for path in sorted((directory / "turns").glob("*.request.json"))]
    expected = 1 if arm == "cap1" else 1000
    if not packets or any(p["limit"] != expected for p in packets):
        raise ValueError("A recorded fresh-model decision used a different dispatch ceiling")
    states = [p["state"] for p in packets]
    logs = simulator_logs(directory,task["base_task_id"],task["intervention_idx"],condition)
    calls = [json.loads(s) for s in (logs/"api_calls.jsonl").read_text().splitlines()]
    from appworld import AppWorld
    blocks = AppWorld._parse_environment_io_log((logs/"environment_io.md").read_text())
    rows = []
    effects = []
    for i, s in enumerate(states):
        following = states[i+1] if i+1 < len(states) else None
        block_end = following["blocks"] if following else len(blocks)
        call_end = following["dispatches"] if following else len(calls)
        nblocks = block_end - s["blocks"]
        dispatched = calls[s["dispatches"]:call_end]
        if nblocks not in (0,1) or (arm=="cap1" and len(dispatched)>1):
            raise ValueError("Fresh decision violates the recorded native block/dispatch settings")
        out = blocks[s["blocks"]]["output"] if nblocks else ""
        failed = out.startswith("Execution failed")
        limit = failed and LIMIT_ERROR in out.lower()
        if limit and dispatched and classify(dispatched[0])=="other_non_get" and following:
            changes = changed_tables(task["base_task_id"], logs.parent/"dbs", [s["db"],following["db"]])
            effects.append(f"turn_{i+1}=" + ",".join(changes))
        rows.append(dict(failed=failed,limit=limit,count=len(dispatched),
                         limit_after_non_get=bool(limit and dispatched and classify(dispatched[0]) == "other_non_get"),
                         limit_after_non_get_db_delta=(None if not following else bool(
                             limit and dispatched and classify(dispatched[0])=="other_non_get"
                             and following["db"] != s["db"]))))
    md=traj["metadata"]
    if condition=="A":
        score=None if data.get("original_eval_errors") or md.get("a_score") is None else md["a_score"]>=0.999
    else:
        score=data.get("type_aware_pass")
    return dict(status=data["status"],scored=score is not None,passed=score,
                first_state=states[0],source_A_sha256=data.get("source_A_sha256"),
                fresh_requests=len(packets),fresh_repl_blocks=len(blocks)-states[0]["blocks"],
                fresh_dispatches=sum(r["count"] for r in rows),fresh_repl_errors=sum(r["failed"] for r in rows),
                limit_errors=sum(r["limit"] for r in rows),
                limit_errors_after_non_get=sum(r["limit_after_non_get"] for r in rows),
                limit_errors_after_non_get_with_db_change=sum(r["limit_after_non_get_db_delta"] is True for r in rows),
                non_get_without_followup_db=sum(r["limit_after_non_get"] and r["limit_after_non_get_db_delta"] is None for r in rows),
                verified_partial_write_tables="|".join(effects),
                token_budget_hit=any(s.get("metadata",{}).get("budget_exceeded") for s in traj["steps"]),
                model_input_tokens=ledger.get("input_tokens"),model_output_tokens=ledger.get("output_tokens"),
                peak_nano_usd=ledger.get("settled_nano_usd"),held_nano_usd=ledger.get("held_nano_usd"))


def main(mode):
    freeze = get(ROOT/"protocol/context_p3.json")
    manifest = ROOT/"protocol/context_p2.json"
    digest = sha(manifest.read_bytes())
    if digest != freeze["p2_manifest_sha256"]:
        raise ValueError("Frozen P2 manifest changed")
    ns = "p2-"+digest[:12]
    frozen = {r["intervention_idx"]:r for r in get(manifest)["tasks"]}
    from src.upstream_budget import cell_usage
    ledger = cell_usage() if mode=="live" else {}
    base = ROOT/"artifacts/raw/context"/mode/ns
    rows = []
    for c in freeze["cells"]:
        idx = c["intervention_idx"]
        condition = c["condition"]
        pair = []
        for arm in (c["control"], c["treatment"]):
            path = base/str(idx)/arm/condition
            stage = "p3" if arm=="cap1" else "p2"
            use = ledger.get(f"{stage}/{ns}/{idx}/{arm}/{condition}",{})
            r = extract(path,arm,frozen[idx],condition,use)
            r.update(family_id=c["family_id"],intervention_idx=idx,arm=arm,condition=condition)
            pair.append(r)
        a,b=pair
        equal = bool(a["first_state"] and a["first_state"]==b["first_state"])
        if condition=="A_to_B":
            equal &= bool(a.get("source_A_sha256") and a["source_A_sha256"]==b.get("source_A_sha256"))
        proof = base/str(idx)/"cap1"/condition/"pair.json"
        if equal and (not proof.is_file() or not all(get(proof).values())):
            raise ValueError("Unverified input or execution-state equivalence")
        for r in pair:
            r.pop("first_state")
            r.pop("source_A_sha256",None)
            r["paired_start_verified"]=equal
            r["pair_has_two_scores"]=equal and a["scored"] and b["scored"]
            rows.append(r)
    if mode=="live":
        table("p3_formal_cells.csv",rows)
    return rows


if __name__=="__main__":
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--offline",action="store_true",help="Check scripted controls; never publish these scores")
    rows=main("offline" if arg.parse_args().offline else "live")
    print("Cells by status:", {s: sum(r["status"]==s for r in rows) for s in sorted({r["status"] for r in rows})})
