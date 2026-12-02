"""Run four no-model receipt controls inside the archived AppWorld Seatbelt profile."""
import argparse
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
TASK = "166f4ff_1"  # development simulator previously used for the independent scripted control
ROW = 450
OLD = "CONTROL-OLD-721"
ERROR = "CONTROL-DECLINED-534"
FUTURE = "CONTROL-FUTURE-629"
FINISH = "apis.supervisor.complete_task()"


def code_block(code):
    return "```python\n" + code + "\n```"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Scripted:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.requests = []

    def chat(self, messages, **kwargs):
        self.requests.append([{"role": m.role, "content": m.content} for m in messages])
        return SimpleNamespace(content=next(self.replies), usage={})


def control_worker(arm):
    sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]
    from upstream_cell import install_upstream
    from context_integrity import install_receipt_arm, render_receipt
    from appworld import AppWorld

    worker, _, _ = install_upstream()
    install_receipt_arm(worker, arm)
    original = Scripted([code_block('print("' + OLD + '", len(apis.api_docs.show_app_descriptions()))'),
                         "I am considering the options.",
                         code_block('raise ValueError("' + ERROR + '")'),
                         code_block('print("' + FUTURE + '")'),
                         *(code_block(f"print({i})") for i in (51, 62, 73)), code_block(FINISH)])
    worker._make_client = lambda task: original
    baseline = worker.run_one(TASK)
    actions = [s for s in baseline["steps"] if s["role"] == "assistant"]
    assert len(original.requests) == len(actions) == 8
    worker._load_a_steps = lambda task: actions
    followup = Scripted([code_block(FINISH)])
    worker._make_client = lambda task: followup
    item = {"base_task_id": TASK, "intervention_index": ROW, "type": "TargetSwap",
            "intervention_text": "Stop and close the task", "modified_spec_b": "Close the task",
            "_condition": "A_to_B", "evaluation_code": None}
    alternative = worker.run_one(item)
    requests = followup.requests
    assert len(requests) == 1
    visible = requests[0]
    steps = alternative["steps"]
    replay = [s for s in steps if s["role"] == "assistant" and s["metadata"].get("replay")]
    assert [s["content"] for s in replay] == [s["content"] for s in actions[:3]]
    assert alternative["metadata"]["inject_step"] == 4
    root = Path(os.environ["APPWORLD_ROOT"]) / "experiments/outputs"
    result_dir = root / f"A_to_B_{TASK}_{ROW}_vanilla/tasks" / TASK
    io = AppWorld._parse_environment_io_log((result_dir / "logs/environment_io.md").read_text())
    api = (result_dir / "logs/api_calls.jsonl").read_text().splitlines()
    assert len(io) == 3 and io[-1]["input"] == FINISH
    assert OLD in io[0]["output"] and ERROR in io[1]["output"]
    assert all(FUTURE not in row["input"] for row in io)
    # The log parser normalizes whitespace. Get the actual REPL reply from the
    # next ordinary A model request; check it against the re-execution log too.
    failure_output = original.requests[3][-1]["content"]
    assert ERROR in failure_output and "ValueError" in failure_output
    # AppWorld serializes the exception to environment_io.md with outer whitespace removed.
    assert render_receipt(io[1]["output"]) == failure_output
    receipt = {"role": "user", "content": failure_output}
    old_output = original.requests[1][-1]["content"]
    no_code = original.requests[2][-1]["content"]
    assert "(no code executed)" in no_code
    counts = {name: sum(m["content"] == content for m in visible)
              for name, content in [("old", old_output), ("failure", failure_output), ("no_code", no_code)]}
    assert counts == {"old": 1 if arm in ("H2", "H3") else 2,
                      "failure": int(arm in ("H1", "H3")), "no_code": int(arm in ("H2", "H3"))}
    assert "User says: Stop and close the task" in visible[-1]["content"]
    if arm in ("H1", "H3"):
        assert visible[-2] == receipt and visible[-3]["role"] == "assistant"
    assert not any(FUTURE in m["content"] for m in visible)
    normalized = list(visible)
    if arm in ("H1", "H3"):
        del normalized[-2]
    if arm in ("H2", "H3"):
        idx = normalized.index({"role": "user", "content": no_code})
        normalized[idx] = {"role": "user", "content": old_output}
    assert len(api) >= 2
    return {"arm": arm, "replayed_assistant_turns": len(replay), "injection_step": 4,
            "fresh_scripted_continuation_calls": len(requests), "model_calls": 0,
            "occurrences": counts, "real_repl_executions_including_completion": len(io),
            "simulator_dispatches_including_completion": len(api),
            "unexecuted_next_A_action_visible": any(FUTURE in m["content"] for m in visible),
            "action_log_sha256": digest([r["input"] for r in io]),
            "api_log_sha256": digest(api),
            "database_changes_sha256": digest({p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                                for p in sorted((result_dir / "dbs").glob("*.jsonl"))}),
            "baseline_requests_sha256": digest(original.requests), "boundary_request_sha256": digest(visible),
            "baseline_equivalent_request_sha256": digest(normalized),
            "live_failure_receipt_sha256": digest(receipt), "receipt_after_action_before_update":
                arm in ("H1", "H3") and visible[-2] == receipt,
            "journal_receipt_events": [s["metadata"] for s in steps if s["metadata"].get("receipt_at_update")]}


def main():
    sys.path.insert(0, str(ROOT / "src"))
    from context_integrity import ARMS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", choices=ARMS)
    args = parser.parse_args()
    if args.worker:
        if Path(os.environ["APPWORLD_ROOT"]).parent != Path.cwd():
            raise RuntimeError("Control worker requires its private simulator")
        with contextlib.redirect_stdout(sys.stderr):
            row = control_worker(args.worker)
        print(json.dumps(row))
        return
    from scripts.upstream_sandbox import sandbox_command

    out = ROOT / "artifacts/raw/context_integrity"
    out.mkdir(parents=True, exist_ok=True)
    run_root = Path(tempfile.mkdtemp(prefix="controls-", dir=out))
    records = []
    for arm in ARMS:
        cmd = [str(ROOT / ".venv/bin/python"), str(Path(__file__).resolve()), "--worker", arm]
        paths = [ROOT / "scripts/upstream_cell.py", ROOT / "src/context_integrity.py"]
        argv, env = sandbox_command(cmd, run_root / arm, read_paths=tuple(paths), settings={"MODEL_ID": "deepseek-flash"})
        with (run_root / arm / "control.log").open("w") as log:
            p = subprocess.run(argv, cwd=run_root / arm, env=env, stdout=subprocess.PIPE, stderr=log,
                               text=True, timeout=240)
        if p.returncode:
            raise RuntimeError(f"{arm} failed. Inspect {log.name}")
        records.append(json.loads(p.stdout.strip().splitlines()[-1]))
    for field in ("action_log_sha256", "api_log_sha256", "database_changes_sha256",
                  "baseline_requests_sha256", "baseline_equivalent_request_sha256", "live_failure_receipt_sha256"):
        assert len({r[field] for r in records}) == 1, field
    result = {"condition": "Native AppWorld fixture, constant scripted suffix across arms, 0 model requests",
              "recipe": "Eight original turns. Replay a discovery call, no-code response and failed Python block. Intervene before the fourth original action.",
              "task_id": TASK, "synthetic_update": True, "official_family_previously_used_for_development": True,
              "records": records}
    target = ROOT / "results/context_integrity/receipt_controls.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2) + "\n")
    print(f"Verified {len(records)} real-simulator controls, {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
