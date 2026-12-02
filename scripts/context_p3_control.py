"""Offline calibration for AppWorld's public per-interaction dispatch limit."""
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
TASK = "166f4ff_1"  # previously used development task
OUTPUT = ROOT / "results/context_integrity/p3_cap_control.json"


def calibrate():
    from appworld import AppWorld

    if Path(os.environ.get("APPWORLD_ROOT", "/")).parent != Path.cwd():
        raise RuntimeError("Expected a credential-free sandbox")
    rows = []
    for cap in (1000, 1):
        with AppWorld(task_id=TASK, experiment_name=f"controlled_{cap}",
                      max_api_calls_per_interaction=cap) as world:
            first = world.batch_execute([
                "pw = next(p['password'] for p in apis.supervisor.show_account_passwords() "
                "if p['account_name'] == 'simple_note')"])[0]
            second = world.batch_execute([
                f"token = apis.simple_note.login(username={world.task.supervisor.email!r}, "
                "password=pw)['access_token']"])[0]
            if "Execution failed" in first + second:
                raise RuntimeError("Control setup failed")
            title = "P3 controlled local note"
            before = world.models.simple_note.Note.count()
            request_count = len(world.requester.requests)
            code = (f"created = apis.simple_note.create_note(access_token=token, title={title!r}, content='')\n"
                    "print(apis.simple_note.show_note(access_token=token, note_id=created['note_id'])['title'])")
            receipt = world.batch_execute([code])[0]
            after = world.models.simple_note.Note.count()
            delta = len(world.requester.requests) - request_count
            # The shell retains the variable assigned by the successful first write.
            verify = world.batch_execute([
                "print(apis.simple_note.show_note(access_token=token, note_id=created['note_id'])['title'])"])[0]
            row = dict(cap=cap, native_tracked_requests=delta,
                       saved_note_delta=after - before, next_turn_read_verified=verify.strip() == title,
                       limit_error="number of requests exceeded the limit of 1" in receipt.lower(),
                       block_success="Execution failed" not in receipt)
            if (row["saved_note_delta"] != 1 or not row["next_turn_read_verified"]
                    or delta != (2 if cap == 1000 else 1)
                    or row["block_success"] != (cap == 1000) or row["limit_error"] != (cap == 1)):
                raise ValueError(f"Native control mismatch {row}")
            rows.append(row)
    Path("control.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"]:
        calibrate()
    else:
        from scripts.upstream_sandbox import sandbox_command, PYTHON
        folder = ROOT / "artifacts/raw/context_p3/control"
        cmd, env = sandbox_command([str(PYTHON), str(Path(__file__).resolve()), "--child"], folder)
        with (folder / "stderr.log").open("wb") as err:
            subprocess.run(cmd, env=env, cwd=folder, check=True, stderr=err)
        rows = json.loads((folder / "control.json").read_text())
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(json.dumps(rows, indent=2) + "\n")
        print(json.dumps(rows))
