"""Resume a frozen receipt or per-block dispatch treatment with a private, offline simulator."""
import argparse
import concurrent.futures
import fcntl
import json
import os
import shutil
import subprocess
from pathlib import Path

from scripts.upstream_cell import ROOT, DATA, UPSTREAM, STEPS, MODEL, MAX_OUTPUT, atomic_record, checked_task, sha, send, scripted_response
from scripts.upstream_sandbox import sandbox_command

RAW = ROOT/"artifacts/raw/context"


def read(p):
    return json.loads(p.read_text())


def boundary_check(ref, packet, arm):
    data = packet["evidence"]
    msgs = list(packet["messages"])
    if arm == "H1" and data["receipt_added"]:
        msgs.pop(-2)
    return {"world_and_execution":ref["evidence"]["state"] == data["state"],
            "common_input":ref["messages"] == msgs}


def run(stage, task_phase, idx, condition, arm, live):
    manifest = ROOT/f"protocol/context_{task_phase}.json"
    cohort, task = checked_task(manifest,idx)
    if arm not in {"native","probe","H0","H1","cap1"} or condition not in {"A","B","A_to_B"}:
        raise ValueError("Unexpected cell")
    if (stage == "p3") != (arm == "cap1") or (arm == "cap1" and task_phase != "p2"):
        raise ValueError("Wrong stage for dispatch ceiling")
    if arm != "cap1" and stage != task_phase:
        raise ValueError("Mismatched study phase")
    base = RAW/("live" if live else "offline")/f"{cohort}-{sha(manifest.read_bytes())[:12]}"/str(idx)
    directory = base/arm/condition
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    path = directory/"result.json"
    with (directory/"lock").open("a") as fh:
        fcntl.flock(fh,fcntl.LOCK_EX)
        if path.exists(): return read(path)["status"]
        if (directory/"dispatch.started").exists(): raise RuntimeError(f"Interrupted chargeable cell {stage}/{idx}/{arm}/{condition}; see journal")
        config = dict(task=task,condition=condition,context_study={"arm":arm})
        source = base/"native/A/result.json"
        ref = None
        if condition=="A_to_B":
            baseline = read(source)
            if baseline["status"] not in {"scored","resource_limit"}:
                atomic_record(path,{"status":"blocked_by_A","source_A_sha256":sha(source.read_bytes())})
                return "blocked_by_A"
            config["baseline"] = baseline["trajectory"]
            n = max(1,round(.5*sum(s["role"]=="assistant" for s in config["baseline"]["steps"])))
            ref = read(base/f"native/A/turns/{n:03d}.request.json") if arm=="probe" else read(base/"probe/A_to_B/result.json")
            if arm!="probe" and ref["status"]!="prefix_verified":
                atomic_record(path,{"status":"unpaired_prefix","source_A_sha256":sha(source.read_bytes())})
                return "unpaired_prefix"
        elif arm=="cap1":
            ref=read(base/"native/A/turns/001.request.json")
        world=directory/"world"
        world.mkdir(exist_ok=True)
        cmd=[str(ROOT/".venv/bin/python"),str(ROOT/"scripts/upstream_cell.py"),"--worker"]
        argv,env=sandbox_command(cmd,world,read_paths=(DATA,ROOT/"src/context_probe.py",ROOT/"src/context_integrity.py"),settings={"MODEL_ID":MODEL,"APPWORLD_MAX_STEPS":str(STEPS)})
        env["PYTHONHASHSEED"]="0"
        client=None
        turns=0
        with (directory/"worker.log").open("a") as log, subprocess.Popen(argv,cwd=world,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,text=True,bufsize=1) as proc:
            try:
                send(proc.stdin,config)
                for line in proc.stdout:
                    msg=json.loads(line)
                    if msg["op"]=="result":
                        msg.pop("op")
                        msg.update(fresh_requests=turns, study_arm=arm, mode="live" if live else "offline")
                        if condition=="A_to_B": msg["source_A_sha256"]=sha(source.read_bytes())
                        if proc.wait(timeout=30): raise RuntimeError("Worker exited with an error")
                        atomic_record(path,msg)
                        return msg["status"]
                    if msg["op"]!="chat" or turns>=STEPS: raise ValueError("Unexpected worker request")
                    if not turns and ref:
                        if arm=="probe":
                            # Both compare to the first not-yet-executed original decision.
                            same=ref["evidence"]["state"]==msg["evidence"]["state"]
                            status="prefix_verified" if same else "unpaired_prefix"
                            expected=ref["messages"][-1]
                            content=expected["content"].strip() if expected["role"]=="user" else ""
                            clipped=content.removeprefix("Output:\n```\n").split("\n```")[0].strip()
                            actions=[s for s in config["baseline"]["steps"] if s["role"]=="assistant"]
                            had_code=bool(n>1 and actions[n-2]["metadata"]["has_code"])
                            if not had_code or clipped in {"","(no code executed)","Execution successful."}:
                                category="no substantive receipt"
                            elif clipped.startswith("Execution failed"):
                                category="execution failure"
                            else:
                                category="visible information returned"
                            atomic_record(path,dict(status=status,receipt_class_before_suffix=category,source_A_sha256=sha(source.read_bytes()),
                                evidence=msg["evidence"],messages=msg["messages"],original_state=ref["evidence"]["state"]))
                            return status
                        match=boundary_check(ref,msg,arm)
                        atomic_record(directory/"pair.json",match)
                        if not all(match.values()):
                            atomic_record(path,dict(status="unpaired_prefix",check=match))
                            return "unpaired_prefix"
                    if not turns and condition=="A_to_B":
                        from scripts.upstream_usage import simulator_logs
                        dbs = simulator_logs(directory,task["base_task_id"],idx,condition).parent/"dbs"
                        dest = directory/"audit_boundary/dbs"
                        shutil.copytree(dbs,dest,dirs_exist_ok=True)
                        copied = {p.stem:sha(p.read_bytes()) for p in dest.glob("*.jsonl")}
                        canonical = json.dumps(copied,sort_keys=True,separators=(",",":")).encode()
                        if len(copied)!=12 or sha(canonical)!=msg["evidence"]["state"]["db"]:
                            raise ValueError("Boundary copy differs from the instrumented database")
                    turns+=1
                    journal=directory/"turns"
                    journal.mkdir(mode=0o700,exist_ok=True)
                    atomic_record(journal/f"{turns:03d}.request.json",msg)
                    if live:
                        if client is None:
                            from src.upstream_budget import make_client
                            from interventionbench.models.base import ChatMessage
                            client=make_client(f"{stage}/{cohort}-{sha(manifest.read_bytes())[:12]}/{idx}/{arm}/{condition}",max_calls=STEPS)
                        (directory/"dispatch.started").touch()
                        typed=[ChatMessage(**m) for m in msg["messages"]]
                        # Let ledger/transport failures stop the study rather than score a provider failure.
                        rsp=client.chat(typed,max_tokens=MAX_OUTPUT,temperature=0.)
                        reply={"content":rsp.content,"usage":rsp.usage}
                    else:
                        reply=scripted_response(turns)
                    atomic_record(journal/f"{turns:03d}.reply.json",reply)
                    send(proc.stdin,reply)
                raise RuntimeError(f"Worker stopped before returning a result ({proc.wait()}); see {directory/'worker.log'}")
            finally:
                if proc.poll() is None: proc.kill()
                if client: client._http.close()


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("phase",choices=("p1","p2","p3"))
    ap.add_argument("--live",action="store_true")
    ap.add_argument("--workers",type=int,choices=(1,2),default=1)
    args=ap.parse_args()
    if args.live and args.phase in {"p2","p3"}:
        hashes=read(ROOT/"protocol/context_runtime_freeze.json")["sha256"]
        for name,expected in hashes.items():
            if sha((ROOT/name).read_bytes())!=expected:
                raise RuntimeError(f"Frozen study input differs at {name}")
    phase="p1" if args.phase=="p1" else "p2"
    tasks=read(ROOT/f"protocol/context_{phase}.json")["tasks"]
    def run_family(entry):
        pos, task = entry
        idx=task["intervention_idx"]
        if args.phase=="p3":
            cells=[("cap1","A")]
            if not task["type"].endswith("Add"): cells.append(("cap1","A_to_B"))
        else:
            arms=("H1","H0") if pos%2 else ("H0","H1")
            cells=[("native","A"),("native","B"),("probe","A_to_B"),*((a,"A_to_B") for a in arms)]
        for arm,cond in cells:
            status=run(args.phase,phase,idx,cond,arm,args.live)
            print(args.phase,idx,arm,cond,status,flush=True)
            if status in {"execution_or_evaluation_error","replay_mismatch"}:
                print("Terminal record retained for independent review",flush=True)

    RAW.mkdir(parents=True,exist_ok=True)
    suffix = "live" if args.live else "offline"
    job = RAW/f"{args.phase}-{suffix}.job.json"
    atomic_record(job,{"pid":os.getpid(),"phase":args.phase,"mode":suffix,"workers":args.workers,
                       "resume":f".venv/bin/python -m scripts.context_run {args.phase} "+("--live " if args.live else "")+f"--workers {args.workers}"})
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(run_family,enumerate(tasks)))


if __name__=="__main__":
    main()
