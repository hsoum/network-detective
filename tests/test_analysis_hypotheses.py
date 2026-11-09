"""Tests of the hypothesis verdicts in analysis/stats.py (wilson_interval, h0_cost, h1_promise, h2_frontier, h3_gap) and their report outputs (DESIGN 1, 9)."""

from __future__ import annotations                                       # type hints may name classes defined further down
import json                                                              # summary.json and step lines
import math                                                              # isnan
from pathlib import Path                                                 # file-system paths
import numpy as np                                                       # seeded invented data
import pandas as pd                                                      # data frames
import pytest                                                            # test runner
from contracts import MUST_FAULTS                                        # fault order of belief vectors
from analysis import stats                                               # module under test
from analysis.__main__ import main                                       # command-line entry point: main(argv) -> exit code

COMPONENTS = ["cost_tests_s", "cost_repairs_s", "cost_damage_s", "cost_agent_s", "cost_escalation_s", "cost_outage_s"]  # the six cost terms
TAUS4 = ("0.7", "0.8", "0.9", "0.95")                                    # the four thresholds of H1


def inc(arm, seed, tau, cost=0.0, n_repairs=1, n_wrong=0, fault="dns_service_down"):  # one IncidentResult-shaped row
    """One incident row: given total cost and repair counts, everything else neutral."""
    row = {"incident_id": f"replay-{arm}-{tau}-{fault}-{seed}", "arm": arm, "tau": tau, "mode": "replay", "cost_model": "v1.1-R2",  # identity
           "seed": seed, "fault_id": fault, "instance_id": f"{fault}__i0", "ticket_pc": "pc_1_1_1_1"}  # which incident
    row.update({c: 0.0 for c in COMPONENTS})                             # all cost terms zero
    row.update({"tokens_in": 0, "tokens_out": 0, "restored": True, "escalated": False, "n_tests": 1, "n_repairs": n_repairs,  # outcome block
                "n_wrong_repairs": n_wrong, "first_repair_correct": n_wrong == 0, "first_repair_confidence": 0.9,  # safety
                "n_failed_repairs": n_wrong, "new_failures": 0, "t_restore_s": 0.0, "cost_total_s": float(cost)})  # time and total
    return row                                                           # the dict


def point_rows(arm, tau, n, n_wrong, cost, first_seed=1):                # n incidents of one (arm, tau) with n_wrong wrong repairs
    """n incidents, one repair each, the first n_wrong of them wrong; cost = base cost + a per-seed offset shared by all arms."""
    return [inc(arm, first_seed + i, tau, cost + (i % 5), 1, int(i < n_wrong)) for i in range(n)]  # the same offset for every arm keeps pairs aligned


def build(spec, n=100):                                                  # {(arm, tau): (n_wrong, cost)} -> frame
    """Frame with n incidents for every (arm, tau) of the spec."""
    rows = []                                                            # all rows
    for (arm, tau), (n_wrong, cost) in spec.items():                     # each point
        rows += point_rows(arm, tau, n, n_wrong, cost)                   # its incidents
    return pd.DataFrame(rows)                                            # plain frame


def tau_key(value):                                                      # "0.9" or 0.9 -> float
    """Thresholds compared as numbers, so 0.9 and "0.9" agree."""
    return float(value)                                                  # number


def find(rows, arm, tau):                                                # list of row dicts -> the one row of (arm, tau)
    """The single row for the arm and threshold."""
    hit = [r for r in rows if r["arm"] == arm and tau_key(r["tau"]) == tau_key(tau)]  # matching rows
    assert len(hit) == 1, f"expected one row for {(arm, tau)}, found {len(hit)}"  # exactly one
    return hit[0]                                                        # the row


# ---------------------------------------------------------------- wilson_interval
def test_wilson_zero_successes():                                        # 0/10: hi = z^2 / (n + z^2)
    """0 of 10: the lower bound is 0 and the upper bound is 1.96^2 / (10 + 1.96^2) = 0.2775."""
    lo, hi = stats.wilson_interval(0, 10)                                # default level 0.95
    assert lo == pytest.approx(0.0, abs=1e-9)                            # nothing below zero
    assert hi == pytest.approx(3.8416 / 13.8416, abs=2e-3)               # closed form


