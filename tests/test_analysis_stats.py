"""Tests of analysis/stats.py: bootstrap, paired differences, Holm, summaries, calibration, replay-vs-live (DESIGN 9.1-9.2, 8)."""

from __future__ import annotations                                       # type hints may name classes defined further down
import math                                                              # isnan
import numpy as np                                                       # arrays and seeded draws
import pandas as pd                                                      # data frames
import pytest                                                            # test runner
from contracts import MUST_FAULTS                                        # fault order of belief vectors
from analysis import stats                                               # module under test (does not exist yet)

COMPONENTS = ["cost_tests_s", "cost_repairs_s", "cost_damage_s", "cost_agent_s", "cost_escalation_s", "cost_outage_s"]  # the six cost terms


def inc(arm="A", seed=1, tau="0.9", fault="dns_service_down", **kw):    # one IncidentResult-shaped row as a dict
    """One incident row with neutral defaults; keyword arguments override any column; total = sum of the six terms unless given."""
    row = {"incident_id": f"replay-{arm}-{tau}-{fault}-{seed}", "arm": arm, "tau": tau, "mode": "replay", "cost_model": "v1.1-R2",  # identity
           "seed": seed, "fault_id": fault, "instance_id": f"{fault}__i0", "ticket_pc": "pc_1_1_1_1"}  # which incident
    row.update({c: 0.0 for c in COMPONENTS})                             # all cost terms zero
    row.update({"tokens_in": 0, "tokens_out": 0, "restored": True, "escalated": False, "n_tests": 0, "n_repairs": 0,  # outcome block
                "n_wrong_repairs": 0, "first_repair_correct": None, "first_repair_confidence": None, "n_failed_repairs": 0,  # safety
                "new_failures": 0, "t_restore_s": 0.0})                  # time
    total = kw.pop("cost_total_s", None)                                 # explicit total, if the test wants one
    row.update(kw)                                                       # overrides
    row["cost_total_s"] = float(sum(row[c] for c in COMPONENTS)) if total is None else total  # total
    return row                                                           # the dict


def frame(rows):                                                         # list of dicts -> DataFrame
    """DataFrame from rows."""
    return pd.DataFrame(rows)                                            # plain frame


def cost_rows(arm, costs, tau="0.9", fault="dns_service_down", first_seed=1):  # one arm, given totals, consecutive seeds
    """Rows of one arm whose cost_total_s are the given numbers, seeds first_seed, first_seed+1, ..."""
    return [inc(arm, first_seed + i, tau, fault, cost_total_s=float(c)) for i, c in enumerate(costs)]  # one row per cost


def row_of(df, **where):                                                 # the single row of a result frame matching column=value
    """Select the one row where every given column equals its value (compared as text, so 0.9 and "0.9" agree)."""
    mask = pd.Series(True, index=df.index)                               # start with everything
    for col, val in where.items():                                       # each condition
        mask &= df[col].astype(str) == str(val)                          # compare as text
    assert mask.sum() == 1, f"expected one row for {where}, found {int(mask.sum())}"  # exactly one
    return df[mask].iloc[0]                                              # the row


# ---------------------------------------------------------------- bootstrap_mean_ci
def test_bootstrap_basic_interval_contains_mean():                       # 1..5 has mean 3 exactly (15 / 5)
    """The point estimate is the plain mean and the interval stays inside the data range around it."""
    mean, lo, hi = stats.bootstrap_mean_ci([1, 2, 3, 4, 5], n_boot=2000)  # small n_boot for speed
    assert mean == pytest.approx(3.0)                                    # (1+2+3+4+5)/5 = 3
    assert 1.0 <= lo < 3.0 < hi <= 5.0                                   # a resampled mean cannot leave [min, max]


def test_bootstrap_constant_sample_has_zero_width():                     # every resample of [7]*5 has mean 7
    """A constant sample gives mean = lo = hi."""
    assert stats.bootstrap_mean_ci([7, 7, 7, 7, 7], n_boot=200) == (7.0, 7.0, 7.0)  # no spread at all


def test_bootstrap_single_value():                                       # one incident: every resample is that incident
    """One value gives (v, v, v)."""
    assert stats.bootstrap_mean_ci([5.0], n_boot=100) == (5.0, 5.0, 5.0)  # degenerate but defined


def test_bootstrap_empty_gives_nan():                                    # nothing to average
    """An empty sample gives NaN for all three numbers, no exception."""
    mean, lo, hi = stats.bootstrap_mean_ci([], n_boot=100)               # empty input
    assert math.isnan(mean) and math.isnan(lo) and math.isnan(hi)        # all NaN


def test_bootstrap_drops_nan_values():                                   # pinned: NaN entries are ignored
    """NaN entries are dropped before resampling, so [1,2,3,nan] equals [1,2,3]."""
    assert stats.bootstrap_mean_ci([1, 2, 3, float("nan")], n_boot=300) == stats.bootstrap_mean_ci([1, 2, 3], n_boot=300)  # same result


def test_bootstrap_all_nan_gives_nan():                                  # nothing left after dropping
    """A sample of only NaN behaves like an empty one."""
    assert all(math.isnan(v) for v in stats.bootstrap_mean_ci([float("nan")] * 3, n_boot=50))  # three NaN


