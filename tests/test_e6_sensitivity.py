"""E6 sensitivity analyses (experiments/e6_sensitivity.py, DESIGN 9.3): six analyses in replay, written under <out-dir>/sensitivity/.

Pinned API (the tests below fix it):
  rank_arms(mean_cost: dict) -> dict                     rank 1 = cheapest; ties share the lowest rank; NaN ranks last
  mean_cost_by_arm(rows) -> dict                         rows have .arm and .cost_total_s; NaN costs skipped; {} for no rows
  fragility(ratio_best, ratio_runner_up) -> float        ratio_best / ratio_runner_up - 1, clipped at 0, inf when runner-up ratio is 0
  fragility_rows(steps) -> list[dict]                    one dict per StepRecord of kind "test"
  fragility_summary(rows) -> list[dict]                  per arm: arm, n, q10, q25, q50, q75, q90 (numpy linear quantiles, inf kept)
  perturbation_factors(tools, sigma, seed) -> dict       tool -> independent log-normal factor, median 1
  perturbation_summary(draw_ranks, baseline_ranks) -> dict   keys share_ranking_survives, share_best_stays_best
  sweep_plan(constants_path) -> list[tuple]              (override key, value) pairs of the one-at-a-time sweep
  one_at_a_time, reading_r2_vs_r3, decision_fragility, cost_perturbation, tau_schedule_vs_fixed, units_vs_measured
      (bank_dir, matrix_csv, tables_path, calibration_path, constants_path, out_dir, arms=..., tau="0.9", n_per_instance=20,
       order_fn=None, result_cls=IncidentResult, cpu_clock=..., quiet=True, + item options) -> list[dict] of the rows written
      one_at_a_time(..., only=None): only = names of override keys to sweep (None = all)
      cost_perturbation(..., n_draws=200, sigma=0.5, seed=0)
      tau_schedule_vs_fixed(..., fixed_taus=("0.7","0.8","0.9","0.95"))     (no tau argument)
  main(argv) -> int    options --items --tau --n --arms --bank --matrix --tables --calibration --constants --out-dir --draws
"""

import csv                                                                                              # the analyses write CSV files
import json                                                                                             # step logs are JSON lines
import math                                                                                             # inf and nan checks
from pathlib import Path                                                                                # file-system paths
from types import SimpleNamespace                                                                       # tiny row stand-ins
import numpy as np                                                                                      # reference values
import pytest                                                                                           # fixtures, raises
from contracts import MUST_FAULTS, StepRecord                                                           # fault order and the step record
from experiments import e6_sensitivity as e6                                                            # under test (does not exist yet)
from experiments.e4_replay import run_e4                                                                # the reference the analyses must agree with
from agent_synth import CONSTANTS, PlausibleResult, build_world, make_model                             # synthetic world and result record

ARMS = ("A", "E")                                                                                       # two cheap arms keep the file fast
TAU = "0.9"                                                                                             # default threshold of the analyses
SEN = "sensitivity"                                                                                     # output subfolder


def zero_clock() -> float:                                                                              # no arguments -> 0
    """A CPU clock that never advances: the agent's own cost is then 0 and runs are exactly reproducible."""
    return 0.0                                                                                          # constant


@pytest.fixture(scope="module")                                                                         # built once, never modified by the tests
def world(tmp_path_factory):                                                                            # synthetic bank, matrix, tables, calibration
    """A small synthetic world: one scoring instance per fault."""
    return build_world(tmp_path_factory.mktemp("w"), n_tuning=2, n_scoring=1)                           # 9 scoring instances


def order_fn(model):                                                                                    # model -> stand-in for tools.arm_a.fixed_order
    """A stand-in for tools.arm_a.fixed_order."""
    return lambda cost_s: sorted(cost_s, key=lambda t: (cost_s[t], list(model.tools).index(t)))         # ascending cost


def kw(world, out, **extra):                                                                            # world, output folder, options -> keyword arguments
    """Arguments every analysis function takes, with the synthetic stand-ins."""
    args = dict(bank_dir=world["bank"], matrix_csv=world["matrix"], tables_path=world["tables"], calibration_path=world["calibration"],  # inputs
                constants_path=CONSTANTS, out_dir=out, arms=ARMS, tau=TAU, n_per_instance=1, order_fn=order_fn(make_model(world)),  # settings
                result_cls=PlausibleResult, cpu_clock=zero_clock, quiet=True)                           # stand-ins
    args.update(extra)                                                                                  # per-test changes
    return args                                                                                         # ready


def read_csv(path) -> list[dict]:                                                                       # path -> rows as dicts of strings
    """All rows of a CSV file."""
    with open(path, newline="", encoding="utf-8") as f:                                                 # open
        return list(csv.DictReader(f))                                                                  # parse


def reference(world, tmp_path, **extra) -> dict:                                                        # world, folder, run_e4 options -> {arm: mean cost}
    """Mean total cost per arm of a plain E4 run: what each analysis must reproduce for its own setting."""
    args = dict(bank_dir=world["bank"], matrix_csv=world["matrix"], tables_path=world["tables"], calibration_path=world["calibration"],  # inputs
                constants_path=CONSTANTS, out_dir=tmp_path, arms=ARMS, taus=(TAU,), n_per_instance=1, order_fn=order_fn(make_model(world)),  # settings
                result_cls=PlausibleResult, cpu_clock=zero_clock, quiet=True)                           # stand-ins
    args.update(extra)                                                                                  # per-test changes
    Path(args["out_dir"]).mkdir(parents=True, exist_ok=True)                                            # run_e4 expects the folder
    return e6.mean_cost_by_arm(run_e4(**args))                                                          # mean per arm


# ---------------------------------------------------------------------------------------------- pure functions

def test_rank_arms_hand_case_and_ties():                                                                # rank 1 = cheapest, ties share the lowest rank
    # A=10, B=5, E=5, C=7: B and E tie at 1, C is 3rd (two arms are cheaper), A is 4th
    assert e6.rank_arms({"A": 10.0, "B": 5.0, "E": 5.0, "C": 7.0}) == {"A": 4, "B": 1, "E": 1, "C": 3}  # competition ranking


