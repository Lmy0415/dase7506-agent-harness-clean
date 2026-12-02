"""Freeze family exposure from project provenance before generating a new model suffix."""
import csv
import hashlib
import json
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from scripts.upstream_cell import DATA, PIN, ROOT

ARCHIVE = "0f87278ba3921be73ff7b3536996a6788a152322"
KINDS = ("Add", "Swap", "Drop")
SALT = "dase7506-context-integrity-v1"

def freeze():
    files = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", ARCHIVE], cwd=ROOT, text=True).splitlines()
    def archived(name):
        return subprocess.check_output(["git", "show", f"{ARCHIVE}:{name}"], cwd=ROOT, text=True)
    rows = [json.loads(line) for line in DATA.read_text().splitlines()]
    excluded = defaultdict(set)
    def note(row, reason):
        fam = row.get("family_id") or (row.get("base_task_id") or row.get("task_id") or "").split("_")[0]
        if re.fullmatch("[a-f0-9]{7}", fam):
            excluded[fam].add(reason)
    for name in files:
        if name.startswith("results/") and name.endswith(".csv"):
            for r in csv.DictReader(archived(name).splitlines()):
                # The historical loop emitted this placeholder by looking up an ID in
                # its rule dictionary. It did not open a task or run a model.
                if r.get("decision") != "annotation_unavailable":
                    note(r, name)
        if name.startswith(("src/", "scripts/", "tests/")) and name.endswith(".py"):
            source = archived(name)
            for fam in re.findall(r"\b([a-f0-9]{7})_\d+\b", source):
                excluded[fam].add(name)
            if name.endswith("annotations.py"):
                for idx in re.findall(r"^\s*(\d{1,4}):", source, re.M):
                    note(rows[int(idx)], name)
    common = Path(subprocess.check_output(["git","rev-parse","--path-format=absolute","--git-common-dir"], cwd=ROOT,text=True).strip()).parent
    pilot = json.loads((common/"artifacts/raw/pilot_batch/progress.json").read_text())
    for entry in pilot.values():
        if entry["status"] != "annotation_unavailable":
            note(entry, "local historical pilot register")
    conflicts = set(json.loads((DATA.parent/"known_limitations.json").read_text())["intervention_idx"])
    eligible = [r for r in rows if not (r.get("skip") or r.get("_skipped"))
                and r.get("modified_spec_b") and r.get("evaluation_code") and r.get("intervention_text")
                and r["intervention_idx"] not in conflicts and r["type"].endswith(KINDS)]
    pool = {r["base_task_id"].split("_")[0] for r in eligible}
    remaining = pool - excluded.keys()
    def rank(r):
        return hashlib.sha256(f"{SALT}|{r['base_task_id']}|{r['intervention_idx']}".encode()).digest()
    candidates = sorted((r for r in eligible if r["base_task_id"].split("_")[0] in remaining),key=rank)
    cohorts = [("p1", ["Add"]), ("p2", list(KINDS)*40)]
    selected = set()
    output = {}
    for cohort, sequence in cohorts:
        tasks = []
        for kind in sequence:
            row = next((r for r in candidates if r["type"].endswith(kind) and r["base_task_id"].split("_")[0] not in selected), None)
            if row is None: continue
            task = {key:row[key] for key in ("base_task_id","type","intervention_idx")}
            task["family_id"] = task["base_task_id"].split("_")[0]
            selected.add(task["family_id"])
            tasks.append(task)
        output[cohort] = dict(cohort=cohort,commit=PIN,model="deepseek-flash",thinking="disabled",
                   conditions=["A","B","A_to_B"],official_max_steps=40, official_max_output_tokens=2048,inject_fraction=.5,
                   sha256_data=hashlib.sha256(DATA.read_bytes()).hexdigest(),tasks=tasks)
    assert selected == remaining
    output["exposure"] = dict(archive=ARCHIVE,rank_salt=SALT,eligible_rows=len(eligible),
         eligible_families=len(pool),historically_exposed=len(pool & excluded.keys()),
         remaining=sorted(remaining),family_exclusions={k:sorted(v) for k,v in sorted(excluded.items()) if k in pool})
    for name,value in output.items():
        path=ROOT/f"protocol/context_{name}.json"
        content=json.dumps(value,indent=2,sort_keys=True)+"\n"
        if path.exists() and path.read_text()!=content: raise RuntimeError(f"Existing freeze differs at {path.name}")
        path.write_text(content)
    print({k:[(t["intervention_idx"],t["type"]) for t in output[k]["tasks"]] for k in ("p1","p2")})

if __name__=="__main__":
    freeze()