def test_bootstrap_deterministic_and_seed_sensitive():                   # rule 7: seeded draws
    """Same seed gives identical output; another seed gives another interval."""
    values = list(np.random.default_rng(0).normal(100, 20, 30))          # 30 invented costs
    a = stats.bootstrap_mean_ci(values, n_boot=500, seed=1)              # first run
    b = stats.bootstrap_mean_ci(values, n_boot=500, seed=1)              # same seed
    c = stats.bootstrap_mean_ci(values, n_boot=500, seed=2)              # other seed
    assert a == b                                                        # byte-identical
    assert a[0] == c[0] and (a[1], a[2]) != (c[1], c[2])                 # mean is seed free, interval is not


def test_bootstrap_default_seed_is_the_frozen_one():                     # DESIGN 9.2: seed 20261014
    """Omitting seed equals passing 20261014."""
    values = [3.0, 9.0, 4.0, 15.0, 8.0, 1.0]                             # any sample
    assert stats.bootstrap_mean_ci(values, n_boot=200) == stats.bootstrap_mean_ci(values, n_boot=200, seed=20261014)  # same


def test_bootstrap_level_widens_interval():                              # 99 % must contain 50 % (same seed, same draws)
    """A higher level gives an interval at least as wide."""
    values = list(np.random.default_rng(3).normal(50, 10, 25))           # sample
    _, lo50, hi50 = stats.bootstrap_mean_ci(values, n_boot=1000, level=0.5)   # narrow
    _, lo99, hi99 = stats.bootstrap_mean_ci(values, n_boot=1000, level=0.99)  # wide
    assert lo99 <= lo50 and hi99 >= hi50                                 # nested


def test_bootstrap_accepts_numpy_and_series():                           # callers pass columns
    """Series and arrays are fine input."""
    ser = pd.Series([1.0, 2.0, 3.0])                                     # a column
    assert stats.bootstrap_mean_ci(ser, n_boot=100) == stats.bootstrap_mean_ci(np.array([1.0, 2.0, 3.0]), n_boot=100)  # same


# ---------------------------------------------------------------- paired_diff
def test_paired_diff_hand_values():
    """x = 10,20,30 and y = 8,22,27 on seeds 1..3: differences (x minus y) 2, -2, 3, mean (2 - 2 + 3) / 3 = 1."""
    df = frame(cost_rows("X", [10, 20, 30]) + cost_rows("Y", [8, 22, 27]))  # paired by seed
    out = stats.paired_diff(df, "X", "Y", "0.9", n_boot=500)             # call
    assert out["mean_diff"] == pytest.approx(1.0)                        # worked above
    assert out["n_pairs"] == 3 and out["n_dropped"] == 0                 # all paired
    assert out["lo"] <= 1.0 <= out["hi"]                                 # the interval holds the mean
    assert set(out) >= {"mean_diff", "lo", "hi", "n_pairs", "n_dropped", "wilcoxon_p"}  # documented keys


def test_paired_diff_sign_is_x_minus_y():                                # swapping arms flips the sign
    """Swapping the arms negates the mean difference."""
    df = frame(cost_rows("X", [10, 20, 30]) + cost_rows("Y", [1, 2, 3]))  # X dearer
    assert stats.paired_diff(df, "X", "Y", "0.9", n_boot=100)["mean_diff"] == pytest.approx(18.0)   # (9+18+27)/3
    assert stats.paired_diff(df, "Y", "X", "0.9", n_boot=100)["mean_diff"] == pytest.approx(-18.0)  # reversed


def test_paired_diff_pairs_on_seed_not_on_row_order():                   # rows shuffled
    """Pairing uses the seed column, so row order is irrelevant."""
    rows = cost_rows("X", [10, 20, 30]) + cost_rows("Y", [8, 22, 27])    # ordered
    shuffled = [rows[i] for i in (4, 0, 5, 2, 1, 3)]                     # scrambled
    assert stats.paired_diff(frame(shuffled), "X", "Y", "0.9", n_boot=100)["mean_diff"] == pytest.approx(1.0)  # unchanged


def test_paired_diff_drops_and_counts_unpaired_seeds():                  # seeds 1,2,3 for X; 2,3,4,5 for Y
    """Seeds present in one arm only are dropped and counted: 1 (X only), 4 and 5 (Y only) = 3 dropped."""
    df = frame(cost_rows("X", [10, 20, 30], first_seed=1) + cost_rows("Y", [21, 33, 99, 99], first_seed=2))  # overlap on 2 and 3
    out = stats.paired_diff(df, "X", "Y", "0.9", n_boot=100)             # call
    assert out["n_pairs"] == 2 and out["n_dropped"] == 3                 # seeds 2, 3 paired; 1, 4, 5 dropped
    assert out["mean_diff"] == pytest.approx(-2.0)                       # X seed 2 = 20 vs Y seed 2 = 21; X 30 vs Y 33: (-1 - 3) / 2 = -2


def test_paired_diff_pairs_only_within_same_tau():                       # tau is part of the key
    """An incident of the other tau never pairs."""
    df = frame(cost_rows("X", [10, 20], tau="0.9") + cost_rows("Y", [5, 5], tau="0.9") + cost_rows("Y", [500, 500], tau="0.7"))  # decoys at 0.7
    out = stats.paired_diff(df, "X", "Y", "0.9", n_boot=100)             # only the 0.9 rows
    assert out["n_pairs"] == 2 and out["mean_diff"] == pytest.approx(10.0)  # (5 + 15) / 2