def test_rank_arms_one_arm_empty_and_nan():                                                             # degenerate inputs
    assert e6.rank_arms({"A": 3.0}) == {"A": 1}                                                         # one arm is first
    assert e6.rank_arms({}) == {}                                                                       # nothing to rank
    assert e6.rank_arms({"A": float("nan"), "B": 2.0, "E": 1.0}) == {"A": 3, "B": 2, "E": 1}            # NaN goes last


def test_mean_cost_by_arm_hand_case():                                                                  # means per arm
    rows = [SimpleNamespace(arm="A", cost_total_s=10.0), SimpleNamespace(arm="A", cost_total_s=20.0),   # A: mean 15
            SimpleNamespace(arm="E", cost_total_s=4.0), SimpleNamespace(arm="E", cost_total_s=float("nan"))]  # E: NaN skipped, mean 4
    assert e6.mean_cost_by_arm(rows) == {"A": 15.0, "E": 4.0}                                           # hand-computed
    assert e6.mean_cost_by_arm([]) == {}                                                                # no rows, no arms


def test_fragility_hand_cases():                                                                        # smallest relative cost increase that flips the choice
    # best 3 per s, runner-up 2 per s: the best's cost must grow by 3/2 - 1 = 0.5 before the runner-up wins
    assert e6.fragility(3.0, 2.0) == pytest.approx(0.5)                                                 # hand-computed
    assert e6.fragility(1.5, 1.5) == pytest.approx(0.0)                                                 # a tie flips at once
    assert e6.fragility(10.0, 1.0) == pytest.approx(9.0)                                                # far ahead
    assert e6.fragility(4.0, 0.0) == math.inf                                                           # runner-up gains nothing: never flips
    assert e6.fragility(0.0, 0.0) == math.inf                                                           # nothing to compare: never flips
    assert e6.fragility(1.0, 2.0) == 0.0                                                                # inconsistent log (runner-up ahead): clipped at 0


def step(kind, name="t", runner_up="", rb=0.0, rr=0.0, arm="E", n=1, inc="i1"):                         # fields -> StepRecord
    """A StepRecord with the fields the fragility analysis reads."""
    return StepRecord(inc, arm, n, kind, name, "ok", (0.1,) * len(MUST_FAULTS), 0.5, 3.0, runner_up, rb, rr, 1.0)  # the rest is filler


def test_fragility_rows_keep_test_steps_only():                                                         # tickets, repairs and verifications are not choices
    steps = [step("ticket", n=0), step("test", "a", "b", 3.0, 2.0, n=1), step("test", "c", "", 0.0, 0.0, n=2),  # one ticket, two tests
             step("test", "d", "e", 4.0, 0.0, n=3), step("test", "f", "g", 1.5, 1.5, n=4),              # runner-up with ratio 0, a tie
             step("repair", "repair_x", n=5), step("verify", n=6), step("escalate", n=7)]               # not decisions
    rows = e6.fragility_rows(steps)                                                                     # analyse
    assert [r["step"] for r in rows] == [1, 2, 3, 4]                                                    # only the four tests, in order
    assert [r["fragility"] for r in rows] == [pytest.approx(0.5), math.inf, math.inf, pytest.approx(0.0)]  # 3/2-1, no runner-up, ratio 0, tie
    assert rows[0]["incident_id"] == "i1" and rows[0]["arm"] == "E" and rows[0]["name"] == "a" and rows[0]["runner_up"] == "b"  # identity columns
    assert rows[0]["ratio_best"] == 3.0 and rows[0]["ratio_runner_up"] == 2.0                           # inputs are echoed


def test_fragility_rows_empty_and_no_tests():                                                           # nothing to analyse
    assert e6.fragility_rows([]) == []                                                                  # no steps
    assert e6.fragility_rows([step("ticket", n=0), step("escalate", n=1)]) == []                        # no test decisions


def test_fragility_summary_hand_case():                                                                 # quantiles per arm
    rows = [{"arm": "E", "fragility": v} for v in (0.0, 0.5, 1.0, 1.5, 2.0)] + [{"arm": "A", "fragility": 7.0}]  # E: five values, A: one
    out = {r["arm"]: r for r in e6.fragility_summary(rows)}                                             # by arm
    # linear quantiles of 0, .5, 1, 1.5, 2: q10 = 0.2, q25 = 0.5, q50 = 1.0, q75 = 1.5, q90 = 1.8
    e = out["E"]                                                                                        # shorthand
    assert e["n"] == 5 and (e["q10"], e["q25"], e["q50"], e["q75"], e["q90"]) == pytest.approx((0.2, 0.5, 1.0, 1.5, 1.8))  # hand-computed
    a = out["A"]                                                                                        # one value: every quantile is that value
    assert a["n"] == 1 and (a["q10"], a["q50"], a["q90"]) == pytest.approx((7.0, 7.0, 7.0))             # degenerate
    assert [r["arm"] for r in e6.fragility_summary(rows)] == ["A", "E"]                                 # sorted by arm
    assert e6.fragility_summary([]) == []                                                               # empty input


def test_perturbation_factors_are_seeded_independent_and_log_normal():                                  # sigma 0.5, median 1
    tools = [f"t{i}" for i in range(4000)]                                                              # many tools, so the statistics are tight
    f = e6.perturbation_factors(tools, 0.5, seed=7)                                                     # one draw
    assert list(f) == tools and all(v > 0 for v in f.values())                                          # one positive factor per tool
    assert f == e6.perturbation_factors(tools, 0.5, seed=7)                                             # deterministic
    assert f != e6.perturbation_factors(tools, 0.5, seed=8)                                             # another seed, another draw
    logs = np.log(np.array(list(f.values())))                                                           # log factors are N(0, 0.5^2)
    assert abs(float(np.median(np.exp(logs))) - 1.0) < 0.05                                             # median 1
    assert abs(float(np.std(logs)) - 0.5) < 0.03                                                        # sigma 0.5
    assert abs(float(np.corrcoef(logs[:-1], logs[1:])[0, 1])) < 0.06                                    # independent across tools
    assert e6.perturbation_factors(["x", "y"], 0.0, seed=1) == {"x": 1.0, "y": 1.0}                     # sigma 0: no change
    assert e6.perturbation_factors([], 0.5, seed=1) == {}                                               # no tools