def test_wilson_all_successes():                                         # 10/10 mirrors 0/10
    """10 of 10: upper bound 1 and lower bound 1 - 0.2775."""
    lo, hi = stats.wilson_interval(10, 10)                               # all in
    assert hi == pytest.approx(1.0, abs=1e-9)                            # nothing above one
    assert lo == pytest.approx(1 - 3.8416 / 13.8416, abs=2e-3)           # mirror of the zero case


def test_wilson_half_is_symmetric_around_half():                         # 5/10
    """5 of 10 gives an interval symmetric around 0.5: about (0.237, 0.763)."""
    lo, hi = stats.wilson_interval(5, 10)                                # even split
    assert lo + hi == pytest.approx(1.0, abs=1e-9)                       # symmetric
    assert lo == pytest.approx(0.2366, abs=2e-3)                         # known value
    assert hi == pytest.approx(0.7634, abs=2e-3)                         # known value


def test_wilson_large_sample_is_close_to_the_rate():                     # 300/1000
    """With 1000 trials the interval is narrow and contains the rate 0.3."""
    lo, hi = stats.wilson_interval(300, 1000)                            # large n
    assert lo < 0.3 < hi and hi - lo < 0.06                              # narrow around 0.3


def test_wilson_higher_level_is_wider():                                 # 99% beats 95%
    """A 99% interval contains the 95% one."""
    lo95, hi95 = stats.wilson_interval(7, 40)                            # default level
    lo99, hi99 = stats.wilson_interval(7, 40, level=0.99)                # stricter level
    assert lo99 < lo95 and hi99 > hi95                                   # wider on both sides


def test_wilson_no_trials_gives_nan():                                   # n == 0
    """No trials: both bounds are NaN, no exception."""
    lo, hi = stats.wilson_interval(0, 0)                                 # nothing observed
    assert math.isnan(lo) and math.isnan(hi)                             # undefined


# ---------------------------------------------------------------- h0_cost
def h0_frame(cost_a, cost_b, cost_e, n=30):                              # three arms at tau 0.9 with given mean costs
    """Arms A, B, E at tau 0.9 (n paired seeds) with the given base costs; at tau 0.7 E is deliberately the opposite, to prove it is ignored."""
    spec = {("A", "0.9"): (0, cost_a), ("B", "0.9"): (0, cost_b), ("E", "0.9"): (0, cost_e)}  # the tau under test
    spec.update({("A", "0.7"): (0, 100), ("B", "0.7"): (0, 100), ("E", "0.7"): (0, 900)})  # the other tau must not matter
    return build(spec, n)                                                # frame


def test_h0_supported_when_e_is_cheaper_than_both():                     # E 100, A 200, B 180
    """E - A and E - B both lie clearly below 0: overall and per-comparison verdict is 'supported'."""
    res = stats.h0_cost(h0_frame(200, 180, 100), n_boot=300)             # small bootstrap
    assert res["verdict"] == "supported"                                 # overall
    names = [c["name"] for c in res["comparisons"]]                      # which comparisons
    assert names == ["E vs A", "E vs B"]                                 # in this order
    for c in res["comparisons"]:                                         # each comparison
        assert c["verdict"] == "supported" and c["hi"] < 0               # interval below zero
        assert c["lo"] <= c["mean_diff"] <= c["hi"]                      # the point estimate lies inside its interval
    assert res["comparisons"][0]["mean_diff"] == pytest.approx(-100.0)   # 100 - 200 at every seed (offsets cancel)
    assert res["comparisons"][1]["mean_diff"] == pytest.approx(-80.0)    # 100 - 180


def test_h0_refuted_when_e_is_dearer_than_both():                        # E 300 against 200 and 180
    """Both intervals above 0: refuted."""
    res = stats.h0_cost(h0_frame(200, 180, 300), n_boot=300)             # E dearer
    assert res["verdict"] == "refuted"                                   # overall
    assert [c["verdict"] for c in res["comparisons"]] == ["refuted", "refuted"]  # each


def test_h0_one_refuted_comparison_refutes_overall():                    # cheaper than A, dearer than B
    """E beats A but loses to B: per-comparison verdicts differ and the overall verdict is 'refuted' (any refuted -> refuted)."""
    res = stats.h0_cost(h0_frame(200, 80, 100), n_boot=300)              # E 100: below A 200, above B 80
    assert [c["verdict"] for c in res["comparisons"]] == ["supported", "refuted"]  # one each
    assert res["verdict"] == "refuted"                                   # any refuted -> refuted


