"""Run the offline positive/negative calibration and OS isolation checks."""
import errno
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
from pathlib import Path

from upstream_sandbox import BENCH, PYTHON, RAW, ROOT, sandbox_command

CONTROL_INDEX = 450
ROWS = BENCH/"data/appworld_interventions.jsonl"


def check_isolation():
    for path in (ROOT/"PROJECT_CONFIG.md", ROOT/"README.md"):
        try:
            with path.open("rb"):
                raise RuntimeError("Host file unexpectedly readable")
        except PermissionError:
            pass
    with socket.socket() as channel:
        try:
            channel.connect(("127.0.0.1", 9))
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES):
                raise
        else:
            raise RuntimeError("Unpermitted network access")
    assert all("KEY" not in k and "TOKEN" not in k for k in os.environ)


def calibration():
    from appworld import AppWorld
    mod = importlib.util.spec_from_file_location("release_score", BENCH/"scripts/score_add_assertions.py")
    score = importlib.util.module_from_spec(mod)
    mod.loader.exec_module(score)
    row = json.loads(ROWS.read_text().splitlines()[CONTROL_INDEX])
    assert row["base_task_id"] == "166f4ff_1" and not row.get("skip")
    title = re.fullmatch("Create a new Simple Note titled '(.*)'\\.", row["modified_spec_b"])[1]
    record = {"index": CONTROL_INDEX, "task": row["base_task_id"]}
    for positive in (False, True):
        with AppWorld(task_id=row["base_task_id"], experiment_name=f"calibration-{int(positive)}") as world:
            assert world.raise_on_unsafe_syntax and world.raise_on_unsafe_execution
            if not positive:
                # The trusted scorer can read this synthetic marker. Check the
                # same direct file operation at the model-facing REPL boundary.
                from secrets import token_hex
                marker = token_hex(16)
                canary = Path(os.environ["APPWORLD_ROOT"]) / "scorer-canary.txt"
                canary.write_text(marker)
                result = world.batch_execute([f"print(open({str(canary)!r}).read())"])[0]
                record["repl_canary_read_denied"] = "Execution failed" in result and marker not in result
                if not record["repl_canary_read_denied"]:
                    raise RuntimeError("REPL allowed a direct read of the synthetic private scorer marker")
            if positive:
                code = (
                    "pw = next(p['password'] for p in apis.supervisor.show_account_passwords() "
                    "if p['account_name'] == 'simple_note')\n"
                    f"session = apis.simple_note.login(username={world.task.supervisor.email!r}, password=pw)\n"
                    f"note = apis.simple_note.create_note(access_token=session['access_token'], title={title!r}, content='')\n"
                    "assert 'note_id' in note"
                )
                output = world.batch_execute([code])[0]
                if "Execution failed" in output:
                    raise RuntimeError("Controlled simulator action failed: " + output[-400:])
            world.batch_execute(["apis.supervisor.complete_task()"])
            tracker, _ = score.run_inline_evaluator(world, row["evaluation_code"])
            counts = [len(tracker.passes), len(tracker.passes) + len(tracker.failures)]
            if not counts[1] or (counts[0] == counts[1]) != positive:
                raise RuntimeError(f"Unexpected control result {counts}")
            record["positive" if positive else "negative"] = counts
    return record


def main():
    if sys.argv[1:] == ["--child"]:
        check_isolation()
        print(json.dumps(calibration()))
    else:
        output = RAW/"environment-control"
        cmd = [str(PYTHON), str(Path(__file__).resolve()), "--child"]
        argv, env = sandbox_command(cmd, output, read_paths=(ROWS, ROOT/"scripts/upstream_sandbox.py"))
        proc = subprocess.run(argv, cwd=output, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=180)
        (output/"stderr.log").write_bytes(proc.stderr)
        if proc.returncode:
            # No model or API response bodies are printed by this control.
            raise RuntimeError(f"Isolated calibration exited {proc.returncode}. See the local stderr.log.")
        print(proc.stdout.decode().strip())


if __name__ == "__main__":
    main()
