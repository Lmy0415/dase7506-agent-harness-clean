"""Compare Git object identities for the release and each episode archive's stated revision."""
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / ".upstream/agentchangebench"


def git(*args):
    return subprocess.check_output(["git", "-C", str(UPSTREAM), *args], text=True).strip()


def main():
    manifest = json.loads((ROOT / "protocol/ext_acb_frozen.json").read_bytes())
    pinned = manifest["pin"]
    data = {}
    for domain, group in manifest["domains"].items():
        archived = json.loads((ROOT / group["archive"]).read_bytes())["info"]["git_commit"]
        paths = ["src/tau2/agent", "src/tau2/environment", "src/tau2/orchestrator", "src/tau2/meta",
                 "src/tau2/utils/llm_utils.py", "src/tau2/data_model/message.py",
                 "src/tau2/data_model/simulation.py", f"src/tau2/domains/{domain}", "src/tau2/evaluator",
                 "src/tau2/metrics/tsr.py", f"data/tau2/domains/{domain}/tasks.json"]
        paths.append(f"data/tau2/domains/{domain}/" + ("db.toml" if domain == "banking" else "db.json"))
        objects = {}
        for path in paths:
            old = git("rev-parse", f"{archived}:{path}")
            new = git("rev-parse", f"{pinned}:{path}")
            objects[path] = {"archive_revision_object": old, "release_object": new, "equal": old == new}
        data[domain] = {"archive_declared_revision": archived, "release_revision": pinned, "objects": objects}
    out = ROOT / "results/external_validation/acb_lineage.json"
    out.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    for domain, group in data.items():
        print(domain, "Git paths with differences:", [k for k,v in group["objects"].items() if not v["equal"]])


if __name__ == "__main__":
    main()