def test_h0_inconclusive_when_one_interval_straddles_zero():              # E equals B up to noise
    """E beats A clearly but ties B with noise: that comparison is inconclusive, so the overall verdict is too."""
    rows = point_rows("A", "0.9", 30, 0, 200) + point_rows("E", "0.9", 30, 0, 100)  # E clearly cheaper than A
    rng = np.random.default_rng(3)                                       # seeded noise
    noise = rng.normal(0, 20, 30)                                        # symmetric noise around zero, per seed
    noise -= noise.mean()                                                # exactly zero mean difference
    for i in range(30):                                                  # B = E plus noise
        rows.append(inc("B", 1 + i, "0.9", 100 + (i % 5) + float(noise[i])))  # same offset, extra noise
    res = stats.h0_cost(pd.DataFrame(rows), n_boot=400)                  # small bootstrap
    assert res["comparisons"][0]["verdict"] == "supported"               # E vs A
    assert res["comparisons"][1]["verdict"] == "inconclusive"            # E vs B straddles zero
    assert res["verdict"] == "inconclusive"                              # supported + inconclusive -> inconclusive


def test_h0_is_deterministic_for_a_fixed_seed():                         # same input, same seed
    """Two calls with the same seed return identical results."""
    df = h0_frame(200, 180, 100)                                         # frame
    assert stats.h0_cost(df, n_boot=200, seed=5) == stats.h0_cost(df, n_boot=200, seed=5)  # identical


def test_h0_matches_paired_diff_on_the_requested_tau():                  # the helper reuse
    """Each comparison reports the paired_diff of cost_total_s at the chosen tau."""
    df = h0_frame(200, 180, 100)                                         # frame
    res = stats.h0_cost(df, tau="0.9", n_boot=200, seed=5)               # explicit tau
    want = stats.paired_diff(df, "E", "A", "0.9", n_boot=200, seed=5)    # the building block
    got = res["comparisons"][0]                                          # E vs A
    assert (got["mean_diff"], got["lo"], got["hi"]) == pytest.approx((want["mean_diff"], want["lo"], want["hi"]))  # same numbers


# ---------------------------------------------------------------- h1_promise
def h1_frame(wrong_e, wrong_x, n=100, taus=TAUS4):                       # E and Ex3 with wrong repairs out of n at every tau
    """wrong_e / wrong_x map tau -> number of wrong repairs out of n (one repair per incident)."""
    spec = {}                                                            # points
    for tau in taus:                                                     # each threshold
        spec[("E", tau)] = (wrong_e[tau], 100)                           # calibrated arm
        spec[("Ex3", tau)] = (wrong_x[tau], 100)                         # overconfident arm
    return build(spec, n)                                                # frame


GOOD_E = {"0.7": 20, "0.8": 12, "0.9": 5, "0.95": 2}                     # all at or below the promise 30 / 20 / 10 / 5 per 100
BAD_X = {"0.7": 30, "0.8": 30, "0.9": 30, "0.95": 30}                    # 30 per 100: Wilson lower bound ~0.22 > 0.1 and > 0.05


def test_h1_rows_one_per_arm_and_tau_with_fields():                      # shape
    """One row per (arm, tau) with counts, rate, Wilson interval, promise and status."""
    res = stats.h1_promise(h1_frame(GOOD_E, BAD_X))                      # default taus and arms
    assert set(res) >= {"verdict", "rows"}                               # top-level keys
    assert len(res["rows"]) == 8                                         # 2 arms x 4 taus
    r = find(res["rows"], "E", "0.9")                                    # E at 0.9
    assert {"arm", "tau", "n_repairs", "n_wrong", "rate", "lo", "hi", "promise", "status"} <= set(r)  # fields
    assert (r["n_repairs"], r["n_wrong"]) == (100, 5)                    # counts are sums over incidents
    assert r["rate"] == pytest.approx(0.05)                              # 5 / 100
    assert r["promise"] == pytest.approx(0.1)                            # 1 - 0.9
    assert r["lo"] == pytest.approx(stats.wilson_interval(5, 100)[0]) and r["hi"] == pytest.approx(stats.wilson_interval(5, 100)[1])  # Wilson


