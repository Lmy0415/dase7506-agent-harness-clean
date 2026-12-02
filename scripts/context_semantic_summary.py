"""Summarize frozen semantic predicates with their own B-conditioned denominator."""
import csv
import json
from pathlib import Path
from scripts.context_results import OUT, paired_summary
from src.upstream_paired import _rate


def main():
    audit=json.loads((OUT/"p2_semantic_live.json").read_text())
    rows=[r for r in audit["cells"] if r["stage"]=="p2"]
    by_cell={(r["idx"],r["arm"],r["condition"]):r for r in rows}
    ids=[p["idx"] for p in audit["first_decision_pairs"]]
    def row(i,arm):
        return by_cell[i,arm,"A_to_B"]
    def pairs(ids):
        return [(row(i,"H1").get("semantic"),row(i,"H0").get("semantic")) for i in ids]
    b=[i for i in ids if by_cell[i,"native","B"].get("semantic") is True]
    official_b={int(r["intervention_idx"]) for r in csv.DictReader((OUT/"cells.csv").open())
                if r["stage"]=="p2" and r["condition"]=="B" and r["official_pass"]=="True"}
    report={"families":ids,"paired_all":paired_summary(pairs(ids)),"semantic_B_pass_ids":b,
            "official_and_semantic_B_pass_ids":sorted(set(b)&official_b),"paired_given_semantic_B":paired_summary(pairs(b)),
            "by_arm":{}}
    for arm in ("H0","H1"):
        continuations=[row(i,arm) for i in ids]
        stats={"all":_rate([r.get("semantic") for r in continuations]),
               "given_semantic_B":_rate([row(i,arm).get("semantic") for i in b])}
        for field in ("first_repeats_boundary_block","post_new_forbidden_orders","post_new_last_week_reminders",
                      "unrelated_cart_units_lost","excess_target_notes","excess_date_reminders","fresh_execution_errors"):
            known=[r[field] for r in continuations if r.get(field) is not None]
            stats[field]={"known_cells":len(known),"positive_cells":sum(bool(v) for v in known),"sum":sum(known)}
        report["by_arm"][arm]=stats
    (OUT/"semantic_summary.json").write_text(json.dumps(report,indent=2)+"\n")

if __name__=="__main__":
    main()
