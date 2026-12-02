"""Inventory upstream definitions and archive envelopes. Never score published episodes."""

import csv
import hashlib
import json
import subprocess
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTERRUPT = ROOT / ".upstream/interruptbench"
CHANGE = ROOT / ".upstream/agentchangebench"
HISTORICAL_TAU = ROOT.parent / "pact-v2-worktree/.upstream/tau2-bench"
SOURCES = {
    INTERRUPT: "17da111e4858b93c0cab1d88f85e1735fbd1d423",
    CHANGE: "22f2cec4ac0ec6c4d68b2fab856da78054c8980b",
    HISTORICAL_TAU: "989d3285ae669e49503324bdb9981bf14fccedeb",
}
FORMAL_IDS = {
    "retail": ROOT.parent / "pact-tau-worktree/results/taubench/custom/c0792991ad601177c5419615d2b3e675e3c3bb0b33bc51d170418a5a2d91e78e/formal/paired_tasks.csv",
    "airline": ROOT.parent / "pact-v2-worktree/results/pact_v2/runs/formal/8d836874b919054bc678cf9378dba844067a33d2956b89e69095c2a98b427eff/paired_tasks.csv",
}
hashes = {}


def read_bytes(path):
    raw = path.read_bytes()
    label = str(path.relative_to(ROOT.parent)).removeprefix(ROOT.name + "/")
    hashes[label] = hashlib.sha256(raw).hexdigest()
    return raw


def read(path):
    return json.loads(read_bytes(path))


def combined_inventory():
    base = read(INTERRUPT / "Eval/config_files/wa/test_webarena_lite.raw.json")
    ids = {r["task_id"] for r in base}
    variants = {}
    for p in sorted((INTERRUPT / "Eval/interrupt_config/raw").glob("*.json")):
        rows = read(p)
        assert len(rows) == len(ids) and {r["task_id"] for r in rows} == ids
        variants[p.stem] = {"rows": len(rows), "updates_per_row": sorted({len(r["updates"]) for r in rows})}
    return {"base_ids": len(ids), "base_intent_template_ids": len({r["intent_template_id"] for r in base}),
            "base_intent_template_strings": len({r["intent_template"] for r in base}),
            "variants": variants, "task_variant_rows": sum(r["rows"] for r in variants.values()),
            "site_counts_nonexclusive": Counter(s for r in base for s in r["sites"]),
            "evaluator_counts_nonexclusive": Counter(e for r in base for e in r["eval"]["eval_types"]),
            "configs_containing_fuzzy_match_key": sum('"fuzzy_match":' in json.dumps(r["eval"]) for r in base)}


def by_structure(tasks):
    counts = {name: Counter() for name in ("ordered_goal_labels", "ordered_tool_criteria", "joint")}
    for t in tasks:
        goals = tuple(t["user_scenario"]["goal_shifts"]["goals"])
        criteria = t["evaluation_criteria"]
        if "action_sets" in criteria:
            tools = tuple(tuple(sorted({a["function_name"] for a in group["allowed_tools"]})) for group in criteria["action_sets"])
        else:
            tools = tuple((a["name"],) for a in criteria["actions"])
        counts["ordered_goal_labels"][goals] += 1
        counts["ordered_tool_criteria"][tools] += 1
        counts["joint"][goals, tools] += 1
    return {k: {"groups": len(c), "largest": max(c.values())} for k, c in counts.items()}


def change_domain(domain):
    data = CHANGE / "data"
    tasks = read(data / "tau2/domains" / domain / "tasks.json")
    ids = {t["id"] for t in tasks}
    shifts = [t for t in tasks if t["user_scenario"]["goal_shifts"]["required_shifts"] > 0]
    path = data / "simulations" / (domain + "_4o_cnew.json")
    archive = read(path)
    # Only envelopes, task IDs, and the schema of one example per role. No
    # decision, message content, reward, tool result, or error values are analyzed.
    episodes = archive["simulations"]
    schemas = {}
    for role in ("assistant", "user", "tool"):
        msg = next(m for ep in episodes for m in ep["messages"] if m.get("role") == role)
        schemas[role] = sorted(msg)
    return {"ids": len(ids), "rows": len(tasks),
            "required_shifts": Counter(t["user_scenario"]["goal_shifts"]["required_shifts"] for t in tasks),
            "distinct_personas": len({t["user_scenario"]["persona"] for t in tasks}),
            "distinct_purpose_strings": len({t["description"]["purpose"] for t in tasks}),
            "all": by_structure(tasks), "positive_shift_rows": len(shifts), "positive_shift": by_structure(shifts),
            "archive": {"file": path.name, "simulations": len(episodes),
                        "unique_simulated_ids": len({ep["task_id"] for ep in episodes}),
                        "unique_simulated_ids_in_current_tasks": len(ids & {ep["task_id"] for ep in episodes}),
                        "embedded_task_rows": len(archive["tasks"]), "simulation_keys": sorted(episodes[0]),
                        "sample_message_keys_by_role": schemas,
                        "published_top_level_domain_archive_files": len(list((data / "simulations").glob(domain + "_*.json")))},
            }


def action_signature(t):
    return [(a.get("name"), a.get("arguments")) for a in (t["evaluation_criteria"].get("actions") or [])]


def tau_overlap(domain):
    folder = CHANGE / "data/tau2/domains" / domain
    old = {t["id"]: t for t in read(folder / "tasks_old.json")}
    backup = {t["id"]: t for t in read(folder / "tasks_original_backup.json")}
    new = read(folder / "tasks_new.json")
    tau = {t["id"]: t for t in read(HISTORICAL_TAU / "data/tau2/domains" / domain / "tasks.json")}
    ids = {row["task_id"] for row in csv.DictReader(read_bytes(FORMAL_IDS[domain]).decode().splitlines())}
    both = ids & old.keys() & tau.keys()
    return {"old_rows": len(old), "old_ids_in_bundled_original": len(old.keys() & backup.keys()),
            "old_initial_state_and_score_spec_equal_bundled_original": sum(
                t["initial_state"] == backup[i]["initial_state"] and t["evaluation_criteria"] == backup[i]["evaluation_criteria"]
                for i, t in old.items()),
            "old_all_ids_in_historical_tau_release": len(old.keys() & tau.keys()), "history_formal_unique_ids": len(ids),
            "formal_ids_in_all_three": len(both),
            "formal_ids_with_identical_ordered_action_names_and_arguments": sum(action_signature(old[i]) == action_signature(tau[i]) for i in both),
            "formal_ids_with_nonempty_historical_action_list": sum(bool(action_signature(tau[i])) for i in both),
            "new_task_rows": len(new)}


if __name__ == "__main__":
    for folder, expected in SOURCES.items():
        revision = subprocess.check_output(["git", "-C", str(folder), "rev-parse", "HEAD"], text=True).strip()
        if revision != expected:
            raise ValueError(f"Pinned source checkout required for {folder.name}")
    result = {
        "scope": "Dataset cardinalities, design dependence, released archive schemas, and historical source-ID overlap only.",
        "source_commits": {p.name: sha for p, sha in SOURCES.items()}, "interruptbench": combined_inventory(),
        "agentchangebench_new_domains": {domain: change_domain(domain) for domain in ("banking", "education")},
        "agentchangebench_historical_overlap": {d: tau_overlap(d) for d in ("airline", "retail")},
        "provider_requests": 0, "model_cost_usd": 0, "source_sha256": hashes,
    }
    out = ROOT / "results/external_validation/interrupt_inventory.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