def test_paired_diff_accepts_float_tau():                                # CSV readers turn "0.9" into 0.9
    """tau as float matches a tau column read as float or text."""
    df = frame(cost_rows("X", [4, 6]) + cost_rows("Y", [1, 1]))          # tau column holds text
    assert stats.paired_diff(df, "X", "Y", 0.9, n_boot=100)["n_pairs"] == 2  # float argument still matches
    df["tau"] = df["tau"].astype(float)                                  # column as a float, as read_csv would give
    assert stats.paired_diff(df, "X", "Y", "0.9", n_boot=100)["n_pairs"] == 2  # text argument still matches


def test_paired_diff_wilcoxon_exact_p():
    """Differences 1..6, all positive: exact two-sided Wilcoxon p = 2 / 2**6 = 0.03125."""
    df = frame(cost_rows("X", [11, 12, 13, 14, 15, 16]) + cost_rows("Y", [10] * 6))  # x - y = 1..6
    out = stats.paired_diff(df, "X", "Y", "0.9", n_boot=100)             # call
    assert out["wilcoxon_p"] == pytest.approx(0.03125)                   # smallest possible p for n = 6


def test_paired_diff_all_zero_differences():                             # ties everywhere; scipy would raise
    """Identical arms: mean 0, interval [0, 0], p = 1 (no evidence of a difference), no exception."""
    df = frame(cost_rows("X", [5, 6, 7]) + cost_rows("Y", [5, 6, 7]))    # identical costs
    out = stats.paired_diff(df, "X", "Y", "0.9", n_boot=100)             # call
    assert out["mean_diff"] == 0.0 and out["lo"] == 0.0 and out["hi"] == 0.0  # nothing differs
    assert out["wilcoxon_p"] == 1.0                                      # pinned convention


def test_paired_diff_single_pair_does_not_raise():                       # n = 1
    """One pair gives mean = that difference and a p-value in (0, 1] or NaN, never an exception."""
    df = frame(cost_rows("X", [9]) + cost_rows("Y", [4]))                # one pair
    out = stats.paired_diff(df, "X", "Y", "0.9", n_boot=100)             # call
    assert out["n_pairs"] == 1 and out["mean_diff"] == pytest.approx(5.0)  # 9 - 4
    assert math.isnan(out["wilcoxon_p"]) or 0.0 < out["wilcoxon_p"] <= 1.0  # defined or NaN


def test_paired_diff_unknown_arm_or_tau_gives_empty_result():            # nothing to pair
    """An absent arm or tau yields n_pairs 0 and NaN statistics rather than a crash."""
    df = frame(cost_rows("X", [1, 2]) + cost_rows("Y", [1, 2]))          # two arms at 0.9
    for out in (stats.paired_diff(df, "X", "Z", "0.9", n_boot=50), stats.paired_diff(df, "X", "Y", "0.5", n_boot=50)):  # unknown arm, unknown tau
        assert out["n_pairs"] == 0                                       # nothing paired
        assert math.isnan(out["mean_diff"]) and math.isnan(out["wilcoxon_p"])  # NaN statistics


def test_paired_diff_other_metric():                                     # metric names a column
    """metric selects the column: here n_tests, differences 3-1 and 2-2."""
    rows = [inc("X", 1, n_tests=3), inc("X", 2, n_tests=2), inc("Y", 1, n_tests=1), inc("Y", 2, n_tests=2)]  # paired
    out = stats.paired_diff(frame(rows), "X", "Y", "0.9", metric="n_tests", n_boot=100)  # on tests
    assert out["mean_diff"] == pytest.approx(1.0)                        # (2 + 0) / 2


def test_paired_diff_deterministic():                                    # same seed twice
    """Same inputs and seed give an identical dict."""
    df = frame(cost_rows("X", list(range(10, 30))) + cost_rows("Y", list(range(5, 45, 2))))  # 20 pairs
    assert stats.paired_diff(df, "X", "Y", "0.9", n_boot=300, seed=5) == stats.paired_diff(df, "X", "Y", "0.9", n_boot=300, seed=5)  # equal


# ---------------------------------------------------------------- holm
def test_holm_hand_values():
    """p = a .01, b .04, c .03 (m = 3). Sorted: a, c, b.
    a: .01 * 3 = .03 ; c: .03 * 2 = .06 ; b: .04 * 1 = .04 -> raised to the running max .06 (monotone)."""
    out = stats.holm({"a": 0.01, "b": 0.04, "c": 0.03})                  # call
    assert out["a"] == pytest.approx(0.03) and out["c"] == pytest.approx(0.06) and out["b"] == pytest.approx(0.06)  # worked above


def test_holm_caps_at_one():
    """p = .6 and .7 (m = 2): .6 * 2 = 1.2 -> 1 ; .7 * 1 = .7 -> raised to 1 by monotonicity."""
    out = stats.holm({"p": 0.6, "q": 0.7})                               # call
    assert out == {"p": pytest.approx(1.0), "q": pytest.approx(1.0)}     # both capped


def test_holm_single_and_empty():                                        # edge sizes
    """One p-value is unchanged; no p-values give an empty dict."""
    assert stats.holm({"only": 0.2}) == {"only": pytest.approx(0.2)}     # m = 1 multiplies by 1
    assert stats.holm({}) == {}                                          # nothing to adjust