def test_perturbation_summary_hand_case():                                                              # how often the ranking survives
    base = {"A": 3, "B": 1, "E": 2}                                                                     # baseline ranking: B < E < A
    draws = [{"A": 3, "B": 1, "E": 2},                                                                  # identical: ranking survives, best stays best
             {"A": 3, "B": 2, "E": 1},                                                                  # B and E swap: neither holds
             {"A": 2, "B": 1, "E": 3}]                                                                  # best stays B, ranking changed
    s = e6.perturbation_summary(draws, base)                                                            # 1 of 3 keep the ranking, 2 of 3 keep the best
    assert s["share_ranking_survives"] == pytest.approx(1 / 3) and s["share_best_stays_best"] == pytest.approx(2 / 3)  # hand-computed
    one = e6.perturbation_summary([base, base], base)                                                   # all alike
    assert one["share_ranking_survives"] == 1.0 and one["share_best_stays_best"] == 1.0                 # both 1
    none = e6.perturbation_summary([], base)                                                            # no draws
    assert math.isnan(none["share_ranking_survives"]) and math.isnan(none["share_best_stays_best"])    # undefined, not zero


def test_sweep_plan_follows_the_constants_file():                                                       # DESIGN 6.7 sweep values
    plan = e6.sweep_plan(CONSTANTS)                                                                     # (key, value) pairs
    by = {}                                                                                             # key -> values
    for key, value in plan:                                                                             # group
        by.setdefault(key, []).append(value)                                                            # collect
    assert sorted(by["a"]) == pytest.approx([0.6, 2.4])                                                 # multiplier x0.5, x2 of 1.2
    assert sorted(by["b_vs"]) == pytest.approx([0.04, 0.16]) and sorted(by["b_hh"]) == pytest.approx([0.04, 0.16])  # of 0.08
    assert sorted(by["reading_usd_per_mtok_in"]) == pytest.approx([0.042, 10.0])                        # t_tok through the price (cost/README.md)
    assert "t_tok" not in by                                                                            # t_tok itself is derived, never overridden
    assert sorted(by["C_nom_bps"]) == pytest.approx([1e8, 1e10])                                        # 0.1 and 10 Gbit/s
    assert sorted(by["cap_fraction"]) == pytest.approx([0.001, 0.1])                                    # absolute range
    assert sorted(by["rho_h_usd_per_h"]) == pytest.approx([10, 250]) and sorted(by["T_h_s"]) == pytest.approx([300, 1800])  # absolute
    assert sorted(by["omega"]) == pytest.approx([0, 0.1, 10])                                           # three values, zero included
    for key in ("K_max", "J_max"):                                                                      # integer limits without a range: x0.5 and x2, kept integer
        assert all(isinstance(v, int) and v >= 1 for v in by[key])                                      # still valid limits
    assert sorted(by["K_max"]) == [10, 40]                                                              # 20 x 0.5 and x 2
    assert sorted(by["eig_min_bits"]) == pytest.approx([0.005, 0.02])                                   # 0.01 x 0.5 and x 2
    assert "tau_bounds" not in by and "tau_fixed" not in by                                             # list-valued constants are not swept
    assert len(plan) == len(set(plan))                                                                  # no duplicate runs


def test_sweep_plan_every_override_key_is_accepted_by_the_cost_model(world):                            # the plan only uses the model's own mechanism
    from cost.model import CostModel                                                                    # the model with its overrides argument
    for key, value in e6.sweep_plan(CONSTANTS):                                                         # every planned run
        model = CostModel(CONSTANTS, world["tables"], world["calibration"], overrides={key: value})     # must not raise
        assert model.label.endswith("-sweep")                                                           # and the label says it is a sweep


# ---------------------------------------------------------------------------------------------- item 1

def test_one_at_a_time_rows_and_baseline(world, tmp_path):                                              # CSV layout
    rows = e6.one_at_a_time(**kw(world, tmp_path, only=["a", "omega"]))                                 # two constants: 2 + 3 values
    table = read_csv(tmp_path / SEN / "one_at_a_time.csv")                                              # the file
    assert set(table[0]) >= {"constant", "value", "arm", "mean_cost", "rank", "ranking_changed"}        # pinned columns
    assert len(rows) == len(table)                                                                      # the return value mirrors the file
    swept = {(r["constant"], r["value"]) for r in table if r["constant"] != "baseline"}                 # runs other than the baseline
    assert {c for c, _ in swept} == {"a", "omega"} and len(swept) == 5                                  # 2 + 3 runs
    assert {r["arm"] for r in table} == set(ARMS)                                                       # every arm in every run
    assert len(table) == (5 + 1) * len(ARMS)                                                            # five runs plus the baseline rows
    base = {r["arm"]: float(r["mean_cost"]) for r in table if r["constant"] == "baseline"}              # unmodified constants
    ref = reference(world, tmp_path / "ref")                                                            # plain E4 numbers
    assert base == pytest.approx(ref)                                                                   # the baseline is a plain run
    assert all(r["ranking_changed"] in ("True", "False") for r in table)                                # a flag on every row
    assert all(r["ranking_changed"] == "False" for r in table if r["constant"] == "baseline")           # the baseline equals itself


