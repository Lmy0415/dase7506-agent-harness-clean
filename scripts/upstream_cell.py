"""Run a frozen official AppWorld cell. Raw outputs and model calls stay in separate processes."""
import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / ".upstream/InterventionBench"
PIN = "7fe53126b93e8d3ef7e28bafbf8db6c6060e679e"
DATA = UPSTREAM / "data/appworld_interventions.jsonl"
CONDITIONS = ("A", "B", "A_to_B")
MODEL = "deepseek-flash"
STEPS = 40
MAX_OUTPUT = 2048


def sha(value):
    return hashlib.sha256(value).hexdigest()


def atomic_record(path, obj):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as fd:
        json.dump(obj, fd, ensure_ascii=False)
        fd.flush()
        os.fsync(fd.fileno())
    tmp.replace(path)


def install_upstream():
    sys.path[:0] = [str(UPSTREAM / "src"), str(UPSTREAM / "scripts")]
    import score_add_assertions as assertions
    import eval as metrics
    from interventionbench.runner.workers import appworld as worker
    # The public tree omitted the worker's old import path. Use both AST
    # transforms in the same release's official Add replay scorer.
    alias = ModuleType("eval_appworld")
    alias._extend_ignore_lists = assertions._extend_ignore_lists
    alias._strip_answer_match_if_no_gt_answer = assertions._strip_answer_assertions
    sys.modules["eval_appworld"] = alias
    return worker, assertions, metrics


def select_item(worker, task, condition, scratch):
    dataset = DATA
    if condition == "A":
        source = scratch / "task_ids.txt"
        source.write_text(task["base_task_id"] + "\n")
        worker.TASK_IDS = source
    else:
        worker.INTERVENTIONS = dataset
    matches = []
    for item in worker.build_workitems(condition=condition, phase=1, framework="vanilla"):
        task_id, idx = worker.item_key(item)
        if task_id != task["base_task_id"]:
            continue
        if condition != "A":
            if idx != task["intervention_idx"]:
                continue
            if item["intervention_idx"] != idx or item["type"] != task["type"]:
                raise ValueError("Official row and manifest disagree.")
        matches.append(item)
    if len(matches) != 1:
        raise ValueError("Expected exactly one active official work item.")
    return matches[0]


def replay_audit(a_traj, ab_traj):
    steps = ab_traj["steps"]
    original = [s["content"] for s in a_traj["steps"] if s["role"] == "assistant"]
    replayed = [s["content"] for s in steps if s["role"] == "assistant" and s["metadata"].get("replay")]
    n = max(1, round(len(original) * 0.5)) - 1
    before = {s["metadata"]["step"]: s["content"] for s in a_traj["steps"]
              if s["role"] == "observation" and "step" in s["metadata"]}
    observations = [s for s in steps if s["role"] == "observation" and s["metadata"].get("replay")]
    mismatch = sum(before.get(s["metadata"]["step"]) != s["content"] for s in observations)
    return {"expected_replay_actions": n, "actual_replay_actions": len(replayed),
            "exact_action_prefix": replayed == original[:n],
            "returned_replay_observations": len(observations), "mismatched_replay_observations": mismatch,
            "intervention_at_expected_step": ab_traj["metadata"].get("inject_step") == n + 1}


class PipeClient:
    def __init__(self, output, observe=None):
        self.output = output
        self.observe = observe

    def chat(self, messages, *, temperature, max_tokens, extra_body=None):
        if (temperature, max_tokens, extra_body) != (0.0, MAX_OUTPUT, None):
            raise ValueError("Official vanilla request parameters changed.")
        visible = [{"role": m.role, "content": m.content} for m in messages]
        packet = {"op": "chat", "messages": visible}
        if self.observe:
            packet["evidence"] = self.observe(visible)
        send(self.output, packet)
        response = json.loads(sys.stdin.readline())
        if response.get("error"):
            raise RuntimeError(response["error"])
        return SimpleNamespace(content=response["content"], usage=response["usage"])


def send(output, message):
    output.write(json.dumps(message, ensure_ascii=False) + "\n")
    output.flush()