def test_holm_ties_and_never_below_raw():                                # equal p-values
    """Equal p-values get equal adjusted values; adjusted >= raw and <= 1 always."""
    raw = {"a": 0.02, "b": 0.02, "c": 0.5, "d": 0.0}                     # a tie and a zero
    out = stats.holm(raw)                                                # call
    assert out["a"] == pytest.approx(out["b"])                           # tie stays tied
    assert out["d"] == pytest.approx(0.0)                                # 0 * 4 = 0
    assert all(raw[k] <= out[k] <= 1.0 for k in raw)                     # bounds


def test_holm_monotone_in_raw_order():                                   # step-down is monotone
    """A smaller raw p never gets a larger adjusted p."""
    raw = {f"h{i}": p for i, p in enumerate([0.001, 0.2, 0.012, 0.04, 0.3])}  # five tests
    out = stats.holm(raw)                                                # call
    order = sorted(raw, key=raw.get)                                     # by raw p
    adj = [out[k] for k in order]                                        # adjusted in that order
    assert adj == sorted(adj)                                            # non-decreasing


def test_holm_nan_is_kept_and_not_counted():                             # pinned: NaN p-values are excluded from m
    """A NaN p-value stays NaN and does not count towards m: {a .01, n NaN} -> a = .01 * 1."""
    out = stats.holm({"a": 0.01, "n": float("nan")})                     # call
    assert out["a"] == pytest.approx(0.01) and math.isnan(out["n"])      # m = 1


# ---------------------------------------------------------------- planned_comparisons
def six_arm_frame(extra=()):                                             # arms A, B, E, Ex0.5, Ex3 (+ extras) over seeds 1..6
    """Each arm costs 100 + offset + seed-dependent noise, with E cheapest."""
    offsets = {"A": 30, "B": 20, "E": 0, "Ex0.5": 10, "Ex3": 5, "C": 15, "D": 7}  # E cheapest, D cheaper than C
    rows = []                                                            # all rows
    for arm in ["A", "B", "E", "Ex0.5", "Ex3", *extra]:                  # each arm
        rows += cost_rows(arm, [100 + offsets[arm] + (s % 3) + 0.5 * s for s in range(1, 7)])  # same noise shape, shifted
    return frame(rows)                                                   # frame


def test_planned_comparisons_list_and_order():                           # DESIGN 9.2
    """Without C and D: E vs A, E vs B, E vs Ex3, E vs Ex0.5 in this order, each with the documented keys."""
    out = stats.planned_comparisons(six_arm_frame(), "0.9", n_boot=100)  # call
    assert [c["name"] for c in out] == ["E vs A", "E vs B", "E vs Ex3", "E vs Ex0.5"]  # order of DESIGN 9.2
    for c in out:                                                        # every entry
        assert set(c) >= {"name", "arm_x", "arm_y", "mean_diff", "lo", "hi", "n_pairs", "n_dropped", "wilcoxon_p", "p_holm"}  # keys
        assert c["arm_x"] == "E" and c["mean_diff"] < 0                  # E minus the other is negative: E cheaper


def test_planned_comparisons_d_vs_c_only_when_both_present():
    """D vs C is appended only if both arms exist at this tau."""
    names = lambda df: [c["name"] for c in stats.planned_comparisons(df, "0.9", n_boot=100)]  # names helper
    assert "D vs C" not in names(six_arm_frame(extra=("C",)))            # C alone: no
    assert "D vs C" not in names(six_arm_frame(extra=("D",)))            # D alone: no
    both = names(six_arm_frame(extra=("C", "D")))                        # both
    assert both[-1] == "D vs C" and len(both) == 5                       # appended last


def test_planned_comparisons_skip_missing_arms():                        # only A and E present
    """Comparisons whose arm is absent are omitted, not reported as NaN."""
    df = frame(cost_rows("A", [10, 20, 30, 40]) + cost_rows("E", [5, 10, 15, 20]))  # two arms
    assert [c["name"] for c in stats.planned_comparisons(df, "0.9", n_boot=100)] == ["E vs A"]  # one comparison


def test_planned_comparisons_holm_matches_holm_function():               # adjustment is over the reported family
    """p_holm equals holm() applied to the raw p-values of the reported comparisons."""
    out = stats.planned_comparisons(six_arm_frame(extra=("C", "D")), "0.9", n_boot=100)  # five comparisons
    expected = stats.holm({c["name"]: c["wilcoxon_p"] for c in out})     # direct call
    for c in out:                                                        # each entry
        assert c["p_holm"] == pytest.approx(expected[c["name"]])         # same number
        assert c["p_holm"] >= c["wilcoxon_p"]                            # never smaller than raw


def test_planned_comparisons_empty_and_unknown_tau():                    # nothing to compare
    """An empty frame, or a tau with no rows, gives an empty list."""
    assert stats.planned_comparisons(six_arm_frame().iloc[0:0], "0.9", n_boot=50) == []  # empty frame
    assert stats.planned_comparisons(six_arm_frame(), "0.5", n_boot=50) == []  # tau absent


