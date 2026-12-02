"""Read only H's private logs and emit counts suitable for the research table."""
import argparse
import json
import re
from pathlib import Path


def simulator_logs(directory, task_id, idx, condition):
    iv = "A" if condition == "A" else str(idx)
    exp = f"{condition}_{task_id}_{iv}_vanilla"
    return directory / "world/appworld/experiments/outputs" / exp / "tasks" / task_id / "logs"


def dispatch_count(logs):
    # One RequestTracker record per user-facing simulated dispatch, including API
    # discovery/login operations. No status code is present in this source.
    path = logs / "api_calls.jsonl"
    if not path.is_file():
        return None
    with path.open() as handle:
        return sum(1 for line in handle if line.strip())


def endpoint_profile(run):
    trajectory = run.get("trajectory") or {}
    if trajectory.get("condition") != "A_to_B":
        return None
    if trajectory.get("intervention_type", "").endswith("Add"):
        add = run.get("add_assertions") or {}
        if add.get("error"):
            return "unscored"
        original = add.get("original", {}).get("substantive_pass")
        revised = add.get("added", {}).get("substantive_pass")
    else:
        md = trajectory.get("metadata") or {}
        if run.get("original_eval_errors") or md.get("b_eval_inline_error"):
            return "unscored"
        a, b = md.get("a_score"), md.get("b_score")
        original = None if a is None else a >= 0.999
        revised = None if b is None else b >= 0.999
    if original is None or revised is None:
        return "unscored"
    return {(True, True): "both", (True, False): "original_only",
            (False, True): "revised_only", (False, False): "neither"}[original, revised]


def measure_cell(result_path):
    result_path = Path(result_path)
    run = json.loads(result_path.read_text())
    traj = run.get("trajectory") or {}
    condition = result_path.parent.name
    counts = {"status": run["status"], "endpoint_profile": endpoint_profile(run),
              "model_requests": run.get("broker_chat_requests"),
              "assistant_turns_total": None, "assistant_turns_replayed": None,
              "executed_repl_blocks": None, "simulator_dispatches": None,
              "simulator_dispatches_replayed": None, "simulator_dispatches_new": None}
    if not traj:
        return counts
    steps = [s for s in traj["steps"] if s["role"] == "assistant"]
    n_replayed = sum(bool(s.get("metadata", {}).get("replay")) for s in steps)
    counts.update(assistant_turns_total=len(steps), assistant_turns_replayed=n_replayed)
    logs = simulator_logs(result_path.parent, traj["task_ref"], traj.get("intervention_idx"), condition)
    counts["simulator_dispatches"] = total = dispatch_count(logs)
    io = logs / "environment_io.md"
    if io.exists():
        # Count the native writer's header + horizontal rule + fenced input;
        # agent turns with no submitted Python are excluded.
        text = io.read_text()
        counts["executed_repl_blocks"] = len(re.findall(
            r"(?m)^### Environment Interaction [0-9.]+\n[-=]+\n```python\n", text))
    snapshot = result_path.parent / "first_chat_counts.json"
    if condition != "A_to_B" or n_replayed == 0:
        prefix = 0
    elif snapshot.exists():
        prefix = json.loads(snapshot.read_text())["simulator_dispatches_before_first_chat"]
    else:
        # Older runs have complete totals but do not log a dispatch boundary.
        prefix = None
    counts["simulator_dispatches_replayed"] = prefix
    if total is not None and prefix is not None:
        if prefix > total:
            raise ValueError("Logged replay dispatches exceed the total.")
        counts["simulator_dispatches_new"] = total - prefix
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result_json", type=Path)
    print(json.dumps(measure_cell(parser.parse_args().result_json), indent=2))
