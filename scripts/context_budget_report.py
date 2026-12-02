"""Export public counts and costs for each study phase, reconciled to the shared ledger."""
from collections import Counter
import csv
import json
from pathlib import Path

from src import upstream_budget as budget

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "results/context_integrity"
FIELDS = ("attempts", "settled", "open", "input_tokens", "output_tokens", "cache_hit_tokens",
          "settled_nano_usd", "held_nano_usd")


def main():
    cells = budget.cell_usage()
    report = budget.preflight()
    report.pop("deepseek_credential_present")
    phases = {stage: Counter() for stage in budget.STAGE_LIMITS}
    rows = []
    for cell, r in sorted(cells.items()):
        stage = cell.split("/", 1)[0]
        phases[stage].update({k:r[k] for k in FIELDS})
        rows.append({"cell":cell, **{k:r[k] for k in FIELDS}})
    for stage, p in phases.items():
        check = report["stages"][stage]
        if (p["settled_nano_usd"] != check["settled_nano_usd"] or
                p["held_nano_usd"] != check["held_nano_usd"] or p["open"] != check["open_attempts"]):
            raise ValueError("Ledger changed during export; retry after current jobs finish")
        check.update({k:p[k] for k in FIELDS})
    if report["settled_nano_usd"] + report["held_nano_usd"] + report["available_nano_usd"] != budget.BUDGET:
        raise ValueError("Project totals failed to reconcile")
    DEST.mkdir(parents=True, exist_ok=True)
    with (DEST/"budget_cells.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f,fieldnames=("cell",*FIELDS),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (DEST/"budget_close.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps({k:v for k,v in report.items() if k!="stages"}))


if __name__ == "__main__":
    main()