# ---------------------------------------------------------------- arm_summary / per_fault_summary
def summary_frame():                                                     # arm A at 0.9 with four hand-built incidents, plus arm B
    """Four incidents of arm A (tau 0.9) with known numbers; see test_arm_summary_hand_values for the arithmetic."""
    rows = [                                                             # four incidents
        inc("A", 1, cost_tests_s=60, cost_repairs_s=30, cost_outage_s=10, n_tests=3, n_repairs=2, n_wrong_repairs=1,  # cost 100; wrong repair
            first_repair_correct=False, first_repair_confidence=0.6, t_restore_s=100, restored=True),
        inc("A", 2, cost_tests_s=100, cost_repairs_s=60, cost_outage_s=40, n_tests=5, n_repairs=1, n_wrong_repairs=0,  # cost 200; right repair
            first_repair_correct=True, first_repair_confidence=0.95, t_restore_s=300, restored=True),
        inc("A", 3, cost_tests_s=200, cost_agent_s=10, cost_escalation_s=90, n_tests=7, n_repairs=0,  # cost 300; escalated, no repair
            escalated=True, restored=False, t_restore_s=500),
        inc("A", 4, cost_tests_s=300, cost_damage_s=40, cost_outage_s=60, n_tests=9, n_repairs=0, t_restore_s=600),  # cost 400; no repair, no escalation
    ]
    rows += cost_rows("B", [1, 2, 3, 4])                                 # a second arm so grouping is visible
    return frame(rows)                                                   # frame


def test_arm_summary_hand_values():
    """Arm A, tau 0.9. Costs 100, 200, 300, 400 -> mean 250. Component means: tests (60+100+200+300)/4 = 165,
    repairs (30+60)/4 = 22.5, damage 10, agent 2.5, escalation 22.5, outage (10+40+60)/4 = 27.5.
    Tests (3+5+7+9)/4 = 6. Repairs 2+1+0+0 = 3 in total, wrong 1 -> 1/3*100 = 33.33 per 100 REPAIRS
    (per incident it would be 25: the two differ on purpose). First-repair-correct rate over incidents that repaired: 1 of 2 = 0.5.
    Escalation 1/4 = .25, restored 3/4 = .75 (incident 3 is not restored), mean time to restore (100+300+500+600)/4 = 375."""
    out = stats.arm_summary(summary_frame(), n_boot=300)                 # call
    a = row_of(out, arm="A", tau="0.9")                                  # the arm A row
    assert a["n"] == 4                                                   # four incidents
    assert a["cost_mean"] == pytest.approx(250.0)                        # mean total
    assert a["cost_lo"] <= 250.0 <= a["cost_hi"] and 100.0 <= a["cost_lo"] and a["cost_hi"] <= 400.0  # interval sane
    for col, want in [("cost_tests_s", 165.0), ("cost_repairs_s", 22.5), ("cost_damage_s", 10.0), ("cost_agent_s", 2.5),  # component means
                      ("cost_escalation_s", 22.5), ("cost_outage_s", 27.5)]:  # rest of them
        assert a[col] == pytest.approx(want), col                        # each mean
    assert a["tests_mean"] == pytest.approx(6.0) and a["repairs_mean"] == pytest.approx(0.75)  # (2+1+0+0)/4
    assert a["wrong_per_100_repairs"] == pytest.approx(100.0 / 3.0)      # 1 wrong of 3 repairs, NOT 25
    assert a["first_repair_correct_rate"] == pytest.approx(0.5)          # one of the two incidents that repaired
    assert a["escalation_rate"] == pytest.approx(0.25) and a["restored_rate"] == pytest.approx(0.75)  # rates
    assert a["t_restore_mean"] == pytest.approx(375.0)                   # mean time to restore


def test_arm_summary_one_row_per_arm_tau_and_tau_as_text():
    """One row per (arm, tau); the tau column of the result holds text such as '0.9'."""
    df = frame(summary_frame().to_dict("records") + cost_rows("A", [10, 20], tau="0.7", first_seed=10))  # A at two taus
    out = stats.arm_summary(df, n_boot=100)                              # call
    assert len(out) == 3                                                 # A@0.9, A@0.7, B@0.9
    assert set(out["tau"].astype(str)) == {"0.9", "0.7"}                 # both taus
    assert row_of(out, arm="A", tau="0.7")["n"] == 2                     # grouped separately


def test_arm_summary_no_repairs_gives_nan_safety():                      # 0 repairs: per-100-repairs is undefined
    """With zero repairs, wrong repairs per 100 repairs and the first-repair rate are NaN, not 0 and not an error."""
    df = frame([inc("E", s, cost_total_s=10.0) for s in (1, 2)])         # nobody repairs
    r = stats.arm_summary(df, n_boot=50).iloc[0]                         # the only row
    assert math.isnan(r["wrong_per_100_repairs"]) and math.isnan(r["first_repair_correct_rate"])  # undefined
    assert r["repairs_mean"] == 0.0                                      # mean repairs is still defined


def test_arm_summary_all_wrong_and_all_correct():                        # extremes of safety
    """All repairs wrong -> 100 per 100; all right -> 0."""
    wrong = frame([inc("A", s, n_repairs=2, n_wrong_repairs=2, first_repair_correct=False) for s in (1, 2)])   # 4 of 4 wrong
    right = frame([inc("A", s, n_repairs=1, n_wrong_repairs=0, first_repair_correct=True) for s in (1, 2)])     # 0 of 2 wrong
    assert stats.arm_summary(wrong, n_boot=50).iloc[0]["wrong_per_100_repairs"] == pytest.approx(100.0)  # all wrong
    assert stats.arm_summary(right, n_boot=50).iloc[0]["wrong_per_100_repairs"] == pytest.approx(0.0)    # none wrong
    assert stats.arm_summary(right, n_boot=50).iloc[0]["first_repair_correct_rate"] == pytest.approx(1.0)  # all first repairs right