def test_h1_statuses_keeps_breaks_unclear():                             # the three statuses
    """5/100 at promise 0.1 keeps; 30/100 at 0.1 breaks; 15/100 at 0.1 is unclear (above the promise but Wilson lower bound 0.093 is not)."""
    wrong_e = {"0.7": 20, "0.8": 12, "0.9": 15, "0.95": 2}               # E at 0.9: 15 per 100 -> unclear
    res = stats.h1_promise(h1_frame(wrong_e, BAD_X))                     # frame
    assert find(res["rows"], "E", "0.95")["status"] == "keeps"           # 2/100 <= 0.05
    assert find(res["rows"], "E", "0.9")["status"] == "unclear"          # 0.15 > 0.1 but lo < 0.1
    assert find(res["rows"], "Ex3", "0.9")["status"] == "breaks"         # lo ~ 0.22 > 0.1


@pytest.mark.parametrize("tau,n_wrong", [("0.7", 30), ("0.8", 20), ("0.9", 10), ("0.95", 5)])
def test_h1_rate_equal_to_the_promise_keeps_it(tau, n_wrong):            # <= is inclusive, despite 1 - 0.9 != 0.1 in floating point
    """A rate exactly equal to 1 - tau keeps the promise at every tau (the implementation must not trip over 1 - 0.9 = 0.0999...)."""
    df = build({("E", tau): (n_wrong, 100)}, 100)                        # n_wrong of 100 at the tau
    res = stats.h1_promise(df, taus=(tau,))                              # one threshold
    assert find(res["rows"], "E", tau)["status"] == "keeps"              # equality keeps


def test_h1_supported_when_calibrated_keeps_and_overconfident_breaks():  # the pre-registered pattern
    """E keeps at all four taus, Ex3 breaks at 0.9 and 0.95: supported."""
    assert stats.h1_promise(h1_frame(GOOD_E, BAD_X))["verdict"] == "supported"  # verdict


def test_h1_supported_even_if_overconfident_arm_keeps_at_low_tau():      # only tau >= 0.9 is required
    """Ex3 within the promise at 0.7 and 0.8 does not matter."""
    wrong_x = {"0.7": 10, "0.8": 10, "0.9": 30, "0.95": 30}              # breaks only at 0.9 and 0.95
    assert stats.h1_promise(h1_frame(GOOD_E, wrong_x))["verdict"] == "supported"  # still supported


def test_h1_not_supported_when_calibrated_arm_breaks_once():             # one bad tau for E
    """E breaks the promise at 0.9: not supported."""
    wrong_e = {"0.7": 20, "0.8": 12, "0.9": 30, "0.95": 2}               # 30/100 at promise 0.1
    assert stats.h1_promise(h1_frame(wrong_e, BAD_X))["verdict"] == "not supported"  # verdict


def test_h1_not_supported_when_calibrated_arm_is_merely_unclear():       # must KEEP at all four, not just not-break
    """E 'unclear' at one tau is not 'keeps': not supported."""
    wrong_e = {"0.7": 20, "0.8": 12, "0.9": 15, "0.95": 2}               # unclear at 0.9
    assert stats.h1_promise(h1_frame(wrong_e, BAD_X))["verdict"] == "not supported"  # verdict


def test_h1_not_supported_when_overconfident_arm_breaks_only_at_one_high_tau():  # needs both 0.9 and 0.95
    """Ex3 breaks at 0.9 but keeps at 0.95: not supported."""
    wrong_x = {"0.7": 30, "0.8": 30, "0.9": 30, "0.95": 3}               # 3/100 <= 0.05 keeps
    assert stats.h1_promise(h1_frame(GOOD_E, wrong_x))["verdict"] == "not supported"  # verdict


def test_h1_arm_without_repairs_at_a_tau_has_no_repairs_status():        # nothing repaired
    """Zero repairs: rate NaN, status 'no repairs'; a missing threshold in the data behaves the same."""
    df = h1_frame(GOOD_E, BAD_X, taus=("0.7", "0.8", "0.9"))             # no rows at 0.95 at all
    res = stats.h1_promise(df)                                           # default taus include 0.95
    r = find(res["rows"], "Ex3", "0.95")                                 # absent threshold
    assert r["status"] == "no repairs" and math.isnan(r["rate"]) and r["n_repairs"] == 0  # reported, not dropped
    assert res["verdict"] == "not supported"                             # cannot keep or break what was never run
    zero = build({("E", "0.9"): (0, 100)}, 10)                           # E repaired nothing
    zero["n_repairs"] = 0                                                # no repairs at all
    r0 = find(stats.h1_promise(zero, taus=("0.9",))["rows"], "E", "0.9")  # row
    assert r0["status"] == "no repairs" and math.isnan(r0["rate"])       # also when rows exist