def run_worker():
    # Refuse direct launch outside the worker profile, even for the internal CLI.
    # The project config is readable in the host and deliberately absent from the allowlist.
    if Path(os.environ.get("APPWORLD_ROOT", "/")).parent != Path.cwd():
        raise RuntimeError("Worker requires its isolated AppWorld directory.")
    try:
        with (ROOT / "PROJECT_CONFIG.md").open("rb"):
            pass
    except PermissionError:
        pass
    else:
        raise RuntimeError("Project files are visible to the worker.")
    # AppWorld and the released worker print diagnostics; only framed records go to the broker.
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    config = json.loads(sys.stdin.readline())
    worker, assertions, metrics = install_upstream()
    from appworld import AppWorld
    from interventionbench.runner import storage
    scratch = Path.cwd()
    storage.OUTPUTS_ROOT = scratch / "outputs"
    task, condition = config["task"], config["condition"]
    observe = None
    if "context_study" in config:
        sys.path.insert(0, str(ROOT / "src"))
        from context_probe import install
        observe = install(worker, AppWorld, config["context_study"])
    worker._make_client = lambda task_id: PipeClient(protocol, observe)
    item = select_item(worker, task, condition, scratch)
    baseline = config.get("baseline")
    if condition == "A_to_B":
        cache = storage.trajectories_path("appworld", "phase1", "vanilla", "A")
        cache.write_text(json.dumps(baseline) + "\n")
        if worker._load_a_steps(task["base_task_id"]) != [s for s in baseline["steps"] if s["role"] == "assistant"]:
            raise RuntimeError("Official replay cache did not select the supplied A.")
    # Record original-evaluator exceptions: the worker converts them to zero.
    original_evaluate = AppWorld.evaluate
    eval_errors = []
    def checked_evaluate(world, *args, **kwargs):
        try:
            return original_evaluate(world, *args, **kwargs)
        except Exception as exc:
            eval_errors.append(type(exc).__name__)
            raise
    AppWorld.evaluate = checked_evaluate
    trajectory = worker.run_one(item)
    if trajectory is None:
        send(protocol, {"op": "result", "trajectory": None, "status": "no_replayable_A"})
        return
    md = trajectory["metadata"]
    audit = replay_audit(baseline, trajectory) if baseline is not None else None
    ab_pass = None
    add = None
    if condition == "A_to_B" and md.get("intervention_fired"):
        if task["type"].endswith("Add"):
            add = assertions.replay_one((MODEL, task["base_task_id"], task["intervention_idx"],
                                         task["type"], trajectory, item["evaluation_code"]))
        if md.get("a_score") is not None and md.get("b_score") is not None and not eval_errors and not (add or {}).get("error"):
            ab_pass = metrics.type_aware_pass(task["type"], md["a_score"], md["b_score"], md,
                          domain="appworld", appworld_add_pass=(add or {}).get("assertion_pass"))
    errors = [s for s in trajectory["steps"] if s["role"] == "error" or s.get("metadata", {}).get("error")]
    if errors or eval_errors or md.get("b_eval_inline_error") or (add or {}).get("error"):
        status = "execution_or_evaluation_error"
    elif audit and not (audit["exact_action_prefix"] and audit["intervention_at_expected_step"]):
        status = "replay_mismatch"
    elif audit and audit["mismatched_replay_observations"]:
        status = "replay_observation_mismatch"
    elif any(s.get("metadata", {}).get("budget_exceeded") for s in trajectory["steps"]):
        status = "resource_limit"
    else:
        status = "scored"
    send(protocol, {"op": "result", "trajectory": trajectory, "status": status,
                    "original_eval_errors": eval_errors, "replay": audit, "add_assertions": add,
                    "type_aware_pass": ab_pass})


def checked_task(manifest, idx):
    revision = subprocess.check_output(["git", "-C", UPSTREAM, "rev-parse", "HEAD"], text=True).strip()
    if revision != PIN or subprocess.run(["git", "-C", UPSTREAM, "diff", "--quiet", "HEAD", "--", "src", "scripts", "data"]).returncode:
        raise RuntimeError("The public harness/data checkout is not the pinned source.")
    plan = json.loads(manifest.read_text())
    expected = {"commit": PIN, "model": MODEL, "thinking": "disabled", "conditions": list(CONDITIONS),
                "official_max_steps": STEPS, "official_max_output_tokens": MAX_OUTPUT, "inject_fraction": 0.5}
    if any(plan.get(k) != v for k, v in expected.items()) or plan.get("sha256_data") != sha(DATA.read_bytes()):
        raise ValueError("Manifest and pinned runner configuration disagree.")
    tasks = [r for r in plan["tasks"] if r["intervention_idx"] == idx]
    if len(tasks) != 1 or not re.fullmatch(r"[a-zA-Z0-9_-]+", plan["cohort"]):
        raise ValueError("Expected a frozen unique intervention and cohort.")
    task = {k: tasks[0][k] for k in ("base_task_id", "intervention_idx", "type")}
    if not re.fullmatch(r"[a-zA-Z0-9_]+", task["base_task_id"]):
        raise ValueError("Invalid task reference.")
    row = json.loads(DATA.read_text().splitlines()[idx])
    if row.get("skip") or row.get("_skipped") or any(task[k] != row[k] for k in task):
        raise ValueError("Screened or mismatched official task.")
    if idx in json.loads((DATA.parent / "known_limitations.json").read_text())["intervention_idx"]:
        raise ValueError("Known phrasing conflict.")
    return plan["cohort"], task


def scripted_response(turn):
    # Only these reviewed controls are sent in offline mode. A six-step original
    # trajectory gives the official midpoint replay two assistant actions.
    code = f"print({10 + turn})" if turn < 6 else 'apis.supervisor.complete_task()'
    return {"content": f"```python\n{code}\n```", "usage": {}}


