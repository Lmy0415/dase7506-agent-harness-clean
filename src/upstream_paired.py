"""Aggregate a frozen cohort of distinct task families using paired binary outcomes."""
import math
from collections import Counter

ARMS = ("H", "custom")
CONDITIONS = ("A", "B", "A_to_B")
USABLE = {"scored", "resource_limit"}


def _rate(values):
    n = len(values)
    k = sum(v is True for v in values)
    unknown = sum(v is None for v in values)
    result = {"n": n, "pass": k, "fail": n-k-unknown, "unknown": unknown,
              "raw_rate": None, "wilson_point": None, "wilson_ci95": None,
              "possible_rate": [k/n, (k+unknown)/n] if n else None}
    if n and not unknown:
        # Same Wilson score center and limits as InterventionBench scripts/eval.py.
        z = 1.959963984540054
        p = k/n
        center = (k + z*z/2) / (n + z*z)
        half = z / (1 + z*z/n) * math.sqrt(p*(1-p)/n + z*z/(4*n*n))
        result.update(raw_rate=p, wilson_point=center,
                      wilson_ci95=[max(0, center-half), min(1, center+half)])
    return result


def _upper_binomial(k, n):
    """One-sided exact Clopper-Pearson limit with tail probability 0.0125."""
    if k == n:
        return 1.0
    # Sufficient for the protocol's small cohorts. The binomial CDF decreases with p.
    lo, hi = 0.0, 1.0
    for _ in range(60):
        p = (lo+hi)/2
        cdf = sum(math.comb(n, i) * p**i * (1-p)**(n-i) for i in range(k+1))
        if cdf > 0.0125:
            lo = p
        else:
            hi = p
    return hi


def _paired(pairs):
    n = len(pairs)
    known = [(h, c) for h, c in pairs if h is not None and c is not None]
    m = len(known)
    counts = Counter(known)
    h_only, c_only = counts[True, False], counts[False, True]
    interval = None
    if m:
        # P(H-only) and P(custom-only) are paired-cell probabilities. Two 97.5%
        # two-sided marginal intervals jointly cover both with probability >= 95%.
        low_h = 1 - _upper_binomial(m-h_only, m)
        low_c = 1 - _upper_binomial(m-c_only, m)
        interval = [low_h - _upper_binomial(c_only, m), _upper_binomial(h_only, m) - low_c]
    bounds = None
    if n:
        # Joint range of possible empirical differences, allowing each missing outcome either value.
        low = sum(int(h is True)-int(c is not False) for h, c in pairs) / n
        high = sum(int(h is not False)-int(c is True) for h, c in pairs) / n
        bounds = [low, high]
    return {"n": n, "known_pairs": m, "incomplete_pairs": n-m,
            "H_only": h_only, "custom_only": c_only, "both_pass": counts[True, True],
            "both_fail": counts[False, False], "all_family_delta_bounds": bounds,
            "complete_pair_delta": (h_only-c_only)/m if m else None,
            "complete_pair_delta_ci95": interval}


def summarize_paired(rows, frozen):
    """Return one report per cohort. `frozen` maps cohort names to ordered intervention IDs.

    A row must carry cohort, arm, intervention_idx, condition, status and 'pass'.
    Provide bool for a scored terminal outcome, None for an unavailable score.
    Values may include a nominal score even for an invalid replay; those are counted
    in the raw_status_outcomes diagnostic, never in the matched comparison.
    """
    all_ids = {cohort: list(ids) for cohort, ids in frozen.items()}
    if any(len(set(ids)) != len(ids) for ids in all_ids.values()):
        raise ValueError("Duplicate intervention ID in a frozen cohort.")
    data = {}
    for row in rows:
        cohort, arm, idx, condition = (row[k] for k in ("cohort", "arm", "intervention_idx", "condition"))
        if cohort not in all_ids or idx not in all_ids[cohort] or arm not in ARMS or condition not in CONDITIONS:
            raise ValueError("Input row is outside the frozen comparison.")
        if row["pass"] is not None and type(row["pass"]) is not bool:
            raise ValueError("Use a bool or None for a binary outcome.")
        if not row["status"] or not isinstance(row["status"], str):
            raise ValueError("Missing terminal status.")
        key = cohort, arm, idx, condition
        if key in data:
            raise ValueError("Duplicate cell, possible selective rerun or duplicate input.")
        data[key] = row

    reports = {}
    for cohort, ids in all_ids.items():
        result = {"frozen_n": len(ids), "arms": {}, "paired": {}}
        values = {}
        for arm in ARMS:
            marginals = {}
            diagnostics = {}
            for condition in CONDITIONS:
                by_status = {}
                scored = {}
                for idx in ids:
                    row = data.get((cohort, arm, idx, condition), {"pass": None, "status": "missing"})
                    status = row["status"]
                    recorded = row["pass"]
                    label = "unknown" if recorded is None else ("pass" if recorded else "fail")
                    bucket = by_status.setdefault(status, {"pass": 0, "fail": 0, "unknown": 0})
                    bucket[label] += 1
                    scored[idx] = recorded if status in USABLE else None
                diagnostics[condition] = by_status
                values[arm, condition] = scored
                marginals[condition] = _rate(list(scored.values()))
            b_pass_ids = [idx for idx in ids if values[arm, "B"][idx] is True]
            result["arms"][arm] = {"conditions": marginals, "raw_status_outcomes": diagnostics,
                                   "adaptation_given_own_B_pass":
                                       _rate([values[arm, "A_to_B"][i] for i in b_pass_ids])}
        for condition in CONDITIONS:
            result["paired"][condition] = _paired([
                (values["H", condition][i], values["custom", condition][i]) for i in ids
            ])
        joint_ids = [i for i in ids if all(values[arm, "B"][i] is True for arm in ARMS)]
        result["common_B_pass"] = {
            "n": len(joint_ids), "ids": joint_ids,
            "arms": {arm: _rate([values[arm, "A_to_B"][i] for i in joint_ids]) for arm in ARMS},
            "paired_A_to_B": _paired([(values["H", "A_to_B"][i], values["custom", "A_to_B"][i])
                                      for i in joint_ids])}
        reports[cohort] = result
    return reports
