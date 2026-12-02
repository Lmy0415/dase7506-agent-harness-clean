"""Cross-check public cohort, transport, effect, original score and sensitivity records."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results/external_validation"


def load(name):
    return json.loads((RESULTS / f"acb_{name}.json").read_bytes())


def main():
    cohorts = json.loads((ROOT / "protocol/ext_acb_frozen.json").read_bytes())["domains"]
    frozen = {(domain,r["id"]):r for domain,group in cohorts.items() for r in group["selected"]}
    receipts, effects, scores, sensitivity = (load(k) for k in ("receipts","effects","scores","error_sensitivity"))
    def by_key(rows, id_field):
        keys = {(r["domain"],r[id_field]): r for r in rows}
        if len(rows) != len(keys) or keys.keys() != frozen.keys():
            raise ValueError("Task roster mismatch")
        return keys
    receipt_rows = by_key(receipts["cases"], "task_id")
    effect_rows = by_key([dict(r,domain=domain) for domain,rows in effects["cases"].items() for r in rows], "id")
    score_rows = by_key(scores["rows"], "id")
    sens_rows = by_key(sensitivity["cases"], "id")
    for key, task in frozen.items():
        r, e, s, v = (table[key] for table in (receipt_rows,effect_rows,score_rows,sens_rows))
        assert all(row["distinct_on_both"] == task["distinct_on_both"] for row in (r,e,s))
        assert r["counts"]["assistant_requested_tools"] == e["counts"].get("scheduled_calls",0) == v["original"]["total_calls"]
        assert e["counts"].get("strict_matched_calls",0) <= r["counts"]["assistant_requested_tools"]
        assert v["original"]["total_calls"] == v["sensitivity_v1"]["total_calls"]
        assert s["simulation_count"] == 1
    for domain,group in cohorts.items():
        rows=group["selected"]
        strict=[r for r in rows if r["distinct_on_both"]]
        assert len(rows) == len({r["goal_signature"] for r in rows})
        assert len(strict) == len({r["action_template_signature"] for r in strict}) == group["maximum_distinct_on_both"]
    holdout_manifest = json.loads((ROOT/"protocol/ext_acb_loop_holdout.json").read_bytes())
    loops = load("loop_holdout")
    held = {(domain,r["id"]) for domain,group in holdout_manifest.items() for r in group}
    assert not frozen.keys() & held
    for label, expected in (("discovery",set(frozen)),("holdout",held)):
        rows = [r for r in loops["cases"] if r["cohort"]==label]
        assert len(rows)==len(expected) and {(r["domain"],r["id"]) for r in rows}==expected
    for domain, group in holdout_manifest.items():
        previous = {r["goal_signature"] for r in cohorts[domain]["selected"]}
        new = {r["goal_signature"] for r in group}
        assert len(new)==len(group) and not new & previous
    print(f"{len(held)} additional goals verified disjoint from discovery")
    print(f"{len(frozen)} public task records align, {sum(r['distinct_on_both'] for r in frozen.values())} distinct on both signatures")


if __name__ == "__main__":
    main()