def test_h1_missing_overconfident_arm_is_not_supported():                # arm absent from the data
    """Without Ex3 the second half of H1 cannot hold."""
    df = h1_frame(GOOD_E, BAD_X)                                         # frame
    res = stats.h1_promise(df[df["arm"] == "E"])                         # E only
    assert res["verdict"] == "not supported"                             # verdict
    assert all(r["arm"] == "E" for r in res["rows"])                     # only arms present get rows


def test_h1_arm_names_are_parameters():                                  # calibrated= / overconfident=
    """The two roles can be given other arm names."""
    df = h1_frame(GOOD_E, BAD_X)                                         # frame
    df["arm"] = df["arm"].map({"E": "Good", "Ex3": "Bad"})               # rename
    assert stats.h1_promise(df, calibrated="Good", overconfident="Bad")["verdict"] == "supported"  # same verdict


# ---------------------------------------------------------------- h2_frontier
def frontier(points):                                                    # {arm: [(n_wrong of 100, cost) per tau 0.7..0.95]} -> frame
    """Four points per arm, one per tau in order 0.7, 0.8, 0.9, 0.95."""
    spec = {}                                                            # points
    for arm, pts in points.items():                                      # each arm
        for tau, (n_wrong, cost) in zip(TAUS4, pts):                     # each threshold
            spec[(arm, tau)] = (n_wrong, cost)                           # one point
    return build(spec, 100)                                              # frame


EX3_PTS = [(40, 100), (30, 120), (20, 140), (10, 160)]                   # rate 0.4 .. 0.1, cost falls as the rate rises
EX2_PTS = [(36, 105), (28, 125), (18, 145), (8, 165)]                    # a similar second overconfident arm


def arm_result(res, arm):                                                # h2 result -> the entry of one arm
    """The per-arm entry of an h2_frontier result."""
    hit = [a for a in res["arms"] if a["arm"] == arm]                    # matching entries
    assert len(hit) == 1                                                 # exactly one
    return hit[0]                                                        # the entry


def test_h2_shape_and_supported_when_e_is_cheaper_at_equal_rate():       # E below the interpolated frontier
    """E's points lie inside Ex3's rate range and 50 s below the Ex3 line: negative difference, 'supported'."""
    e_pts = [(35, 90), (27, 110), (22, 120), (15, 140)]                  # rates 0.35, 0.27, 0.22, 0.15 inside [0.1, 0.4]
    res = stats.h2_frontier(frontier({"E": e_pts, "Ex3": EX3_PTS}), others=("Ex3",), n_boot=200)  # one other arm
    assert set(res) >= {"verdict", "arms"}                               # top-level keys
    a = arm_result(res, "Ex3")                                           # its entry
    assert {"arm", "verdict", "mean_diff", "lo", "hi", "n_points"} <= set(a)  # fields
    assert a["n_points"] == 4                                            # all four calibrated points are comparable
    assert a["verdict"] == "supported" and a["hi"] < 0                   # interval below zero
    assert a["lo"] <= a["mean_diff"] <= a["hi"] + 1e-9                   # estimate inside its interval (up to bootstrap bias)
    assert res["verdict"] == "supported"                                 # overall


def test_h2_not_supported_when_e_is_dearer_at_equal_rate():              # E far above the frontier
    """E costs 200 s more than Ex3 at the same rates: interval above 0, 'not supported'."""
    e_pts = [(35, 300), (27, 320), (22, 330), (15, 350)]                 # same rates, far dearer
    res = stats.h2_frontier(frontier({"E": e_pts, "Ex3": EX3_PTS}), others=("Ex3",), n_boot=200)  # one other arm
    a = arm_result(res, "Ex3")                                           # its entry
    assert a["verdict"] == "not supported" and a["lo"] > 0               # interval above zero
    assert res["verdict"] == "not supported"                             # overall