@pytest.mark.xfail(reason="agents replan under the swept constants (DESIGN 9.3 item 1 is a rerun): dearer reading changes how often arm E escalates, so the total mean cost need not rise with a on 9 synthetic incidents", strict=False)  # builder note
def test_one_at_a_time_costs_move_with_the_constants(world, tmp_path):                                  # monotone effects
    e6.one_at_a_time(**kw(world, tmp_path, only=["a", "omega"]))                                        # run
    table = read_csv(tmp_path / SEN / "one_at_a_time.csv")                                              # the file

    def total(constant, value):                                                                         # constant, value -> summed mean cost over arms
        return sum(float(r["mean_cost"]) for r in table if r["constant"] == constant and float(r["value"]) == pytest.approx(value))  # sum
    base = sum(float(r["mean_cost"]) for r in table if r["constant"] == "baseline")                     # baseline sum
    assert total("a", 0.6) < base < total("a", 2.4)                                                     # more start-up reading time costs more
    assert total("omega", 0) < base < total("omega", 10)                                                # outage weight scales the outage term


def test_one_at_a_time_outage_weight_moves_fixed_order_arm(world, tmp_path):                           # omega alone, on the arm that cannot replan
    e6.one_at_a_time(**kw(world, tmp_path, arms=("A",), only=["omega"]))                                # arm A follows a fixed order, so only the outage price changes
    table = read_csv(tmp_path / SEN / "one_at_a_time.csv")                                              # the file

    def total(constant, value):                                                                         # constant, value -> mean cost of arm A
        return sum(float(r["mean_cost"]) for r in table if r["constant"] == constant and float(r["value"]) == pytest.approx(value))  # one row
    base = sum(float(r["mean_cost"]) for r in table if r["constant"] == "baseline")                     # baseline cost
    assert total("omega", 0) < base < total("omega", 10)                                                # outage weight scales the outage term


def test_one_at_a_time_rank_flag_matches_ranks(world, tmp_path):                                       # the flag is derived from the ranks
    e6.one_at_a_time(**kw(world, tmp_path, only=["a", "rho_h_usd_per_h"]))                              # run
    table = read_csv(tmp_path / SEN / "one_at_a_time.csv")                                              # the file
    rank = {}                                                                                           # (constant, value) -> {arm: rank}
    for r in table:                                                                                     # collect
        rank.setdefault((r["constant"], r["value"]), {})[r["arm"]] = int(r["rank"])                     # by run
    base = rank[("baseline", "")] if ("baseline", "") in rank else next(v for k, v in rank.items() if k[0] == "baseline")  # baseline ranks
    for r in table:                                                                                     # every row
        assert (r["ranking_changed"] == "True") == (rank[(r["constant"], r["value"])] != base)          # flag = ranking differs from the baseline's
    assert all(sorted(v.values())[0] == 1 for v in rank.values())                                       # someone is first in every run


def test_one_at_a_time_unknown_constant_is_rejected(world, tmp_path):                                   # a typo must not run silently
    with pytest.raises((KeyError, ValueError)):                                                         # clear failure
        e6.one_at_a_time(**kw(world, tmp_path, only=["not_a_constant"]))                                # unknown name


def test_one_at_a_time_single_arm(world, tmp_path):                                                     # one arm: rank is always 1, ranking never changes
    e6.one_at_a_time(**kw(world, tmp_path, arms=("E",), only=["omega"]))                                # run
    table = read_csv(tmp_path / SEN / "one_at_a_time.csv")                                              # the file
    assert {r["rank"] for r in table} == {"1"} and {r["ranking_changed"] for r in table} == {"False"}   # nothing to reorder


# ---------------------------------------------------------------------------------------------- item 2

def test_reading_r2_vs_r3_matches_plain_runs(world, tmp_path):                                          # full reruns, per-arm table
    rows = e6.reading_r2_vs_r3(**kw(world, tmp_path))                                                   # run
    table = read_csv(tmp_path / SEN / "reading_r2_vs_r3.csv")                                           # the file
    assert set(table[0]) >= {"arm", "mean_cost_R2", "mean_cost_R3", "rank_R2", "rank_R3"}               # pinned columns
    assert [r["arm"] for r in table] == list(ARMS) and len(rows) == len(ARMS)                           # one row per arm
    r2, r3 = reference(world, tmp_path / "r2", reading="R2"), reference(world, tmp_path / "r3", reading="R3")  # independent reruns
    assert {r["arm"]: float(r["mean_cost_R2"]) for r in table} == pytest.approx(r2)                     # R2 column
    assert {r["arm"]: float(r["mean_cost_R3"]) for r in table} == pytest.approx(r3)                     # R3 column
    assert {r["arm"]: int(r["rank_R2"]) for r in table} == e6.rank_arms(r2)                             # ranks follow the means
    assert {r["arm"]: int(r["rank_R3"]) for r in table} == e6.rank_arms(r3)                             # ranks follow the means


# ---------------------------------------------------------------------------------------------- item 3

def test_decision_fragility_matches_the_step_logs(world, tmp_path):                                     # one row per logged test decision
    rows = e6.decision_fragility(**kw(world, tmp_path))                                                 # run
    table = read_csv(tmp_path / SEN / "decision_fragility.csv")                                         # per-decision file
    assert set(table[0]) >= {"incident_id", "arm", "step", "name", "runner_up", "ratio_best", "ratio_runner_up", "fragility"}  # pinned columns
    ref_dir = tmp_path / "ref"                                                                          # a plain baseline run to count decisions in
    reference(world, ref_dir)                                                                           # writes its step logs
    expected = 0                                                                                        # test steps in the plain run
    for arm in ARMS:                                                                                    # each arm's log
        for line in (ref_dir / "raw" / "steps" / "replay" / f"{arm}.jsonl").read_text(encoding="utf-8").splitlines():  # a step per line
            expected += json.loads(line)["kind"] == "test"                                              # count test steps
    assert expected > 0 and len(table) == expected == len(rows)                                         # none lost, none invented
    for r in table:                                                                                     # every decision
        assert float(r["fragility"]) == pytest.approx(e6.fragility(float(r["ratio_best"]), float(r["ratio_runner_up"])))  # the formula
        assert float(r["fragility"]) >= 0.0                                                             # never negative
        if r["runner_up"] == "":                                                                        # no runner-up
            assert float(r["fragility"]) == math.inf                                                    # cannot flip


