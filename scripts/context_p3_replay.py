"""Attribute the release's flat API log to REPL blocks via local, sandboxed replay."""
import argparse
import csv
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "artifacts/raw/context_p3"


def endpoint_sequence(rows):
    # The URL path can include simulated object IDs. Publish only a whole-cell digest.
    return [[r["method"], r["url"]] for r in rows]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def classify(r):
    path = r["url"].lower().split("?")[0]
    if "/auth/" in path:
        return "authentication"
    if path.startswith("/api_docs/"):
        return "documentation"
    if r["method"] == "get":
        return "read"
    if path == "/supervisor/message":
        return "completion"
    return "other_non_get"


def child():
    if Path(os.environ.get("APPWORLD_ROOT", "/")).parent != Path.cwd():
        raise RuntimeError("A sandboxed simulation worker is required.")
    try:
        (ROOT / "PROJECT_CONFIG.md").read_bytes()
    except PermissionError:
        pass
    else:
        raise RuntimeError("The simulation worker can read host files.")
    source = json.loads(Path("input.json").read_text())
    from appworld import AppWorld
    from collections import Counter
    parsed = AppWorld._parse_environment_io_log(source["io"])
    with AppWorld(task_id=source["task"], experiment_name="p3_control") as world:
        if not (world.raise_on_unsafe_syntax and world.raise_on_unsafe_execution):
            raise RuntimeError("Missing native safety checks")
        if world.requester.request_tracker.max_num_requests != 1000:
            raise RuntimeError("Unexpected native cap")
        before = len(world.requester.requests)
        blocks = []
        for step in parsed:
            count_before = len(world.requester.requests)
            world.batch_execute([step["input"]])
            calls = world.requester.requests[count_before:]
            blocks.append(dict(block=int(step["number"]), dispatches=len(calls),
                               kinds=dict(Counter(classify(r) for r in calls))))
        seq = endpoint_sequence(world.requester.requests)
    # Cross-check chronological HTTP method + exact URL against the original recorder.
    evidence = dict(preexisting=before, blocks=blocks, endpoints_agree=seq == source["endpoints"])
    Path("attribution.json").write_text(json.dumps(evidence))


def run(record, archive):
    from scripts.upstream_sandbox import sandbox_command, PYTHON
    from scripts.upstream_usage import simulator_logs
    parts = record["cell"].split("/")
    idx, condition = parts[-2:]
    run_dir = RAW / idx / condition
    output = run_dir / "attribution.json"
    cell = archive / record["local_result"]
    if sha(cell.read_bytes()) != record["sha256"]:
        raise ValueError("Unexpected historical result digest")
    raw = json.loads(cell.read_text())["trajectory"]
    logs = simulator_logs(cell.parent, raw["task_ref"], raw.get("intervention_idx"), condition)
    io = logs / "environment_io.md"
    api_log = logs / "api_calls.jsonl"
    run_dir.mkdir(parents=True, exist_ok=True)
    contents = json.dumps(dict(task=raw["task_ref"], io=io.read_text(),
                               endpoints=endpoint_sequence(map(json.loads, api_log.read_text().splitlines()))))
    inp = run_dir / "input.json"
    if inp.exists() and inp.read_text() != contents:
        raise ValueError("Local replay input changed")
    inp.write_text(contents)
    if not output.exists():
        command = [str(PYTHON), str(Path(__file__).resolve()), "--child"]
        argv, env = sandbox_command(command, run_dir)
        with (run_dir / "stdout.log").open("wb") as out, (run_dir / "stderr.log").open("wb") as err:
            subprocess.run(argv, env=env, cwd=run_dir, stdout=out, stderr=err, check=True, timeout=360)
    result = json.loads(output.read_text())
    return idx, condition, len(result["blocks"]), result["endpoints_agree"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ROOT.parent / "upstream-harness-baseline")
    parser.add_argument("--child", action="store_true")
    parser.add_argument("--first", action="store_true")
    args = parser.parse_args()
    if args.child:
        child()
    else:
        path = ROOT / "results/upstream_baseline/trace_manifest.csv"
        rows = [r for r in csv.DictReader(path.open()) if r["cell"].startswith("formal-") and "/H/" in r["cell"]]
        if len(rows) != 36:
            raise ValueError("Expected 36 formal H trajectories")
        with ThreadPoolExecutor(2) as pool:
            for result in pool.map(lambda r: run(r, args.archive), rows[:1] if args.first else rows):
                print(*result, flush=True)
