"""Build public per-cell counts and exact family-paired analyses; private messages stay local."""
import csv
import json
import math

from scripts.context_run import RAW, read
from scripts.upstream_cell import ROOT, sha
from scripts.upstream_usage import dispatch_count, simulator_logs
from src.upstream_paired import _paired, _rate

OUT=ROOT/"results/context_integrity"


def dump_csv(path, records):
    fields=list(dict.fromkeys(field for r in records for field in r))
    with path.open("w",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=fields,lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def collect(phase, usage):
    manifest=ROOT/f"protocol/context_{phase}.json"
    namespace=f"{phase}-{sha(manifest.read_bytes())[:12]}"
    rows=[]
    for task in read(manifest)["tasks"]:
        idx=task["intervention_idx"]
        family=RAW/"live"/namespace/str(idx)
        source=family/"native/A/result.json"
        probe=family/"probe/A_to_B/result.json"
        info=read(probe) if probe.exists() else {}
        specs=[("native","A"),("native","B"),("H0","A_to_B"),("H1","A_to_B")]
        if phase=="p2":
            specs.append(("cap1","A"))
            if not task["type"].endswith("Add"): specs.append(("cap1","A_to_B"))
        for arm,condition in specs:
            stage="p3" if arm=="cap1" else phase
            directory=family/arm/condition
            path=directory/"result.json"
            result=read(path) if path.exists() else {"status":"pending"}
            traj=result.get("trajectory") or {}
            md=traj.get("metadata",{})
            status=result["status"]
            outcome=None
            if traj and status not in {"execution_or_evaluation_error","replay_mismatch"}:
                if condition=="A_to_B": outcome=result["type_aware_pass"]
                else:
                    score=md["a_score" if condition=="A" else "b_score"]
                    outcome=score>=.999 if score is not None else None
            steps=traj.get("steps",[])
            tracked=usage.get(f"{stage}/{namespace}/{idx}/{arm}/{condition}",{})
            logs=simulator_logs(directory,task["base_task_id"],idx,condition)
            total=dispatch_count(logs)
            paired=read(directory/"pair.json") if (directory/"pair.json").exists() else {}
            initial=directory/"turns/001.request.json"
            first=read(initial) if initial.exists() else {}
            evidence=first.get("evidence",{})
            state=evidence.get("state",{})
            prefix=state.get("dispatches")
            r={"stage":stage,"family_id":task["family_id"],"intervention_idx":idx,"type":task["type"],
               "arm":arm,"condition":condition,"status":status,"official_pass":outcome,
               "A_score":md.get("a_score"),"B_score":md.get("b_score"),"injection_step":md.get("inject_step"),
               "source_A_sha256":result.get("source_A_sha256"),"result_sha256":sha(path.read_bytes()) if path.exists() else None,
               "boundary_state_sha256":state.get("db"),"matches_state_and_execution":paired.get("world_and_execution"),
               "matches_common_input":paired.get("common_input"),"prefix_status":info.get("status") if condition=="A_to_B" else None,
               "receipt_category":info.get("receipt_class_before_suffix") if condition=="A_to_B" else None,
               "inserted_receipt":evidence.get("receipt_added") if condition=="A_to_B" else None,
               "fresh_model_requests":tracked.get("attempts",0),"input_tokens":tracked.get("input_tokens",0),
               "output_tokens":tracked.get("output_tokens",0),"settled_nano_usd":tracked.get("settled_nano_usd",0),
               "held_nano_usd":tracked.get("held_nano_usd",0),"fingerprints":"|".join(tracked.get("fingerprints",[])),
               "total_dispatches":total,"prefix_dispatches":prefix,
               "fresh_dispatches":total-prefix if total is not None and prefix is not None else None,
               "token_budget_signal":any(s.get("metadata",{}).get("budget_exceeded") for s in steps) if traj else None,
               "reached_step_cap":md.get("assistant_steps",0)>=40 if traj else None}
            rows.append(r)
    return rows


def paired_summary(pairs):
    result=_paired(pairs)
    x=result.pop("H_only")
    y=result.pop("custom_only")
    n=x+y
    result.update(treatment_only=x,control_only=y,discordant_pairs=n,
        exact_mcnemar_two_sided=min(1,2*sum(math.comb(n,k) for k in range(min(x,y)+1))/2**n) if n else (1.0 if result["known_pairs"] else None))
    return result


def summarize(rows):
    groups={}
    for r in rows:
        groups.setdefault((r["stage"],r["arm"],r["condition"]),[]).append(r)
    by_group={}
    for key,group in groups.items():
        rate=_rate([r["official_pass"] for r in group])
        by_group["/".join(key)]=dict(rate,n_requests=sum(r["fresh_model_requests"] for r in group),
            dispatches=sum(r["fresh_dispatches"] or 0 for r in group),observed_dispatch_cells=sum(r["fresh_dispatches"] is not None for r in group),
            input_tokens=sum(r["input_tokens"] for r in group),output_tokens=sum(r["output_tokens"] for r in group),
            token_budget=sum(r["token_budget_signal"] is True for r in group),
            step_cap=sum(r["reached_step_cap"] is True for r in group),
            resources=sum(r["token_budget_signal"] is True or r["reached_step_cap"] is True for r in group),
            cost_upper_nano_usd=sum(r["settled_nano_usd"]+r["held_nano_usd"] for r in group))
    results={"groups":by_group}
    values={(r["stage"],r["intervention_idx"],r["arm"],r["condition"]):r["official_pass"] for r in rows}
    for stage,treated,ctrl,cond in [("p1","H1","H0","A_to_B"),("p2","H1","H0","A_to_B"),
                                    ("p3","cap1","native","A"),("p3","cap1","H0","A_to_B")]:
        baseline_stage="p2" if stage=="p3" else stage
        family_ids=[r["intervention_idx"] for r in groups.get((stage,treated,cond),[])]
        pairs=[(values[stage,i,treated,cond],values[baseline_stage,i,ctrl,cond]) for i in family_ids]
        name="/".join((stage,treated,ctrl,cond))
        results[name]=paired_summary(pairs)
        if cond=="A_to_B":
            valid=[i for i in family_ids if values[baseline_stage,i,"native","B"] is True]
            conditional=[(values[stage,i,treated,cond],values[baseline_stage,i,ctrl,cond]) for i in valid]
            results[name]["conditional_on_official_B"]={"ids":valid,"treatment":_rate([a for a,b in conditional]),
                "control":_rate([b for a,b in conditional]),"paired":paired_summary(conditional)}
    return results


def from_public():
    rows=list(csv.DictReader((OUT/"cells.csv").open()))
    numeric=("intervention_idx","fresh_model_requests","input_tokens","output_tokens","settled_nano_usd","held_nano_usd","fresh_dispatches")
    for r in rows:
        for key in numeric: r[key]=int(r[key]) if r[key] else None
        for key in ("official_pass","token_budget_signal","reached_step_cap"):
            r[key]={"True":True,"False":False,"":None}[r[key]]
    return summarize(rows)


def main():
    import argparse
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--public",action="store_true")
    args=ap.parse_args()
    OUT.mkdir(parents=True,exist_ok=True)
    if args.public: summary=from_public()
    else:
        from src.upstream_budget import cell_usage, preflight
        usage=cell_usage()
        rows=collect("p1",usage)+collect("p2",usage)
        dump_csv(OUT/"cells.csv",rows)
        summary=summarize(rows)
        (OUT/"budget.json").write_text(json.dumps(preflight(),indent=2)+"\n")
    (OUT/"paired.json").write_text(json.dumps(summary,indent=2)+"\n")

if __name__=="__main__":
    main()