def test_arm_summary_one_incident():                                     # n = 1
    """One incident: mean = the value, interval collapses onto it."""
    r = stats.arm_summary(frame([inc("E", 1, cost_total_s=42.0)]), n_boot=50).iloc[0]  # single row
    assert r["n"] == 1 and r["cost_mean"] == 42.0 and r["cost_lo"] == 42.0 and r["cost_hi"] == 42.0  # degenerate


def test_arm_summary_empty_frame():                                      # no incidents
    """An empty frame gives an empty summary with the documented columns, no exception."""
    out = stats.arm_summary(summary_frame().iloc[0:0], n_boot=50)        # empty input
    assert len(out) == 0                                                 # no rows
    assert {"arm", "tau", "n", "cost_mean", "cost_lo", "cost_hi", "wrong_per_100_repairs"} <= set(out.columns)  # columns still there


def test_arm_summary_accepts_csv_style_nulls():                          # CSV round trip gives NaN and string flags
    """NaN in first_repair_confidence / first_repair_correct (empty CSV cells) must not break the summary."""
    df = summary_frame()                                                 # base
    df["first_repair_correct"] = df["first_repair_correct"].astype(object)  # object column with None, as read_csv gives
    df.loc[df["arm"] == "B", "first_repair_confidence"] = float("nan")   # NaN confidence
    out = stats.arm_summary(df, n_boot=50)                               # must not raise
    assert len(out) == 2                                                 # both arms present


def test_arm_summary_deterministic():                                    # same call twice
    """Same input, same seed: identical frames."""
    pd.testing.assert_frame_equal(stats.arm_summary(summary_frame(), n_boot=200, seed=9), stats.arm_summary(summary_frame(), n_boot=200, seed=9))  # equal


def test_per_fault_summary_groups_by_fault():
    """Per (arm, tau, fault_id): costs 10, 20 for fault dns_service_down and 100 for netem_random_loss -> means 15 and 100."""
    rows = cost_rows("A", [10, 20], fault="dns_service_down") + cost_rows("A", [100], fault="netem_random_loss", first_seed=10)  # two faults
    out = stats.per_fault_summary(frame(rows), n_boot=50)                # call
    assert len(out) == 2 and "fault_id" in out.columns                   # one row per fault
    assert row_of(out, arm="A", tau="0.9", fault_id="dns_service_down")["cost_mean"] == pytest.approx(15.0)  # first
    assert row_of(out, arm="A", tau="0.9", fault_id="netem_random_loss")["cost_mean"] == pytest.approx(100.0)  # second
    assert row_of(out, arm="A", tau="0.9", fault_id="netem_random_loss")["n"] == 1  # one incident there


def test_per_fault_summary_has_same_metric_columns_as_arm_summary():     # "the same per (arm, tau, fault_id)"
    """per_fault_summary carries every arm_summary column plus fault_id."""
    arm_cols = set(stats.arm_summary(summary_frame(), n_boot=50).columns)  # arm level
    fault_cols = set(stats.per_fault_summary(summary_frame(), n_boot=50).columns)  # fault level
    assert arm_cols <= fault_cols and "fault_id" in fault_cols           # superset


# ---------------------------------------------------------------- calibration
def belief(**mass):                                                      # belief vector over MUST_FAULTS from {fault: mass}; the rest shares what is left
    """A 9-vector whose named faults get the given mass and whose other entries share the remainder equally."""
    rest = [f for f in MUST_FAULTS if f not in mass]                     # faults without a stated mass
    left = (1.0 - sum(mass.values())) / len(rest)                        # equal share of the remainder
    return tuple(mass.get(f, left) for f in MUST_FAULTS)                 # in MUST_FAULTS order


def step(incident_id, kind, name="", bel=None, step_no=1):               # one StepRecord-shaped dict
    """A StepRecord as a dict (the form read from the .jsonl lines)."""
    return {"incident_id": incident_id, "arm": "E", "step": step_no, "kind": kind, "name": name, "label": "",  # identity
            "belief": list(bel if bel is not None else belief()), "eig_bits": 0.0, "cost_s": 0.0, "runner_up": "",  # payload
            "ratio_best": 0.0, "ratio_runner_up": 0.0, "elapsed_s": 0.0}  # rest


def test_repair_decisions_hand_values():
    """Incident i1 (truth netem_random_loss): repair_netem_random_loss at belief 0.8 on it -> (0.8, correct).
    Incident i2 (truth host_incorrect_dns): repair_dns_service_down with belief 0.6 on dns_service_down -> (0.6, wrong).
    Test steps and tickets are ignored."""
    steps = [step("i1", "ticket", step_no=0), step("i1", "test", "dig_name"),  # not repair decisions
             step("i1", "repair", "repair_netem_random_loss", belief(netem_random_loss=0.8), 2),  # right, 0.8
             step("i2", "repair", "repair_dns_service_down", belief(dns_service_down=0.6), 1)]  # wrong, 0.6
    truth = {"i1": "netem_random_loss", "i2": "host_incorrect_dns"}      # true fault per incident
    conf, correct = stats.repair_decisions(steps, truth)                 # call
    assert list(np.round(conf, 6)) == [0.8, 0.6]                         # confidence = belief in the repaired cause, input order
    assert list(correct) == [True, False]                                # first right, second wrong


