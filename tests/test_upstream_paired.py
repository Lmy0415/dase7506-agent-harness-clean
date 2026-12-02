import pytest

from src.upstream_paired import summarize_paired


def row(idx, arm, condition, value, status="scored"):
    return {"cohort": "formal", "arm": arm, "intervention_idx": idx,
            "condition": condition, "pass": value, "status": status}


def test_two_standalone_denominators_and_common_family_pairs():
    rows = []
    # idx, H B, custom B, H A_to_B, custom A_to_B
    for idx, hb, cb, hab, cab in (
        (1, True, True, True, False), (2, True, False, False, True), (3, False, True, True, True)
    ):
        for arm, b, ab in (("H", hb, hab), ("custom", cb, cab)):
            rows.extend([row(idx, arm, "B", b), row(idx, arm, "A_to_B", ab)])
    result = summarize_paired(rows, {"formal": [1, 2, 3]})["formal"]
    assert result["arms"]["H"]["adaptation_given_own_B_pass"]["pass"] == 1
    assert result["arms"]["custom"]["adaptation_given_own_B_pass"]["pass"] == 1
    assert result["arms"]["H"]["adaptation_given_own_B_pass"]["n"] == 2
    joint = result["common_B_pass"]
    assert joint["ids"] == [1] and joint["paired_A_to_B"]["H_only"] == 1
    paired = result["paired"]["A_to_B"]
    assert (paired["H_only"], paired["custom_only"], paired["both_pass"]) == (1, 1, 1)
    assert paired["complete_pair_delta"] == 0


def test_invalid_replay_and_missing_cells_keep_full_denominator():
    rows = [row(1, "H", "A_to_B", True, "replay_observation_mismatch"),
            row(1, "custom", "A_to_B", True, "resource_limit"),
            row(2, "H", "A_to_B", True)]
    out = summarize_paired(rows, {"formal": [1, 2, 3]})["formal"]
    arm = out["arms"]["H"]
    assert arm["conditions"]["A_to_B"]["possible_rate"] == [1/3, 1]
    assert arm["conditions"]["A_to_B"]["raw_rate"] is None
    assert arm["raw_status_outcomes"]["A_to_B"]["replay_observation_mismatch"]["pass"] == 1
    pair = out["paired"]["A_to_B"]
    assert pair["known_pairs"] == 0 and pair["complete_pair_delta_ci95"] is None
    assert pair["all_family_delta_bounds"] == [-2/3, 2/3]
    assert out["common_B_pass"]["arms"]["H"]["wilson_point"] is None


def test_no_discordance_has_nonzero_small_sample_uncertainty():
    rows = [row(i, a, "A", True) for i in (1, 2, 3) for a in ("H", "custom")]
    paired = summarize_paired(rows, {"formal": [1, 2, 3]})["formal"]["paired"]["A"]
    bound = 1 - 0.0125**(1/3)
    assert paired["complete_pair_delta_ci95"] == pytest.approx([-bound, bound])
    assert paired["all_family_delta_bounds"] == [0, 0]


def test_duplicate_or_extra_rows_refused():
    r = row(2, "H", "B", True)
    with pytest.raises(ValueError):
        summarize_paired([r, r], {"formal": [2]})
    with pytest.raises(ValueError):
        summarize_paired([r], {"formal": []})
