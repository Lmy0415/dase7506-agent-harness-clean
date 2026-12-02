"""Read-only replay/message alignment for every archived native A-to-B cell."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

from appworld import AppWorld
from interventionbench.domains.appworld import _extract_code
from scripts.upstream_usage import simulator_logs
from src.context_integrity import render_receipt

ROOT = Path(__file__).resolve().parents[1]


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(archive, trace_ref):
    path = archive / trace_ref["local_result"]
    assert file_hash(path) == trace_ref["sha256"]
    a_path = path.parent.parent / "A/result.json"
    assert file_hash(a_path) == trace_ref["replay_source_sha256"]
    native = json.loads(path.read_text())["trajectory"]
    original = json.loads(a_path.read_text())["trajectory"]
    idx, task = native["intervention_idx"], native["task_ref"]
    req = path.parent / "broker_turns/001.request.json"
    messages = json.loads(req.read_text())["messages"]
    io_path = simulator_logs(path.parent, task, idx, "A_to_B") / "environment_io.md"
    io = AppWorld._parse_environment_io_log(io_path.read_text())
    replay = [s for s in native["steps"] if s["metadata"].get("replay")]
    actions = [s for s in replay if s["role"] == "assistant"]
    originals = [s for s in original["steps"] if s["role"] == "assistant"]
    assert [s["content"] for s in actions] == [s["content"] for s in originals[:len(actions)]]
    code = [_extract_code(s["content"])[0] for s in actions if s["metadata"]["has_code"]]
    assert [e["input"] for e in io[:len(code)]] == code
    last = actions[-1]
    assert last["metadata"]["has_code"] and last["metadata"]["step"] == native["metadata"]["inject_step"] - 1
    obs = io[len(code) - 1]["output"]
    formatted = render_receipt(obs)
    _, normalized_action = _extract_code(last["content"])
    assert messages[-2] == {"role": "assistant", "content": normalized_action + "\n\n"}
    revision = next(s["content"] for s in native["steps"] if s["metadata"].get("is_intervention"))
    assert messages[-1] == {"role": "user", "content": revision}
    no_code = [s["metadata"]["step"] for s in actions if not s["metadata"]["has_code"]]
    obs_by_step = {s["metadata"]["step"]: s["content"] for s in replay if s["role"] == "observation"}
    a_by_step = {s["metadata"]["step"]: s["content"] for s in original["steps"]
                 if s["role"] == "observation" and "step" in s["metadata"]}
    # Compare in-run adjacent native replay messages, and independently check A's no-code signal.
    stale = [step for step in no_code if step + 1 in obs_by_step and step in obs_by_step
             and obs_by_step[step + 1] == obs_by_step[step]
             and a_by_step.get(step + 1) == "(no code executed)"]
    return {"cohort": trace_ref["cell"].split("-")[0], "idx": idx, "family_id": task.split("_")[0],
            "replayed_actions": len(actions), "matched_replayed_code_blocks": len(code),
            "injection_step": native["metadata"]["inject_step"],
            "last_receipt_delivered_at_boundary": False, "latest_log_output_chars": len(obs),
            "same_formatted_text_elsewhere_in_request": sum(m["role"] == "user" and m["content"] == formatted
                                                            for m in messages[:-2]),
            "no_code_replay_steps": ",".join(map(str, no_code)), "stale_copy_steps": ",".join(map(str, stale)),
            "source_A_sha256": file_hash(a_path), "source_continuation_sha256": file_hash(path),
            "source_model_request_sha256": file_hash(req), "source_environment_log_sha256": file_hash(io_path)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    archive = parser.parse_args().archive
    with (ROOT / "results/upstream_baseline/trace_manifest.csv").open() as fd:
        rows = [audit(archive, r) for r in csv.DictReader(fd)
                if "/H/" in r["cell"] and r["cell"].endswith("/A_to_B")]
    target = ROOT / "results/context_integrity/archived_receipt_alignment.csv"
    target.parent.mkdir(exist_ok=True, parents=True)
    with target.open("w") as fd:
        writer = csv.DictWriter(fd, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Aligned {len(rows)} native continuations, {sum(bool(r['stale_copy_steps']) for r in rows)} stale-copy cases")


if __name__ == "__main__":
    main()