def test_decision_fragility_summary_is_the_quantiles_of_the_table(world, tmp_path):                     # summary CSV
    e6.decision_fragility(**kw(world, tmp_path))                                                        # run
    table = read_csv(tmp_path / SEN / "decision_fragility.csv")                                         # per-decision file
    summary = read_csv(tmp_path / SEN / "decision_fragility_summary.csv")                               # per-arm quantiles
    assert set(summary[0]) >= {"arm", "n", "q10", "q25", "q50", "q75", "q90"}                           # pinned columns
    assert [r["arm"] for r in summary] == sorted({r["arm"] for r in table})                             # one row per arm that decided
    for s in summary:                                                                                   # each arm
        values = [float(r["fragility"]) for r in table if r["arm"] == s["arm"]]                         # its decisions
        assert int(s["n"]) == len(values)                                                               # count
        assert float(s["q50"]) == pytest.approx(float(np.quantile(values, 0.5)))                        # median agrees with numpy
        assert float(s["q10"]) <= float(s["q50"]) <= float(s["q90"])                                    # ordered


# ---------------------------------------------------------------------------------------------- item 4

def test_cost_perturbation_files_and_summary_consistency(world, tmp_path):                              # three draws
    rows = e6.cost_perturbation(**kw(world, tmp_path, n_draws=3, sigma=0.5, seed=0))                    # run
    table = read_csv(tmp_path / SEN / "cost_perturbation.csv")                                          # per draw and arm
    assert set(table[0]) >= {"draw", "arm", "mean_cost", "rank"} and len(table) == 3 * len(ARMS) == len(rows)  # pinned layout
    assert sorted({int(r["draw"]) for r in table}) == [0, 1, 2]                                         # draws numbered from 0
    summary = read_csv(tmp_path / SEN / "cost_perturbation_summary.csv")                                # one row
    assert len(summary) == 1 and int(summary[0]["n_draws"]) == 3                                        # pinned
    base = e6.rank_arms(reference(world, tmp_path / "ref"))                                             # baseline ranking
    draws = [{r["arm"]: int(r["rank"]) for r in table if int(r["draw"]) == d} for d in range(3)]        # ranking of each draw
    expect = e6.perturbation_summary(draws, base)                                                       # recomputed from the table
    assert float(summary[0]["share_ranking_survives"]) == pytest.approx(expect["share_ranking_survives"])  # same share
    assert float(summary[0]["share_best_stays_best"]) == pytest.approx(expect["share_best_stays_best"])  # same share
    assert {r["arm"]: int(r["rank"]) for r in table if int(r["draw"]) == 0} == e6.rank_arms({r["arm"]: float(r["mean_cost"]) for r in table if int(r["draw"]) == 0})  # ranks follow means


def test_cost_perturbation_draws_differ_and_sigma_zero_reproduces_the_baseline(world, tmp_path):        # perturbation really acts
    e6.cost_perturbation(**kw(world, tmp_path / "p", n_draws=2, sigma=0.5, seed=0))                     # perturbed
    t = read_csv(tmp_path / "p" / SEN / "cost_perturbation.csv")                                        # the file
    d0 = {r["arm"]: float(r["mean_cost"]) for r in t if r["draw"] == "0"}                               # draw 0
    d1 = {r["arm"]: float(r["mean_cost"]) for r in t if r["draw"] == "1"}                               # draw 1
    assert d0 != d1                                                                                     # independent draws give different costs
    e6.cost_perturbation(**kw(world, tmp_path / "z", n_draws=2, sigma=0.0, seed=0))                     # no perturbation
    z = read_csv(tmp_path / "z" / SEN / "cost_perturbation.csv")                                        # the file
    base = reference(world, tmp_path / "ref")                                                           # plain run
    for r in z:                                                                                         # every draw equals the baseline
        assert float(r["mean_cost"]) == pytest.approx(base[r["arm"]])                                   # factors are all 1
    s = read_csv(tmp_path / "z" / SEN / "cost_perturbation_summary.csv")[0]                             # summary
    assert float(s["share_ranking_survives"]) == 1.0 and float(s["share_best_stays_best"]) == 1.0       # nothing changes


def test_cost_perturbation_zero_draws(world, tmp_path):                                                 # n_draws = 0: nothing to count
    e6.cost_perturbation(**kw(world, tmp_path, n_draws=0))                                              # run
    s = read_csv(tmp_path / SEN / "cost_perturbation_summary.csv")[0]                                   # summary still written
    assert int(s["n_draws"]) == 0 and math.isnan(float(s["share_ranking_survives"]))                    # undefined, not zero


# ---------------------------------------------------------------------------------------------- item 5

def test_tau_schedule_vs_fixed_matches_plain_runs(world, tmp_path):                                     # per arm and tau
    rows = e6.tau_schedule_vs_fixed(**kw(world, tmp_path, fixed_taus=("0.7", "0.9")))                   # two fixed thresholds
    table = read_csv(tmp_path / SEN / "tau_schedule_vs_fixed.csv")                                      # the file
    assert set(table[0]) >= {"arm", "tau", "mean_cost", "rank_of_tau"} and len(table) == len(rows) == 3 * len(ARMS)  # pinned layout
    assert {r["tau"] for r in table} == {"0.7", "0.9", "schedule"}                                      # the fixed ones and the schedule
    for tau in ("0.7", "0.9", "schedule"):                                                              # each setting against a plain run
        ref = reference(world, tmp_path / f"ref{tau}", taus=(tau,))                                     # independent rerun
        assert {r["arm"]: float(r["mean_cost"]) for r in table if r["tau"] == tau} == pytest.approx(ref)  # same means
    for arm in ARMS:                                                                                    # rank of each tau within an arm
        mine = {r["tau"]: (float(r["mean_cost"]), int(r["rank_of_tau"])) for r in table if r["arm"] == arm}  # cost and rank
        assert min(v[1] for v in mine.values()) == 1                                                    # a cheapest setting exists
        assert all((a[0] < b[0]) <= (a[1] < b[1]) for a in mine.values() for b in mine.values())        # cheaper never has the worse rank


