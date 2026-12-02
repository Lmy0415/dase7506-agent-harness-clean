"""Freeze task IDs using only static task definitions, before any scored trace is opened."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / ".upstream/agentchangebench"
PIN = "22f2cec4ac0ec6c4d68b2fab856da78054c8980b"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def select(domain):
    path = UPSTREAM / "data/tau2/domains" / domain / "tasks.json"
    tasks = json.loads(path.read_bytes())
    pairs = defaultdict(dict)
    for task in tasks:
        shift = task["user_scenario"]["goal_shifts"]
        if shift["required_shifts"] < 1:
            continue
        criteria = task["evaluation_criteria"]
        if "action_sets" in criteria:
            tools = [sorted({a["function_name"] for a in step["allowed_tools"]}) for step in criteria["action_sets"]]
        else:
            tools = [[a["name"]] for a in criteria["actions"]]
        goal, template = digest(shift["goals"]), digest(tools)
        candidates = pairs[goal].setdefault(template, [])
        candidates.append((digest(["acb-ext-v1", domain, task["id"]]), task["id"]))
    template_to_goal = {}

    def match(goal, visited):
        for template in sorted(pairs[goal]):
            if template in visited:
                continue
            visited.add(template)
            if template not in template_to_goal or match(template_to_goal[template], visited):
                template_to_goal[template] = goal
                return True
        return False

    for goal in sorted(pairs):
        match(goal, set())
    ordered = [(goal, template, True) for template, goal in sorted(template_to_goal.items())]
    chosen = {goal for goal, _, _ in ordered}
    for goal in sorted(pairs.keys() - chosen):
        if len(ordered) >= 24:
            break
        template = min(pairs[goal], key=lambda k: min(pairs[goal][k]))
        ordered.append((goal, template, False))
    rows = [{"id": min(pairs[g][t])[1], "goal_signature": g, "action_template_signature": t,
             "distinct_on_both": primary} for g,t,primary in ordered]
    return {"task_definitions_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "eligible_task_ids": sum(len(ids) for d in pairs.values() for ids in d.values()),
            "maximum_distinct_on_both": len(template_to_goal), "selected": rows}


if __name__ == "__main__":
    inv = json.loads((ROOT/"results/external_validation/interrupt_inventory.json").read_bytes())
    manifest = {"pin": PIN, "feasibility_commit": "bf6b3be", "domains": {}}
    for domain in ("banking", "education"):
        group = select(domain)
        rel = f".upstream/agentchangebench/data/simulations/{domain}_4o_cnew.json"
        group.update(archive=rel, archive_sha256=inv["source_sha256"][rel])
        manifest["domains"][domain] = group
        print(domain, len(group["selected"]), group["maximum_distinct_on_both"])
    (ROOT/"protocol/ext_acb_frozen.json").write_text(json.dumps(manifest,indent=2)+"\n")
