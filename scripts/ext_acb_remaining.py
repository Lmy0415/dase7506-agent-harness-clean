"""Count residual source-task coverage for the candidate campus-resource loop cue."""
import hashlib
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    frame = json.loads((ROOT/"protocol/ext_acb_frozen.json").read_bytes())["domains"]["education"]
    holdout = json.loads((ROOT/"protocol/ext_acb_loop_holdout.json").read_bytes())["education"]
    used = {r["id"] for r in [*frame["selected"], *holdout]}
    raw = (ROOT/".upstream/agentchangebench/data/tau2/domains/education/tasks.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == frame["task_definitions_sha256"]
    groups = defaultdict(set)
    for task in json.loads(raw):
        goals = task["user_scenario"]["goal_shifts"]
        if goals["required_shifts"] > 0:
            pattern = tuple(action["name"] for action in task["evaluation_criteria"]["actions"])
            groups[(tuple(goals["goals"]),pattern)].add(task["id"])
    used_groups = {g for g, ids in groups.items() if used.intersection(ids)}
    used_goals = {goal for goal, _ in used_groups}
    new_joint = groups.keys() - used_groups
    eligible = {g for g in groups if "search_campus_resources" in g[1]}
    unseen_ids = set.union(*groups.values()) - used
    totals = {"source": "AgentChangeBench education, static definition census",
              "remaining_ids": len(unseen_ids), "unseen_ordered_goals": len({g for g,_ in groups} - used_goals),
              "unseen_joint_templates": len(new_joint), "unseen_joint_templates_prescribing_resource_search": len(new_joint & eligible),
              "unused_ids_prescribing_resource_search": sum(len(groups[g] & unseen_ids) for g in eligible),
              "scope": "Optional resource calls can also arise where the official tool rubric does not prescribe one."}
    (ROOT/"results/external_validation/acb_remaining.json").write_text(json.dumps(totals,indent=2)+"\n")
    print(json.dumps(totals))


if __name__ == "__main__":
    main()