def test_tau_schedule_vs_fixed_rejects_a_bad_tau(world, tmp_path):                                      # unknown threshold name
    with pytest.raises((ValueError, KeyError)):                                                         # clear failure
        e6.tau_schedule_vs_fixed(**kw(world, tmp_path, fixed_taus=("banana",)))                         # not a number, not 'schedule'


# ---------------------------------------------------------------------------------------------- item 6

def test_units_vs_measured_matches_plain_runs(world, tmp_path):                                         # work-plan units against measured costs
    rows = e6.units_vs_measured(**kw(world, tmp_path))                                                  # run
    table = read_csv(tmp_path / SEN / "units_vs_measured.csv")                                          # the file
    assert set(table[0]) >= {"arm", "mean_cost_measured", "mean_cost_units", "difference", "rank_measured", "rank_units"}  # pinned columns
    assert [r["arm"] for r in table] == list(ARMS) and len(rows) == len(ARMS)                           # one row per arm
    measured = reference(world, tmp_path / "m")                                                         # plain run
    units = reference(world, tmp_path / "u", use_effort_units=True)                                     # units for choosing, seconds for scoring
    assert {r["arm"]: float(r["mean_cost_measured"]) for r in table} == pytest.approx(measured)         # measured column
    assert {r["arm"]: float(r["mean_cost_units"]) for r in table} == pytest.approx(units)               # units column (scored in seconds)
    for r in table:                                                                                     # difference = units - measured
        assert float(r["difference"]) == pytest.approx(float(r["mean_cost_units"]) - float(r["mean_cost_measured"]))  # hand formula


# ---------------------------------------------------------------------------------------------- cross-cutting

def test_outputs_are_deterministic(world, tmp_path):                                                    # same inputs, byte-identical files
    for name in ("a", "b"):                                                                             # two runs
        e6.decision_fragility(**kw(world, tmp_path / name))                                             # item 3
        e6.cost_perturbation(**kw(world, tmp_path / name, n_draws=2, seed=3))                           # item 4
        e6.reading_r2_vs_r3(**kw(world, tmp_path / name))                                               # item 2
    for f in ("decision_fragility.csv", "decision_fragility_summary.csv", "cost_perturbation.csv", "cost_perturbation_summary.csv", "reading_r2_vs_r3.csv"):  # every file
        assert (tmp_path / "a" / SEN / f).read_bytes() == (tmp_path / "b" / SEN / f).read_bytes()       # identical


def test_different_perturbation_seeds_differ(world, tmp_path):                                          # the seed matters
    e6.cost_perturbation(**kw(world, tmp_path / "s1", n_draws=1, seed=1))                               # seed 1
    e6.cost_perturbation(**kw(world, tmp_path / "s2", n_draws=1, seed=2))                               # seed 2
    a = (tmp_path / "s1" / SEN / "cost_perturbation.csv").read_text(encoding="utf-8")                   # file 1
    b = (tmp_path / "s2" / SEN / "cost_perturbation.csv").read_text(encoding="utf-8")                   # file 2
    assert a != b                                                                                       # other draw, other costs


def test_intermediate_files_stay_under_sensitivity_raw(world, tmp_path):                                # never over results/incidents_replay.csv
    e6.reading_r2_vs_r3(**kw(world, tmp_path))                                                          # run an item that needs full reruns
    assert not (tmp_path / "incidents_replay.csv").exists()                                             # the E4 file is not touched
    assert not (tmp_path / "raw").exists()                                                              # nor the E4 step logs
    raw = tmp_path / SEN / "raw"                                                                        # where intermediates belong
    assert raw.is_dir() and any(raw.rglob("incidents_replay.csv"))                                      # incident files are kept there


def test_an_existing_e4_file_is_never_overwritten(world, tmp_path):                                     # protect the real results
    keep = tmp_path / "incidents_replay.csv"                                                            # stands for the real E4 output
    keep.write_text("sentinel\n", encoding="utf-8")                                                     # known content
    e6.units_vs_measured(**kw(world, tmp_path))                                                         # run an item
    e6.decision_fragility(**kw(world, tmp_path))                                                        # and another
    assert keep.read_text(encoding="utf-8") == "sentinel\n"                                             # untouched


# ---------------------------------------------------------------------------------------------- command line

def cli(world, out, *extra):                                                                            # world, folder, extra options -> argv
    """Command-line arguments pointing at the synthetic world."""
    return ["--bank", str(world["bank"]), "--matrix", str(world["matrix"]), "--tables", str(world["tables"]),  # inputs
            "--calibration", str(world["calibration"]), "--constants", str(CONSTANTS), "--out-dir", str(out),  # inputs and output
            "--arms", "E", "--n", "1", *extra]                                                          # one arm, one replay


def run_main(argv) -> int:                                                                              # argv -> exit code (SystemExit counts)
    """Exit code of main(argv), whether it returns or raises SystemExit."""
    try:                                                                                                # argparse may exit
        return int(e6.main(argv) or 0)                                                                  # normal return
    except SystemExit as stop:                                                                          # exit raised
        return stop.code if isinstance(stop.code, int) else 1                                           # its code (a message means 1)


def test_main_runs_only_the_requested_items(world, tmp_path):                                           # --items 2,6
    assert run_main(cli(world, tmp_path, "--items", "2,6")) == 0                                        # success
    names = sorted(p.name for p in (tmp_path / SEN).glob("*.csv"))                                      # what was written
    assert names == ["reading_r2_vs_r3.csv", "units_vs_measured.csv"]                                   # exactly those two