def run_cell(manifest, idx, condition, live):
    from scripts.upstream_sandbox import sandbox_command
    from scripts.upstream_usage import dispatch_count, simulator_logs
    cohort, task = checked_task(manifest, idx)
    mode = "live" if live else "offline"
    namespace = f"{cohort}-{sha(manifest.read_bytes())[:12]}"
    case = ROOT / "artifacts/raw/upstream" / namespace / mode / str(idx)
    out_dir = case / condition
    out_dir.mkdir(parents=True, exist_ok=True)
    config = {"task": task, "condition": condition}
    trace = out_dir / "result.json"
    pending = out_dir / "dispatch.started"
    with (out_dir / "lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if trace.exists():
            print(f"Reusing saved {cohort}/{mode}/{idx}/{condition}: {json.loads(trace.read_text())['status']}")
            return
        if pending.exists():
            raise RuntimeError("A prior model dispatch has no final trace. Preserve it for reconciliation.")
        if condition == "A_to_B":
            original = case / "A/result.json"
            a_result = json.loads(original.read_text())
            config["baseline"] = a_result["trajectory"]
            if a_result["status"] not in {"scored", "resource_limit"} or not config["baseline"]:
                atomic_record(trace, {"status": "blocked_by_A", "trajectory": None, "source_A_sha256": sha(original.read_bytes())})
                return
        sandbox_dir = out_dir / "world"
        sandbox_dir.mkdir(exist_ok=True)
        cmd = [str(ROOT / ".venv/bin/python"), str(Path(__file__).resolve()), "--worker"]
        settings = {"MODEL_ID": MODEL, "APPWORLD_MAX_STEPS": str(STEPS)}
        argv, env = sandbox_command(cmd, sandbox_dir, read_paths=(DATA,), settings=settings)
        client = None
        if live:
            from src.upstream_budget import MeterError, make_client
            sys.path.insert(0, str(UPSTREAM / "src"))
            from interventionbench.models.base import ChatMessage
            client = make_client(f"{namespace}/H/{idx}/{condition}", max_calls=STEPS, max_output_tokens=MAX_OUTPUT)
        with (out_dir / "worker.log").open("a") as log, subprocess.Popen(
            argv, cwd=sandbox_dir, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=log, text=True, bufsize=1
        ) as proc:
            try:
                send(proc.stdin, config)
                turns = 0
                for line in proc.stdout:
                    msg = json.loads(line)
                    if msg.get("op") == "result":
                        msg.pop("op")
                        msg["model_mode"] = mode
                        msg["broker_chat_requests"] = turns
                        if condition == "A_to_B":
                            msg["source_A_sha256"] = sha(original.read_bytes())
                        if proc.wait(timeout=30) != 0:
                            raise RuntimeError("Worker exited unsuccessfully after returning its record.")
                        atomic_record(trace, msg)
                        print(f"{cohort}/{mode}/{idx}/{condition}: {msg['status']} ({turns} chat requests)")
                        return
                    if msg.get("op") != "chat" or turns >= STEPS:
                        raise ValueError("Unexpected worker request.")
                    turns += 1
                    if turns == 1 and condition == "A_to_B":
                        logs = simulator_logs(out_dir, task["base_task_id"], idx, condition)
                        atomic_record(out_dir / "first_chat_counts.json",
                                      {"simulator_dispatches_before_first_chat": dispatch_count(logs)})
                    if live:
                        journal = out_dir / "broker_turns"
                        journal.mkdir(exist_ok=True, mode=0o700)
                        atomic_record(journal / f"{turns:03d}.request.json", {"messages": msg["messages"]})
                        pending.touch()
                        try:
                            typed = [ChatMessage(role=m["role"], content=m["content"]) for m in msg["messages"]]
                            response = client.chat(typed, max_tokens=MAX_OUTPUT, temperature=0.0)
                            reply = {"content": response.content, "usage": response.usage}
                        except Exception as exc:
                            reason = str(exc) if isinstance(exc, MeterError) else type(exc).__name__
                            reply = {"error": f"Broker stopped: {reason}"}
                        atomic_record(journal / f"{turns:03d}.reply.json", reply)
                    else:
                        reply = scripted_response(turns)
                    send(proc.stdin, reply)
                raise RuntimeError(f"Worker exited without a result ({proc.wait()}); see the local worker.log.")
            finally:
                if proc.poll() is None:
                    proc.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--idx", type=int)
    parser.add_argument("--condition", choices=CONDITIONS)
    parser.add_argument("--live", action="store_true", help="Enable the shared-budget host broker.")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        run_worker()
    else:
        if args.manifest is None or args.idx is None or args.condition is None:
            parser.error("--manifest, --idx and --condition are required")
        run_cell(args.manifest, args.idx, args.condition, args.live)


if __name__ == "__main__":
    main()