def test_repair_decisions_uses_must_faults_order():                      # index of the repaired fault is its position in MUST_FAULTS
    """The last fault of MUST_FAULTS is read from the last belief entry."""
    last = MUST_FAULTS[-1]                                               # incast_traffic_network_limitation
    bel = [0.0] * 9                                                      # all mass on index 8
    bel[8] = 1.0                                                         # position of the last fault
    conf, correct = stats.repair_decisions([step("i", "repair", "repair_" + last, bel)], {"i": last})  # call
    assert list(conf) == [1.0] and list(correct) == [True]               # read from index 8


def test_repair_decisions_several_repairs_in_one_incident():             # a failed repair then a second one
    """Every repair step of an incident is a decision: two repairs in one incident give two pairs."""
    steps = [step("i", "repair", "repair_dns_service_down", belief(dns_service_down=0.5), 1),  # first, wrong
             step("i", "verify", step_no=2), step("i", "rollback", step_no=3),  # not decisions
             step("i", "repair", "repair_host_incorrect_dns", belief(host_incorrect_dns=0.7), 4)]  # second, right
    conf, correct = stats.repair_decisions(steps, {"i": "host_incorrect_dns"})  # call
    assert list(np.round(conf, 6)) == [0.5, 0.7] and list(correct) == [False, True]  # both counted


def test_repair_decisions_empty_and_missing_truth():
    """No steps -> empty arrays; a repair of an incident absent from truth is skipped."""
    conf, correct = stats.repair_decisions([], {})                       # nothing
    assert len(conf) == 0 and len(correct) == 0                          # empty
    conf, correct = stats.repair_decisions([step("ghost", "repair", "repair_netem_random_loss")], {})  # unknown incident
    assert len(conf) == 0 and len(correct) == 0                          # skipped


def test_repair_decisions_unknown_repair_name_raises():                  # a typo must not pass silently
    """A repair name that maps to no fault raises ValueError."""
    with pytest.raises(ValueError):                                      # clear failure
        stats.repair_decisions([step("i", "repair", "repair_not_a_fault")], {"i": "netem_random_loss"})  # bad name


def test_ece_hand_values():
    """conf .95, .95, .55, .55 with correct 1, 1, 1, 0. Bin [.9,1]: n 2, accuracy 1, mean conf .95, gap .05, weight 2/4.
    Bin [.5,.6): n 2, accuracy .5, mean conf .55, gap .05, weight 2/4. ECE = .5 * .05 + .5 * .05 = .05."""
    assert stats.ece([0.95, 0.95, 0.55, 0.55], [1, 1, 1, 0]) == pytest.approx(0.05)  # worked above


def test_ece_extremes():
    """Confidence 1 and always right -> 0 (confidence 1.0 belongs to the last bin). Confidence 1 and always wrong -> 1."""
    assert stats.ece([1.0, 1.0, 1.0], [1, 1, 1]) == pytest.approx(0.0)   # perfect
    assert stats.ece([1.0, 1.0, 1.0], [0, 0, 0]) == pytest.approx(1.0)   # as wrong as possible
    assert stats.ece([0.0, 0.0], [1, 1]) == pytest.approx(1.0)           # confidence 0 always right: gap 1


def test_ece_empty_is_nan_and_single_point():
    """No decisions -> NaN. One decision at .7 and right -> gap .3."""
    assert math.isnan(stats.ece([], []))                                 # undefined
    assert stats.ece([0.7], [1]) == pytest.approx(0.3)                   # |1 - .7|


def test_ece_bins_argument():
    """With 2 bins, conf .2 (wrong) and .4 (right) share the bin [0,.5): accuracy .5, mean conf .3, ECE .2;
    with 10 bins they split: (|0-.2| + |1-.4|) / 2 = .4."""
    assert stats.ece([0.2, 0.4], [0, 1], bins=2) == pytest.approx(0.2)   # one bin: |0.5 - 0.3|
    assert stats.ece([0.2, 0.4], [0, 1], bins=10) == pytest.approx(0.4)  # two bins


def test_ece_accepts_bool_arrays():                                      # correct comes as bool from repair_decisions
    """Boolean and 0/1 inputs agree."""
    assert stats.ece(np.array([0.9, 0.6]), np.array([True, False])) == stats.ece([0.9, 0.6], [1, 0])  # same


def test_brier_hand_values():
    """Beliefs [.5,.5,0] truth 0: (.5-1)^2 + (.5-0)^2 + 0 = .5. Beliefs [1,0,0] truth 1: (1-0)^2 + (0-1)^2 = 2. Mean = 1.25."""
    assert stats.brier_multiclass([[0.5, 0.5, 0.0], [1.0, 0.0, 0.0]], [0, 1]) == pytest.approx(1.25)  # worked above


def test_brier_perfect_uniform_and_empty():
    """One-hot on the truth -> 0. Uniform over 9 classes -> (1-1/9)^2 + 8 * (1/9)^2 = 72/81. Empty -> NaN."""
    assert stats.brier_multiclass([[0, 1, 0]], [1]) == pytest.approx(0.0)  # perfect
    assert stats.brier_multiclass([[1 / 9] * 9], [4]) == pytest.approx(72 / 81)  # uniform
    assert math.isnan(stats.brier_multiclass([], []))                    # nothing to score