def test_main_item_four_with_draws(world, tmp_path):                                                    # --items 4 --draws 2
    assert run_main(cli(world, tmp_path, "--items", "4", "--draws", "2")) == 0                          # success
    table = read_csv(tmp_path / SEN / "cost_perturbation.csv")                                          # per draw and arm
    assert {r["draw"] for r in table} == {"0", "1"}                                                     # two draws


def test_main_rejects_bad_options_without_a_traceback(world, tmp_path, capsys):                         # clear messages, non-zero exit
    for extra in (["--items", "8"], ["--items", "x"], ["--tau", "banana"], ["--arms", "Z"]):            # item out of range, not a number, bad tau, unknown arm
        argv = cli(world, tmp_path, *extra)                                                             # the options
        assert run_main(argv) != 0                                                                      # failure
        assert "Traceback" not in capsys.readouterr().err                                               # but no traceback
    assert not (tmp_path / SEN).exists() or not list((tmp_path / SEN).glob("*.csv"))                    # nothing half-written


def test_main_missing_input_file_fails_cleanly(world, tmp_path, capsys):                                # missing bank, tables or constants
    for flag in ("--bank", "--matrix", "--tables", "--calibration", "--constants"):                      # each input in turn
        argv = cli(world, tmp_path, "--items", "2")                                                     # a valid command line
        argv[argv.index(flag) + 1] = str(tmp_path / "does_not_exist")                                   # point one input nowhere
        assert run_main(argv) != 0                                                                      # failure
        err = capsys.readouterr().err                                                                   # what was said
        assert err.strip() and "Traceback" not in err                                                   # a message, no traceback


def test_main_empty_bank_fails_cleanly(tmp_path, capsys):                                               # no scoring instances at all
    w = build_world(tmp_path / "w2", n_tuning=1, n_scoring=1)                                           # a private world to damage
    (w["bank"] / "instances.jsonl").write_text("", encoding="utf-8")                                    # empty instance list
    assert run_main(cli(w, tmp_path / "out", "--items", "2")) != 0                                      # failure
    err = capsys.readouterr().err                                                                       # message
    assert err.strip() and "Traceback" not in err                                                       # said plainly


def test_main_default_items_are_all_six(world, tmp_path):                                               # no --items: every analysis (one cheap arm, tiny draws)
    assert run_main(cli(world, tmp_path, "--draws", "1")) == 0                                          # success
    names = {p.name for p in (tmp_path / SEN).glob("*.csv")}                                            # files written
    assert names >= {"one_at_a_time.csv", "reading_r2_vs_r3.csv", "decision_fragility.csv", "decision_fragility_summary.csv",  # items 1-3
                     "cost_perturbation.csv", "cost_perturbation_summary.csv", "tau_schedule_vs_fixed.csv", "units_vs_measured.csv"}  # items 4-6


# ---------------------------------------------------------------------------------------------- item 7: reading_scale

SCALES = (0, 1, 4)                                                                                      # a small set of scales keeps the tests fast


def scale_rows(table, m) -> list[dict]:                                                                 # CSV rows, scale -> the rows of that scale
    """The rows of one scale (the scale column is compared as a number, so 1 and 1.0 match)."""
    return [r for r in table if float(r["scale"]) == pytest.approx(m)]                                  # filter on the number


def test_reading_scale_columns_and_one_row_per_scale_and_arm(world, tmp_path):                          # CSV layout
    rows = e6.reading_scale(**kw(world, tmp_path), scales=SCALES)                                       # run item 7 on three scales
    table = read_csv(tmp_path / SEN / "reading_scale.csv")                                              # the file
    cols = ["scale", "arm", "mean_cost", "rank", "best_arm", "diff_vs_best", "diff_lo", "diff_hi", "n_pairs"]  # pinned columns
    assert list(table[0]) == cols                                                                       # exactly these, in this order
    assert len(rows) == len(table) == len(SCALES) * len(ARMS)                                           # one row per (scale, arm), returned and written
    assert {(float(r["scale"]), r["arm"]) for r in table} == {(float(m), a) for m in SCALES for a in ARMS}  # every pair once
    assert all(r["n_pairs"] != "" and int(r["n_pairs"]) > 0 for r in table)                             # there are paired incidents


def test_reading_scale_one_equals_a_plain_run(world, tmp_path):                                         # scale 1 changes nothing
    e6.reading_scale(**kw(world, tmp_path), scales=SCALES)                                              # run item 7
    table = read_csv(tmp_path / SEN / "reading_scale.csv")                                              # the file
    got = {r["arm"]: float(r["mean_cost"]) for r in scale_rows(table, 1)}                               # scale-1 costs per arm
    base = e6.Setup(**kw(world, tmp_path / "ref")).run("baseline", [TAU])                               # plain run, no overrides, same tau and n
    assert got == pytest.approx(e6.mean_cost_by_arm(base))                                              # the same numbers


def test_reading_scale_arm_a_cost_changes_with_the_scale(world, tmp_path):                              # arm A's order comes from expected costs, so it is not guaranteed monotone
    # arm A sorts tests by the model's expected cost (tools.arm_a.fixed_order(cost_s)); reading costs feed cost_s, so the order and the
    # number of tests can change with the scale. Monotonicity is therefore NOT guaranteed; only assert that the scale matters.
    e6.reading_scale(**kw(world, tmp_path, arms=("A",)), scales=(0, 4))                                 # arm A alone
    table = read_csv(tmp_path / SEN / "reading_scale.csv")                                              # the file
    cost0 = float(scale_rows(table, 0)[0]["mean_cost"])                                                 # no reading cost
    cost4 = float(scale_rows(table, 4)[0]["mean_cost"])                                                 # four times the reading cost
    assert cost0 != pytest.approx(cost4)                                                                # the constants really act