def test_h2_not_comparable_when_rates_do_not_overlap():                  # E is far safer than the other arm ever gets
    """E's wrong-repair rates (0.01 - 0.04) lie below Ex3's range (0.1 - 0.4): no comparable point."""
    e_pts = [(4, 90), (3, 110), (2, 120), (1, 140)]                      # tiny rates
    res = stats.h2_frontier(frontier({"E": e_pts, "Ex3": EX3_PTS}), others=("Ex3",), n_boot=200)  # one other arm
    assert arm_result(res, "Ex3")["verdict"] == "not comparable"         # per arm
    assert arm_result(res, "Ex3")["n_points"] == 0                       # nothing inside the range
    assert res["verdict"] == "not comparable"                            # overall


def test_h2_overall_combines_arms():                                     # any not supported -> not supported; one comparable is enough
    """Ex2 supported + Ex3 not supported -> not supported; Ex2 not comparable + Ex3 supported -> supported."""
    e_pts = [(35, 90), (27, 110), (22, 120), (15, 140)]                  # inside the range, cheap
    far_pts = [(80, 100), (70, 120), (60, 140), (50, 160)]               # an arm whose rates (0.5 - 0.8) E never reaches
    cheap = stats.h2_frontier(frontier({"E": e_pts, "Ex2": EX2_PTS, "Ex3": EX3_PTS}), n_boot=200)  # both comparable and E cheaper
    assert cheap["verdict"] == "supported"                               # default others are Ex2 and Ex3
    dear_pts = [(36, 400), (28, 420), (18, 440), (8, 460)]               # Ex2 far dearer than E
    mixed = stats.h2_frontier(frontier({"E": e_pts, "Ex2": dear_pts, "Ex3": EX3_PTS}), n_boot=200)  # E beats Ex3, E is below Ex2 too
    assert mixed["verdict"] == "supported"                               # E cheaper than both (Ex2 is dearer): nobody 'not supported'
    cheap_ex2 = [(36, 40), (28, 50), (18, 60), (8, 70)]                  # Ex2 far cheaper than E at equal rate
    bad = stats.h2_frontier(frontier({"E": e_pts, "Ex2": cheap_ex2, "Ex3": EX3_PTS}), n_boot=200)  # one arm beats E
    assert arm_result(bad, "Ex2")["verdict"] == "not supported" and arm_result(bad, "Ex3")["verdict"] == "supported"  # per arm
    assert bad["verdict"] == "not supported"                             # any not supported -> not supported
    part = stats.h2_frontier(frontier({"E": e_pts, "Ex2": far_pts, "Ex3": EX3_PTS}), n_boot=200)  # Ex2 not comparable
    assert arm_result(part, "Ex2")["verdict"] == "not comparable" and part["verdict"] == "supported"  # one comparable is enough


def test_h2_is_deterministic_for_a_fixed_seed():                         # same input, same seed
    """Two calls with the same seed return identical results (no exact numbers are pinned)."""
    df = frontier({"E": [(35, 90), (27, 110), (22, 120), (15, 140)], "Ex3": EX3_PTS})  # frame
    assert stats.h2_frontier(df, others=("Ex3",), n_boot=150, seed=11) == stats.h2_frontier(df, others=("Ex3",), n_boot=150, seed=11)  # identical


# ---------------------------------------------------------------- h3_gap
def h3_inputs(ece_order):                                                # list of (arm, tau) in increasing-ECE order -> (frame, ece dict)
    """Points whose ECE grows by 0.01 per step and whose gap (realised - promised) grows by 0.02 per step, so Spearman rho is exactly 1."""
    spec, ece_map = {}, {}                                               # frame spec and ECE values
    for k, (arm, tau) in enumerate(ece_order):                           # k-th smallest ECE
        n_wrong = round((0.02 * k + 1 - float(tau)) * 100)               # realised rate = promise + 0.02 k, out of 100 repairs
        spec[(arm, tau)] = (n_wrong, 100)                                # frame point
        ece_map[(arm, tau)] = 0.01 * (k + 1)                             # its ECE
    return build(spec, 100), ece_map                                     # both


POINTS8 = [(a, t) for a in ("E", "Ex3") for t in TAUS4]                  # two belief arms x four thresholds


def test_h3_supported_for_perfectly_increasing_gap():                    # rho = 1
    """ECE and the gap rise together over 8 points: rho = 1, interval excludes 0, supported."""
    df, ece_map = h3_inputs(POINTS8)                                     # inputs
    res = stats.h3_gap(df, ece_map, n_boot=300)                          # small bootstrap
    assert res["rho"] == pytest.approx(1.0) and res["n_points"] == 8     # exact rank correlation
    assert res["lo"] > 0 and res["lo"] <= res["hi"]                      # interval excludes zero
    assert res["verdict"] == "supported"                                 # verdict
    assert len(res["points"]) == 8                                       # one entry per point


