"""Offline DynaRev feasibility checks. Run as python -I scripts/ext_dynarev.py."""
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / ".upstream/DynaRev"
PIN = "f541cf529269d81f1105d767cad55a317d5be3d3"


def isolated_runner_methods():
    """Load the two unmodified pure functions without starting or mocking a browser."""
    path = UPSTREAM / "src/agent_lib/runner.py"
    tree = ast.parse(path.read_text())
    pick = next(n for n in tree.body if getattr(n, "name", "") == "observation_after_revision")
    runner = next(n for n in tree.body if getattr(n, "name", "") == "AgentRunner")
    formatter = next(n for n in runner.body if getattr(n, "name", "") == "_build_user_message")
    future = next(n for n in tree.body if isinstance(n, ast.ImportFrom) and n.module == "__future__")
    scope = {}
    exec(compile(ast.Module([future, pick, formatter], []), str(path), "exec"), scope)
    return scope["observation_after_revision"], scope["_build_user_message"]


def main():
    git = ["git", "-C", str(UPSTREAM)]
    if subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() != PIN:
        raise ValueError("Unexpected DynaRev version")
    subprocess.run([*git, "diff", "--quiet", "HEAD", "--", "src", "data"], check=True)
    sys.path.insert(0, str(UPSTREAM))
    from src.agent_lib.data import load_dyna_jsonl
    from src.agent_lib.history import ConversationHistory
    from src.evaluator_lib.no_final_submit import build_no_final_submit_result
    from src.evaluator_lib.response_metrics import compute_injection_steps

    files = sorted((UPSTREAM / "data").glob("*.jsonl"))
    parts = {p.stem: load_dyna_jsonl(p) for p in files}
    tasks = [task for part in parts.values() for task in part]
    sources = {(t.source["dataset"], t.source["task_id"]) for t in tasks}
    hosts = [urlsplit(t.runtime["start_url"]).hostname for t in tasks]
    changes = Counter(len(t.revisions) for t in tasks)
    choose, format_message = isolated_runner_methods()
    checkpoints = sum(len(t.milestones) for t in tasks)
    covered, linked, checked_windows, no_submit = 0, 0, 0, 0
    for task in tasks:
        revs = {rev.revision_id: rev for rev in task.revisions}
        history = ConversationHistory("system")
        history.record_user_message(task.i0)
        for step, milestone in enumerate(task.milestones, start=2):
            revision = revs[milestone.inject_revision_id]
            linked += bool(revision.content and milestone.semantic_concept)
            # A deterministic input fixture, never presented as an observed website action.
            receipt = {"page": f"observed-page-{step}", "error": f"observed-error-{step}"}
            obs = choose(receipt, {}, False)
            assert obs is receipt and choose({}, receipt, True) is receipt
            history.record_user_message(revision.content)
            current = format_message(None, SimpleNamespace(text=revision.content),
                                     task.runtime["start_url"], obs["error"], obs["page"])
            view = history.build_llm_context(current)
            assert sum(obs["page"] in m["content"] for m in view) == 1
            assert sum(obs["error"] in m["content"] for m in view) == 1
            assert view[-2]["content"] == revision.content
            assert history.build_llm_context(current) == view
            history.record_user_message(current)
            history.record_assistant_message("continue")
            covered += 1
            rid = revision.revision_id
            diag = {"milestone_diagnostics": [{"fired": True, "fired_step": step, "inject_revision_id": rid}]}
            assert compute_injection_steps([{"step": step, "injected_revision_ids": [rid]}], diag)[rid] == step
            assert compute_injection_steps([{"step": step}], diag)[rid] == step + 1
            checked_windows += 1
        failed = build_no_final_submit_result(task)
        assert failed["correctness_score"] == 0 and len(failed["constraint_results"]) == len(task.constraints)
        no_submit += 1
    report = {
        "repository": "https://github.com/zsq259/DynaRev", "revision": PIN,
        "source_files_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        "validated_instances_by_file": {k: len(v) for k,v in parts.items()},
        "instances": len(tasks), "unique_source_dataset_task_id": len(sources),
        "unique_base_task_text": len({t.source["base_task"] for t in tasks}),
        "unique_http_hosts": len({h for h in hosts if h}),
        "about_blank_starts": sum(t.runtime["start_url"] == "about:blank" for t in tasks), "http_or_https_start_urls": sum(
            urlsplit(t.runtime["start_url"]).scheme in {"http", "https"} for t in tasks
        ), "revisions_per_instance": dict(sorted(changes.items())),
        "milestones": checkpoints, "linked_nonempty_revisions": linked,
        "append_receipt_singleton_controls": covered, "injection_window_controls_paired": checked_windows,
        "official_no_submit_zero_score_controls": no_submit, "live_browser_episodes": 0, "model_requests": 0,
        "scope": "Original data loader, history and deterministic scorer with fixture observations and isolated original runner methods. No live site state or terminal task performance measured."
    }
    out = ROOT / "results/external_validation/dynarev.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