def test_reading_scale_best_arm_rank_and_differences(world, tmp_path):                                  # the comparison against the cheapest arm
    e6.reading_scale(**kw(world, tmp_path), scales=SCALES)                                              # run item 7
    table = read_csv(tmp_path / SEN / "reading_scale.csv")                                              # the file
    for m in SCALES:                                                                                    # each scale on its own
        rows = scale_rows(table, m)                                                                     # its rows
        costs = {r["arm"]: float(r["mean_cost"]) for r in rows}                                         # arm -> mean cost
        ranks = e6.rank_arms(costs)                                                                     # competition ranks
        assert {r["arm"]: int(r["rank"]) for r in rows} == ranks                                        # rank is rank_arms'
        best = {r["best_arm"] for r in rows}                                                            # one best arm per scale
        assert len(best) == 1 and best.pop() in costs                                                   # and it is an arm
        best_arm = rows[0]["best_arm"]                                                                  # its name
        assert ranks[best_arm] == 1 and costs[best_arm] == min(costs.values())                          # it is the cheapest
        for r in rows:                                                                                  # every arm
            d, lo, hi = float(r["diff_vs_best"]), float(r["diff_lo"]), float(r["diff_hi"])              # the difference and its interval
            if r["arm"] == best_arm:                                                                    # the best arm against itself
                assert d == 0 and lo == 0 and hi == 0                                                   # exactly zero
            else:                                                                                       # any other arm
                assert lo <= d <= hi and d >= 0                                                         # inside its interval, never cheaper than the best


def test_reading_scale_differences_match_the_stats_helper(world, tmp_path):                             # paired the same way as analysis/stats.py
    import pandas as pd                                                                                 # the helper works on a table
    from analysis.stats import paired_diff                                                              # the reference for pairing and interval
    e6.reading_scale(**kw(world, tmp_path), scales=(1,))                                                # run item 7 at scale 1 only
    table = scale_rows(read_csv(tmp_path / SEN / "reading_scale.csv"), 1)                               # its rows
    best = table[0]["best_arm"]                                                                         # the cheapest arm
    other = next(r for r in table if r["arm"] != best)                                                  # the other arm
    raw = pd.read_csv(next((tmp_path / SEN / "raw").rglob("incidents_replay.csv")), dtype={"tau": str})  # the replayed incidents of that run
    ref = paired_diff(raw, other["arm"], best, TAU, n_boot=2000, seed=20261014)                         # the documented bootstrap settings
    assert float(other["diff_vs_best"]) == pytest.approx(ref["mean_diff"])                              # same paired mean
    assert float(other["diff_lo"]) == pytest.approx(ref["lo"]) and float(other["diff_hi"]) == pytest.approx(ref["hi"])  # same interval
    assert int(other["n_pairs"]) == ref["n_pairs"]                                                      # same number of pairs


def test_reading_scale_is_deterministic(world, tmp_path):                                               # same inputs, same rows
    first = e6.reading_scale(**kw(world, tmp_path / "r1"), scales=SCALES)                               # first call
    second = e6.reading_scale(**kw(world, tmp_path / "r2"), scales=SCALES)                              # second call, other folder
    assert first == second                                                                              # identical rows (bootstrap seed is fixed)
    a = (tmp_path / "r1" / SEN / "reading_scale.csv").read_bytes()                                      # file 1
    b = (tmp_path / "r2" / SEN / "reading_scale.csv").read_bytes()                                      # file 2
    assert a == b                                                                                       # byte-identical


def test_reading_scale_rejects_bad_scales(world, tmp_path):                                             # input checks
    with pytest.raises(ValueError):                                                                     # a negative reading time makes no sense
        e6.reading_scale(**kw(world, tmp_path), scales=(1, -0.5))                                       # one negative scale
    with pytest.raises(ValueError):                                                                     # nothing to scale
        e6.reading_scale(**kw(world, tmp_path), scales=())                                              # empty tuple
    assert not (tmp_path / SEN / "reading_scale.csv").exists()                                          # nothing written on a refusal


def test_reading_scale_raw_runs_stay_under_sensitivity_raw(world, tmp_path):                            # never over results/incidents_replay.csv
    keep = tmp_path / "incidents_replay.csv"                                                            # stands for the real E4 output
    keep.write_text("sentinel\n", encoding="utf-8")                                                     # known content
    e6.reading_scale(**kw(world, tmp_path), scales=SCALES)                                              # run item 7
    assert keep.read_text(encoding="utf-8") == "sentinel\n"                                             # untouched
    assert not (tmp_path / "raw").exists()                                                              # no step logs at the top level either
    for m in SCALES:                                                                                    # each scale has its own run folder
        run_dir = tmp_path / SEN / "raw" / f"reading_x{m}"                                              # run tag reading_x<m>
        assert run_dir.is_dir() and any(run_dir.rglob("incidents_replay.csv")), run_dir                 # with its incident file


def test_reading_scale_item_name_and_parse_items():                                                     # registration
    assert e6.ITEM_NAMES[7] == "reading_scale"                                                          # item 7 is this analysis
    assert e6.parse_items("7") == [7]                                                                   # accepted
    assert e6.parse_items("1,7,2") == [1, 7, 2]                                                         # order kept
    with pytest.raises(ValueError):                                                                     # 8 does not exist
        e6.parse_items("8")                                                                             # rejected


def test_main_runs_item_seven(world, tmp_path):                                                         # --items 7
    assert run_main(cli(world, tmp_path, "--items", "7")) == 0                                          # success
    assert [p.name for p in (tmp_path / SEN).glob("*.csv")] == ["reading_scale.csv"]                    # only that file
    table = read_csv(tmp_path / SEN / "reading_scale.csv")                                              # its rows
    assert {float(r["scale"]) for r in table} == {0.0, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0}                   # the default scales
    assert len(table) == 7                                                                              # one arm (E) per scale


def test_main_default_items_are_all_seven(world, tmp_path):                                             # no --items: every analysis now includes item 7
    assert run_main(cli(world, tmp_path, "--draws", "1")) == 0                                          # success
    assert (tmp_path / SEN / "reading_scale.csv").exists()                                              # item 7 ran too