def test_h3_points_carry_arm_tau_ece_and_gap():                          # the point list
    """Each point lists arm, tau, ece and gap = realised wrong rate - (1 - tau)."""
    df, ece_map = h3_inputs(POINTS8)                                     # inputs
    p = find(stats.h3_gap(df, ece_map, n_boot=100)["points"], "E", "0.7")  # first point
    assert {"arm", "tau", "ece", "gap"} <= set(p)                        # fields
    assert p["ece"] == pytest.approx(0.01)                               # as given
    assert p["gap"] == pytest.approx(0.0, abs=1e-9)                      # k = 0: realised rate equals the promise 0.3


def test_h3_not_supported_for_decreasing_gap():                          # rho = -1
    """Larger ECE with a smaller gap: rho < 0, not supported."""
    df, ece_map = h3_inputs(POINTS8)                                     # inputs
    flipped = {k: 0.09 - v for k, v in ece_map.items()}                  # reverse the ECE order
    res = stats.h3_gap(df, flipped, n_boot=300)                          # small bootstrap
    assert res["rho"] == pytest.approx(-1.0) and res["verdict"] == "not supported"  # negative correlation


def test_h3_fewer_than_three_points_is_not_enough():                     # need 3
    """Two points: verdict 'not enough points', rho NaN, n_points 2."""
    df, ece_map = h3_inputs(POINTS8[:2])                                 # two points
    res = stats.h3_gap(df, ece_map, n_boot=100)                          # call
    assert res["verdict"] == "not enough points" and math.isnan(res["rho"]) and res["n_points"] == 2  # as specified


def test_h3_point_with_nan_ece_is_left_out():                            # arm that never repaired has no ECE
    """A NaN ECE cannot be correlated: that point is dropped and the count reflects it."""
    df, ece_map = h3_inputs(POINTS8)                                     # inputs
    ece_map[("Ex3", "0.95")] = float("nan")                              # one undefined ECE
    assert stats.h3_gap(df, ece_map, n_boot=100)["n_points"] == 7        # seven usable points


def test_h3_is_deterministic_for_a_fixed_seed():                         # same input, same seed
    """Two calls with the same seed give identical dicts."""
    df, ece_map = h3_inputs(POINTS8)                                     # inputs
    assert stats.h3_gap(df, ece_map, n_boot=150, seed=2) == stats.h3_gap(df, ece_map, n_boot=150, seed=2)  # identical


# ---------------------------------------------------------------- report: tables and summary.json
ARMS = ["A", "B", "E", "Ex3"]                                            # arms of the synthetic results folder
FAULTS = ["dns_service_down", "netem_random_loss", "ospf_neighbor_missing"]  # three of the nine


def write_results(root, with_steps):                                     # results folder under root
    """incidents_replay.csv for ARMS at tau 0.9 and 0.7 (6 incidents per fault), plus one repair step per incident when with_steps."""
    root.mkdir(parents=True, exist_ok=True)                              # folder
    rows, steps = [], {a: [] for a in ARMS}                              # incident rows and step lines
    for tau in ("0.9", "0.7"):                                           # thresholds
        for arm in ARMS:                                                 # arms
            for fi, fault in enumerate(FAULTS):                          # faults
                for rep in range(6):                                     # repetitions
                    seed = 1000 * fi + rep                               # shared pairing key
                    wrong = int(arm == "Ex3" and rep % 2 == 0)           # Ex3 errs on half
                    row = inc(arm, seed, tau, 100 + 10 * fi + 5 * ARMS.index(arm) + rep, 1, wrong, fault)  # the incident
                    rows.append(row)                                     # keep
                    true_i = MUST_FAULTS.index(fault)                    # true cause index
                    name_i = (true_i + 1) % 9 if wrong else true_i       # repaired cause
                    bel = [0.1 / 8] * 9                                  # remainder shared
                    bel[name_i] = 0.9                                    # belief in the repaired cause
                    steps[arm].append({"incident_id": row["incident_id"], "arm": arm, "step": 1, "kind": "repair", "name": "repair_" + MUST_FAULTS[name_i],  # step line
                                       "label": "", "belief": bel, "eig_bits": 0.0, "cost_s": 5.0, "runner_up": "", "ratio_best": 0.0, "ratio_runner_up": 0.0, "elapsed_s": 50.0})  # payload
    pd.DataFrame(rows).to_csv(root / "incidents_replay.csv", index=False)  # the table
    if with_steps:                                                       # raw/steps/replay/<arm>.jsonl
        d = root / "raw" / "steps" / "replay"                            # folder
        d.mkdir(parents=True)                                            # create
        for arm, lines in steps.items():                                 # one file per arm
            (d / f"{arm}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")  # JSON lines
    return root                                                          # the folder


