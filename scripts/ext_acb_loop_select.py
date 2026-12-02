"""List one ID per remaining ordered goal, without using results or a simulator."""
import json
from pathlib import Path
from scripts.ext_acb_select import ROOT, UPSTREAM, digest


def main():
    first = json.loads((ROOT / "protocol/ext_acb_frozen.json").read_bytes())
    out = {}
    for domain, cfg in first["domains"].items():
        used = {r["goal_signature"] for r in cfg["selected"]}
        candidates = {}
        tasks = json.loads((UPSTREAM/"data/tau2/domains"/domain/"tasks.json").read_bytes())
        for task in tasks:
            shift = task["user_scenario"]["goal_shifts"]
            signature = digest(shift["goals"])
            if shift["required_shifts"] > 0 and signature not in used:
                candidates.setdefault(signature, []).append((digest(["acb-ext-v1",domain,task["id"]]),task["id"]))
        out[domain] = [{"id":min(ids)[1],"goal_signature":goal} for goal,ids in sorted(candidates.items())]
        print(domain,len(out[domain]))
    (ROOT/"protocol/ext_acb_loop_holdout.json").write_text(json.dumps(out,indent=2)+"\n")


if __name__ == "__main__":
    main()