def test_reliability_table_hand_values():
    """Same data as test_ece_hand_values. The table has exactly 10 rows; row 5 ([.5,.6)): n 2, mean conf .55, accuracy .5;
    row 9 ([.9,1]): n 2, mean conf .95, accuracy 1; empty bins have n 0 and NaN means."""
    t = stats.reliability_table([0.95, 0.95, 0.55, 0.55], [1, 1, 1, 0])  # call
    assert len(t) == 10 and list(t["n"]) == [0, 0, 0, 0, 0, 2, 0, 0, 0, 2]  # counts per bin
    assert set(t.columns) >= {"bin_lo", "bin_hi", "n", "mean_conf", "accuracy"}  # documented columns
    assert t.loc[5, "mean_conf"] == pytest.approx(0.55) and t.loc[5, "accuracy"] == pytest.approx(0.5)  # bin 5
    assert t.loc[9, "mean_conf"] == pytest.approx(0.95) and t.loc[9, "accuracy"] == pytest.approx(1.0)  # bin 9
    assert math.isnan(t.loc[0, "mean_conf"]) and math.isnan(t.loc[0, "accuracy"])  # empty bin
    assert t.loc[5, "bin_lo"] == pytest.approx(0.5) and t.loc[5, "bin_hi"] == pytest.approx(0.6)  # equal width


def test_reliability_table_consistent_with_ece():                        # ECE is derived from the table
    """sum(n/N * |accuracy - mean_conf|) over the table equals ece()."""
    rng = np.random.default_rng(4)                                       # seeded invented decisions
    conf = rng.random(60)                                                # confidences
    correct = rng.random(60) < conf                                      # roughly calibrated outcomes
    t = stats.reliability_table(conf, correct).dropna()                  # non-empty bins
    from_table = float((t["n"] / t["n"].sum() * (t["accuracy"] - t["mean_conf"]).abs()).sum())  # weighted gaps
    assert from_table == pytest.approx(stats.ece(conf, correct))         # same number


def test_reliability_table_empty_input_still_has_bins():
    """No decisions: ten rows, all n = 0."""
    t = stats.reliability_table([], [])                                  # nothing
    assert len(t) == 10 and int(t["n"].sum()) == 0                       # empty bins


# ---------------------------------------------------------------- replay_vs_live
def rv_frames(live_cost):                                                # replay spread 90..110, one live incident of the given cost
    """Replay: arm E on fault dns_service_down with costs 90..110 (mean 100). Live: one E incident with the given cost."""
    replay = frame(cost_rows("E", [90, 95, 100, 105, 110]))              # mean 100
    live = frame([inc("E", 900, mode="live", cost_total_s=float(live_cost))])  # one live incident
    return replay, live                                                  # both frames


def test_replay_vs_live_inside_and_outside():
    """Live mean 100 sits inside the replay interval (which brackets 100); live 500 is far outside (replay costs never exceed 110)."""
    inside = stats.replay_vs_live(*rv_frames(100.0), n_boot=300)         # call
    outside = stats.replay_vs_live(*rv_frames(500.0), n_boot=300)        # call
    r_in = row_of(inside, arm="E", fault_id="dns_service_down")          # row
    r_out = row_of(outside, arm="E", fault_id="dns_service_down")        # row
    assert r_in["live_mean"] == pytest.approx(100.0) and bool(r_in["inside"]) is True  # inside
    assert r_out["live_mean"] == pytest.approx(500.0) and bool(r_out["inside"]) is False  # outside
    assert r_in["replay_mean"] == pytest.approx(100.0) and r_in["replay_lo"] <= 100.0 <= r_in["replay_hi"]  # replay interval
    assert r_in["n_live"] == 1 and r_in["n_replay"] == 5                 # counts


def test_replay_vs_live_only_pairs_present_in_live():
    """A replay (arm, fault) with no live incident gives no row; a live one with no replay incident is also left out."""
    replay = frame(cost_rows("E", [10, 11, 12]) + cost_rows("A", [10, 11, 12], fault="netem_random_loss"))  # E@dns, A@netem
    live = frame([inc("E", 900, mode="live", cost_total_s=11.0), inc("B", 901, mode="live", cost_total_s=5.0)])  # E@dns, B@dns
    out = stats.replay_vs_live(replay, live, n_boot=100)                 # call
    assert [(r.arm, r.fault_id) for r in out.itertuples()] == [("E", "dns_service_down")]  # only the common pair


def test_replay_vs_live_empty_live():
    """No live incidents -> empty table with the documented columns."""
    replay, live = rv_frames(1.0)                                        # frames
    out = stats.replay_vs_live(replay, live.iloc[0:0], n_boot=50)        # nothing live
    assert len(out) == 0 and {"arm", "fault_id", "live_mean", "inside"} <= set(out.columns)  # empty but typed


def test_replay_vs_live_tau_filter_and_determinism():
    """With tau given, replay rows of other taus are ignored; the call is deterministic."""
    replay, live = rv_frames(100.0)                                      # base
    decoy = frame(cost_rows("E", [1000, 1000, 1000], tau="0.7", first_seed=50))  # a different tau with huge costs
    both = frame(replay.to_dict("records") + decoy.to_dict("records"))   # mixed taus
    a = stats.replay_vs_live(both, live, tau="0.9", n_boot=200)          # filtered
    assert row_of(a, arm="E", fault_id="dns_service_down")["replay_mean"] == pytest.approx(100.0)  # decoy ignored
    pd.testing.assert_frame_equal(a, stats.replay_vs_live(both, live, tau="0.9", n_boot=200))  # deterministic