def run(results, out):                                                   # run the command with a small bootstrap
    """main() with n-boot 100; returns the exit code."""
    return main(["--results", str(results), "--out", str(out), "--n-boot", "100"])  # exit code


def strict_json(path):                                                   # JSON that rejects NaN / Infinity tokens
    """Load a JSON file, failing on the non-standard NaN tokens."""
    def bad(token):                                                      # called for NaN, Infinity
        raise ValueError(f"non-standard JSON constant {token}")          # reject
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=bad)  # parsed document


def test_report_writes_hypothesis_tables_and_summary_block(tmp_path):    # full run with step logs
    """hypotheses.csv/.tex (H0..H4) and h1_promise.csv/.tex are written; summary.json has a strict-JSON 'hypotheses' block with H3 carrying verdict, rho and n_points."""
    res, out = write_results(tmp_path / "r", True), tmp_path / "o"       # input and output
    assert run(res, out) == 0                                            # success
    tables = out / "tables"                                              # where tables go
    for name in ("hypotheses", "h1_promise"):                            # both tables
        assert (tables / f"{name}.csv").is_file() and (tables / f"{name}.tex").is_file()  # csv and tex
    hyp = pd.read_csv(tables / "hypotheses.csv")                         # the verdict table
    assert list(hyp["hypothesis"]) == ["H0", "H1", "H2", "H3", "H4"]     # one row per hypothesis, in order
    assert {"hypothesis", "verdict"} <= set(hyp.columns)                 # columns
    assert str(hyp.set_index("hypothesis").loc["H4", "verdict"]).startswith("not run")  # H4 never runs yet
    h1 = pd.read_csv(tables / "h1_promise.csv")                          # per-arm, per-tau rows
    assert {"arm", "tau", "n_repairs", "rate", "promise", "status"} <= set(h1.columns)  # columns
    assert set(ARMS) <= set(h1["arm"])                                   # every arm present
    summary = strict_json(out / "summary.json")                          # strict JSON
    block = summary["hypotheses"]                                        # the block
    assert {"H0", "H1", "H2", "H3", "H4"} <= set(block)                  # one entry per hypothesis
    assert {"verdict", "rho", "n_points"} <= set(block["H3"])            # H3 keys
    assert block["H3"]["n_points"] >= 3 and block["H3"]["verdict"] in ("supported", "not supported")  # computed from step logs
    assert block["H4"]["verdict"].startswith("not run")                  # H4


def test_report_h3_has_not_enough_points_without_step_logs(tmp_path):    # no raw/steps
    """Without step logs ECE cannot be computed: H3 says 'not enough points' and the rest is still written."""
    res, out = write_results(tmp_path / "r", False), tmp_path / "o"      # input and output
    assert run(res, out) == 0                                            # success
    block = strict_json(out / "summary.json")["hypotheses"]              # the block
    assert block["H3"]["verdict"] == "not enough points" and block["H3"]["rho"] is None  # NaN becomes null
    assert block["H3"]["n_points"] < 3                                   # nothing usable
    hyp = pd.read_csv(out / "tables" / "hypotheses.csv")                 # table
    assert len(hyp) == 5 and (out / "tables" / "h1_promise.csv").is_file()  # still complete


def test_report_hypotheses_tex_is_a_tabular(tmp_path):                   # LaTeX fragment
    """The .tex files are booktabs tabulars like the other tables."""
    res, out = write_results(tmp_path / "r", True), tmp_path / "o"       # input and output
    assert run(res, out) == 0                                            # success
    for name in ("hypotheses", "h1_promise"):                            # both fragments
        text = (out / "tables" / f"{name}.tex").read_text(encoding="utf-8")  # content
        assert text.startswith("\\begin{tabular}") and "\\bottomrule" in text and text.rstrip().endswith("\\end{tabular}")  # shape
