"""E6: the seven sensitivity analyses of DESIGN 9.3, all in replay; results go to <out-dir>/sensitivity/*.csv."""

from __future__ import annotations                                       # type hints may name classes defined further down
import argparse                                                          # command-line options
import csv                                                               # the results are CSV files
import json                                                              # step logs are JSON lines, constants are JSON
import math                                                              # inf and nan
import sys                                                               # exit code and messages
from dataclasses import dataclass                                        # the settings shared by all seven analyses
from pathlib import Path                                                 # file-system paths
import numpy as np                                                       # quantiles and random draws
from agent.env import ReplayEnv, load_replay_data                        # replay of recorded measurements
from agent.runner import run_batch                                       # runs the arms and writes the incident files
from contracts import IncidentResult, StepRecord                         # the result row and the step record
from cost.model import CostModel                                         # the cost model, which already knows how to override a constant
from experiments.check_leakage import find_leaks                         # the run refuses to start on a leak
from experiments.e4_replay import ARM_NAMES, arm_factory, scoring_incidents  # the E4 pieces we reuse

PRICE_KEY = "reading_usd_per_mtok_in"                                    # t_tok is swept through the input price (cost/README.md); it only acts under reading R3
INTEGER_LIMITS = ("K_max", "J_max")                                      # loop limits must stay whole numbers of at least 1
READING_CONSTANTS = ("a", "b_vs", "b_hh")                                  # the reading-time constants item 7 scales together
ITEM_NAMES = {1: "one_at_a_time", 2: "reading_r2_vs_r3", 3: "decision_fragility", 4: "cost_perturbation", 5: "tau_schedule_vs_fixed", 6: "units_vs_measured", 7: "reading_scale"}  # item number -> function name


def zero_clock() -> float:                                               # no arguments -> 0
    """CPU clock that never advances: the agent's own cost is 0 and runs are byte-for-byte reproducible (a real CPU clock differs on every run)."""
    return 0.0                                                           # constant


# ------------------------------------------------------------------------------------------------ pure helpers

def rank_arms(mean_cost: dict) -> dict:                                  # {arm: mean cost} -> {arm: rank}
    """Rank 1 = cheapest; arms with equal cost share the lowest rank (1, 1, 3); a NaN cost ranks after every number."""
    numbers = [c for c in mean_cost.values() if not math.isnan(c)]       # the costs that can be compared
    ranks = {}                                                           # arm -> rank
    for arm, cost in mean_cost.items():                                  # each arm
        if math.isnan(cost):                                             # no cost at all
            ranks[arm] = len(numbers) + 1                                # after everybody who has one
        else:                                                            # a real cost
            ranks[arm] = 1 + sum(1 for c in numbers if c < cost)         # one more than the number of strictly cheaper arms
    return ranks                                                         # ranks by arm


def mean_cost_by_arm(rows) -> dict:                                      # result rows -> {arm: mean total cost}
    """Mean cost_total_s of each arm; NaN costs are skipped; an arm with no usable cost is left out."""
    costs: dict[str, list] = {}                                          # arm -> its costs
    for row in rows:                                                     # every result
        if not math.isnan(row.cost_total_s):                             # skip NaN
            costs.setdefault(row.arm, []).append(row.cost_total_s)       # collect
    return {arm: float(np.mean(values)) for arm, values in costs.items()}  # one mean per arm


def fragility(ratio_best: float, ratio_runner_up: float) -> float:       # gain per second of both tests -> relative cost increase that flips the choice
    """The chosen test's cost must grow by ratio_best / ratio_runner_up - 1 before the runner-up has the better gain per second."""
    if ratio_runner_up == 0:                                             # the runner-up gains nothing, so it can never win
        return math.inf                                                  # never flips
    return max(ratio_best / ratio_runner_up - 1.0, 0.0)                  # a log where the runner-up was ahead counts as 0


def fragility_rows(steps) -> list[dict]:                                 # StepRecords -> one dict per logged test decision
    """Only steps of kind 'test' are decisions between tests; tickets, repairs and checks are not."""
    return [{"incident_id": s.incident_id, "arm": s.arm, "step": s.step, "name": s.name, "runner_up": s.runner_up,  # which decision
             "ratio_best": s.ratio_best, "ratio_runner_up": s.ratio_runner_up,  # the two gains per second
             "fragility": fragility(s.ratio_best, s.ratio_runner_up)}    # how far the choice is from flipping
            for s in steps if s.kind == "test"]                          # tests only


def fragility_summary(rows: list[dict]) -> list[dict]:                   # fragility rows -> quantiles per arm
    """n and the 10, 25, 50, 75, 90 percent quantiles (numpy linear) of the fragility of each arm, arms sorted by name."""
    out = []                                                             # one dict per arm
    for arm in sorted({r["arm"] for r in rows}):                         # each arm that decided something
        values = [r["fragility"] for r in rows if r["arm"] == arm]       # its decisions
        q = np.quantile(values, [0.10, 0.25, 0.50, 0.75, 0.90])          # the five quantiles
        out.append({"arm": arm, "n": len(values), **{f"q{p}": float(v) for p, v in zip((10, 25, 50, 75, 90), q)}})  # one summary row
    return out                                                           # sorted by arm


def perturbation_factors(tools, sigma: float, seed: int) -> dict:        # tool names, spread, seed -> {tool: factor}
    """One independent log-normal factor per tool: median 1, spread sigma on the log scale; sigma 0 gives 1.0 for every tool."""
    tools = list(tools)                                                  # fixed order, so the draw does not depend on the container
    draws = np.random.default_rng(seed).lognormal(mean=0.0, sigma=sigma, size=len(tools))  # exp(N(0, sigma^2))
    return {tool: float(f) for tool, f in zip(tools, draws)}             # one factor each


def perturbation_summary(draw_ranks: list[dict], baseline_ranks: dict) -> dict:  # rankings of the draws, baseline ranking -> shares
    """Share of draws that keep the whole baseline ranking, and share that keep the same best arm(s); NaN without draws."""
    if not draw_ranks:                                                   # nothing to count
        return {"share_ranking_survives": math.nan, "share_best_stays_best": math.nan}  # undefined, not zero
    best = {arm for arm, r in baseline_ranks.items() if r == 1}          # best arm(s) of the baseline
    same = sum(1 for d in draw_ranks if d == baseline_ranks)             # draws with the identical ranking
    same_best = sum(1 for d in draw_ranks if {arm for arm, r in d.items() if r == 1} == best)  # draws with the same best arm(s)
    return {"share_ranking_survives": same / len(draw_ranks), "share_best_stays_best": same_best / len(draw_ranks)}  # shares


def sweep_plan(constants_path) -> list[tuple]:                           # constants file -> [(override key, value)]
    """Item 1 runs: every numeric constant at the values the file gives, else at x0.5 and x2; list-valued constants are skipped."""
    with open(constants_path, encoding="utf-8") as f:                    # the frozen constants
        constants = json.load(f)["constants"]                            # name -> description block
    plan = []                                                            # (key, value) pairs
    for name, spec in constants.items():                                 # each constant
        value = spec.get("value")                                        # its frozen value
        if name == "t_tok":                                              # derived from an input price, so the price is swept instead
            plan += [(PRICE_KEY, price) for price in spec["sweep"]]      # cheapest and dearest price
            continue                                                     # next constant
        if isinstance(value, (list, bool)) or not isinstance(value, (int, float)):  # tau_bounds, tau_fixed, ...
            continue                                                     # not a single number
        if "sweep" not in spec:                                          # no range given in the file
            values = [value * 0.5, value * 2]                            # half and double
        elif spec.get("sweep_kind") == "multiplier":                     # the file gives factors
            values = [value * m for m in spec["sweep"]]                  # apply them
        else:                                                            # the file gives the values themselves
            values = list(spec["sweep"])                                 # use them
        if name in INTEGER_LIMITS:                                       # whole numbers, at least 1 (J_max 1.5 becomes 2)
            values = [max(1, int(round(v))) for v in values]             # round
        if name == "settle_percentile":                                  # a percentile cannot exceed 100 (95 x 2 = 190 would be invalid)
            values = [min(v, 100) for v in values]                       # clip
        plan += [(name, v) for v in values]                              # add the runs
    return list(dict.fromkeys(plan))                                     # no duplicate runs, order kept


class PerturbedCostModel(CostModel):                                     # the cost model with one multiplier per tool
    """CostModel whose test costs (the believed one and the charged one) are multiplied by a factor per tool; no factors = the plain model."""

    def __init__(self, *args, factors: dict | None = None, **kwargs):    # CostModel arguments plus the factors
        """Build the plain model, then remember the factors."""
        super().__init__(*args, **kwargs)                                # the plain model
        self.factors = dict(factors or {})                               # tool -> factor, missing tools count as 1

    def expected_test_cost(self, tool, belief) -> float:                 # cost the agent believes when choosing
        """Plain expected cost times the tool's factor."""
        return super().expected_test_cost(tool, belief) * self.factors.get(tool, 1.0)  # scaled

    def charged_test_cost(self, result) -> float:                        # cost charged to the incident
        """Plain charged cost times the tool's factor."""
        return super().charged_test_cost(result) * self.factors.get(result.tool, 1.0)  # scaled


# ------------------------------------------------------------------------------------------------ running arms

@dataclass
class Setup:                                                             # inputs and settings shared by the seven analyses
    """Paths, arms and options every analysis takes (the same as E4's)."""
    bank_dir: object                                                     # E1 bank folder
    matrix_csv: object                                                   # E2 repair matrix
    tables_path: object                                                  # likelihood tables
    calibration_path: object                                             # calibration file
    constants_path: object                                               # frozen constants
    out_dir: object                                                      # results folder; everything goes under <out_dir>/sensitivity/
    arms: tuple = ARM_NAMES                                              # arms to compare
    tau: str = "0.9"                                                     # repair threshold of the baseline
    n_per_instance: int = 20                                             # replays per scoring instance
    order_fn: object = None                                              # arm A's order function (None: the real one)
    result_cls: object = IncidentResult                                  # result record class
    cpu_clock: object = zero_clock                                       # deterministic by default
    quiet: bool = True                                                   # kept for symmetry with run_e4; these runs print nothing

    @property
    def sen(self) -> Path:                                               # no arguments -> the output folder of this module
        """<out_dir>/sensitivity."""
        return Path(self.out_dir) / "sensitivity"                        # all outputs live here

    def run(self, tag: str, taus, reading: str = "R2", units: bool = False, overrides: dict | None = None, factors: dict | None = None) -> list:  # name of the run, options -> result rows
        """Replay every arm at every tau with the given cost-model options; the incident and step files go to sensitivity/raw/<tag>/."""
        incidents = scoring_incidents(self.bank_dir, self.n_per_instance)  # the scoring incidents
        if not incidents:                                                # nothing to replay
            raise SystemExit(f"no visible scoring instances in the bank {self.bank_dir}")  # say so
        leaks = find_leaks(self.bank_dir, self.tables_path, self.matrix_csv, incidents)  # refuse to run on contaminated data
        if leaks:                                                        # tuning data reached the scoring side or the other way round
            raise SystemExit("refusing to run, leakage found:\n  " + "\n  ".join(leaks))  # stop
        model = PerturbedCostModel(self.constants_path, self.tables_path, self.calibration_path, reading=reading,  # costs
                                   use_effort_units=units, overrides=overrides, factors=factors)  # with this run's options
        data = load_replay_data(self.bank_dir, self.matrix_csv)          # load the bank and the matrix once

        def make_env(inc: dict) -> ReplayEnv:                            # incident dict -> fresh ReplayEnv
            """A fresh replay of one incident."""
            return ReplayEnv(None, None, model.calibration, inc["instance_id"], inc["seed"], data=data)  # recorded world

        raw = self.sen / "raw" / tag                                     # never <out_dir>/incidents_replay.csv
        raw.mkdir(parents=True, exist_ok=True)                           # make the folder
        return run_batch(arm_factory(list(self.arms), model, self.bank_dir, self.order_fn), list(taus), incidents, make_env, model, "replay",  # run
                         raw, result_cls=self.result_cls, cpu_clock=self.cpu_clock)  # and write

    def means(self, rows, tau: str | None = None) -> dict:               # result rows, optional tau -> {arm: mean cost}
        """Mean cost per arm, over the rows of one tau when given."""
        return mean_cost_by_arm([r for r in rows if tau is None or r.tau == tau])  # filter, then average

    def write(self, name: str, fields: list, rows: list[dict]) -> list[dict]:  # file name, columns, rows -> the rows
        """Write one CSV file under sensitivity/ and hand the rows back."""
        self.sen.mkdir(parents=True, exist_ok=True)                      # make the folder
        with open(self.sen / name, "w", newline="", encoding="utf-8") as f:  # the file
            writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")  # one column per field
            writer.writeheader()                                         # column names
            writer.writerows(rows)                                       # the rows
        return rows                                                      # for the caller and the tests


def check_tau(tau: str) -> str:                                          # threshold name -> the same name, or an error
    """A threshold is 'schedule' or a number in (0, 1]."""
    if tau != "schedule":                                                # numbers must be valid probabilities
        try:                                                             # float() raises for text
            value = float(tau)                                           # the number
        except ValueError:                                               # not a number
            raise ValueError(f"tau must be 'schedule' or a number in (0, 1], got {tau!r}") from None  # clear message
        if not 0.0 < value <= 1.0:                                       # outside (0, 1]
            raise ValueError(f"tau must be in (0, 1], got {tau!r}")      # clear message
    return tau                                                           # fine


# ------------------------------------------------------------------------------------------------ the seven analyses

def one_at_a_time(only=None, **common) -> list[dict]:                    # optional constants to sweep, common settings -> rows
    """Item 1: every constant low and high, one at a time; does the ranking of the arms change against the baseline?"""
    s = Setup(**common)                                                  # settings
    check_tau(s.tau)                                                     # stop early on a bad threshold
    plan = sweep_plan(s.constants_path)                                  # (key, value) runs
    if only is not None:                                                 # a subset was asked for
        unknown = sorted(set(only) - {key for key, _ in plan})           # names the file does not know
        if unknown:                                                      # a typo must not run silently
            raise ValueError(f"unknown constants {unknown}; known: {sorted({key for key, _ in plan})}")  # name them
        plan = [(key, value) for key, value in plan if key in only]      # keep the asked ones
    rows = []                                                            # output rows

    def add(constant: str, value, means: dict, base_rank: dict) -> None:  # run name, value, mean costs, ranking to compare with -> adds rows
        """One row per arm for one run."""
        ranks = rank_arms(means)                                         # this run's ranking
        for arm in s.arms:                                               # every arm
            rows.append({"constant": constant, "value": value, "arm": arm, "mean_cost": means.get(arm, math.nan),  # cost
                         "rank": ranks.get(arm, ""), "ranking_changed": ranks != base_rank})  # rank and flag

    base = s.means(s.run("baseline", [s.tau]))                           # unmodified constants
    base_rank = rank_arms(base)                                          # baseline ranking
    add("baseline", "", base, base_rank)                                 # the baseline rows
    if any(key == PRICE_KEY for key, _ in plan):                         # the price only acts under reading R3, so it needs its own baseline
        base_r3 = s.means(s.run("baseline_R3", [s.tau], reading="R3"))   # R3 with the frozen price
        add("baseline_R3", "", base_r3, rank_arms(base_r3))              # shown so the price runs can be read
    for key, value in plan:                                              # every swept value
        r3 = key == PRICE_KEY                                            # the price is swept under R3
        means = s.means(s.run(f"oat_{key}_{value}", [s.tau], reading="R3" if r3 else "R2", overrides={key: value}))  # run
        add(key, value, means, rank_arms(base_r3) if r3 else base_rank)  # compare with the matching baseline
    return s.write("one_at_a_time.csv", ["constant", "value", "arm", "mean_cost", "rank", "ranking_changed"], rows)  # file


def reading_r2_vs_r3(**common) -> list[dict]:                            # common settings -> one row per arm
    """Item 2: the whole run again with reading effort R3 (token price) instead of R2 (published reading times)."""
    s = Setup(**common)                                                  # settings
    check_tau(s.tau)                                                     # stop early on a bad threshold
    r2 = s.means(s.run("reading_R2", [s.tau], reading="R2"))             # reading variant R2
    r3 = s.means(s.run("reading_R3", [s.tau], reading="R3"))             # reading variant R3
    k2, k3 = rank_arms(r2), rank_arms(r3)                                # rankings
    rows = [{"arm": arm, "mean_cost_R2": r2.get(arm, math.nan), "mean_cost_R3": r3.get(arm, math.nan),  # costs
             "rank_R2": k2.get(arm, ""), "rank_R3": k3.get(arm, "")} for arm in s.arms]  # ranks
    return s.write("reading_r2_vs_r3.csv", ["arm", "mean_cost_R2", "mean_cost_R3", "rank_R2", "rank_R3"], rows)  # file


def decision_fragility(**common) -> list[dict]:                          # common settings -> one row per test decision
    """Item 3: how much dearer the chosen test must get before the runner-up wins, for every test decision of a baseline run."""
    s = Setup(**common)                                                  # settings
    check_tau(s.tau)                                                     # stop early on a bad threshold
    s.run("baseline", [s.tau])                                           # writes the step logs
    steps_dir = s.sen / "raw" / "baseline" / "raw" / "steps" / "replay"  # where run_batch put them
    rows = []                                                            # one dict per decision
    for arm in s.arms:                                                   # each arm's log
        steps = []                                                       # its StepRecords
        for line in (steps_dir / f"{arm}.jsonl").read_text(encoding="utf-8").splitlines():  # one step per line
            record = json.loads(line)                                    # the fields
            steps.append(StepRecord(**{**record, "belief": tuple(record["belief"])}))  # the belief is stored as a list
        rows += fragility_rows(steps)                                    # its test decisions
    s.write("decision_fragility.csv", ["incident_id", "arm", "step", "name", "runner_up", "ratio_best", "ratio_runner_up", "fragility"], rows)  # per decision
    s.write("decision_fragility_summary.csv", ["arm", "n", "q10", "q25", "q50", "q75", "q90"], fragility_summary(rows))  # per arm
    return rows                                                          # the decisions


def cost_perturbation(n_draws: int = 200, sigma: float = 0.5, seed: int = 0, **common) -> list[dict]:  # draws, spread, seed, common settings -> rows
    """Item 4: n_draws runs in which every tool's cost is multiplied by its own log-normal factor; how often does the ranking survive?"""
    s = Setup(**common)                                                  # settings
    check_tau(s.tau)                                                     # stop early on a bad threshold
    base_rank = rank_arms(s.means(s.run("baseline", [s.tau])))           # ranking with the true costs
    tools = CostModel(s.constants_path, s.tables_path, s.calibration_path).tools  # the tools of the tables
    rows, draw_ranks = [], []                                            # output rows, ranking of each draw
    for draw in range(n_draws):                                          # numbered from 0
        factors = perturbation_factors(tools, sigma, seed * 1_000_003 + draw)  # a different draw for every (seed, draw)
        means = s.means(s.run(f"draw_{draw:03d}", [s.tau], factors=factors))  # rerun with the dearer and cheaper tools
        ranks = rank_arms(means)                                         # ranking of this draw
        draw_ranks.append(ranks)                                         # for the summary
        rows += [{"draw": draw, "arm": arm, "mean_cost": means.get(arm, math.nan), "rank": ranks.get(arm, "")} for arm in s.arms]  # one row per arm
    s.write("cost_perturbation.csv", ["draw", "arm", "mean_cost", "rank"], rows)  # per draw
    summary = {"n_draws": n_draws, **perturbation_summary(draw_ranks, base_rank)}  # one summary row
    s.write("cost_perturbation_summary.csv", ["n_draws", "share_ranking_survives", "share_best_stays_best"], [summary])  # file
    return rows                                                          # per draw and arm


def tau_schedule_vs_fixed(fixed_taus=("0.7", "0.8", "0.9", "0.95"), **common) -> list[dict]:  # fixed thresholds, common settings -> rows
    """Item 5: the cost-dependent threshold ('schedule') against each fixed threshold, per arm."""
    s = Setup(**common)                                                  # settings (its tau is not used here)
    taus = ["schedule"] + [check_tau(t) for t in fixed_taus if t != "schedule"]  # schedule first, then the fixed ones
    check_tau("schedule")                                                # (always valid)
    rows_run = s.run("tau", taus)                                        # one run with all thresholds
    rows = []                                                            # output rows
    for arm in s.arms:                                                   # each arm
        by_tau = {t: s.means([r for r in rows_run if r.arm == arm], t).get(arm, math.nan) for t in taus}  # threshold -> mean cost of this arm
        ranks = rank_arms(by_tau)                                        # which threshold is cheapest for this arm
        rows += [{"arm": arm, "tau": t, "mean_cost": by_tau[t], "rank_of_tau": ranks[t]} for t in taus]  # one row per threshold
    return s.write("tau_schedule_vs_fixed.csv", ["arm", "tau", "mean_cost", "rank_of_tau"], rows)  # file


def units_vs_measured(**common) -> list[dict]:                           # common settings -> one row per arm
    """Item 6: agents choosing with the work plan's 1-5 effort units against agents choosing with measured seconds; scored in seconds both times."""
    s = Setup(**common)                                                  # settings
    check_tau(s.tau)                                                     # stop early on a bad threshold
    measured = s.means(s.run("measured", [s.tau]))                       # plan with measured costs
    units = s.means(s.run("units", [s.tau], units=True))                 # plan with effort units
    km, ku = rank_arms(measured), rank_arms(units)                       # rankings
    rows = [{"arm": arm, "mean_cost_measured": measured.get(arm, math.nan), "mean_cost_units": units.get(arm, math.nan),  # costs
             "difference": units.get(arm, math.nan) - measured.get(arm, math.nan),  # units minus measured
             "rank_measured": km.get(arm, ""), "rank_units": ku.get(arm, "")} for arm in s.arms]  # ranks
    return s.write("units_vs_measured.csv", ["arm", "mean_cost_measured", "mean_cost_units", "difference", "rank_measured", "rank_units"], rows)  # file


def reading_scale(scales=(0, 0.25, 0.5, 1, 2, 4, 8), n_boot: int = 2000, boot_seed: int = 20261014, **common) -> list[dict]:  # scales, bootstrap settings, common settings -> rows
    """Item 7: the three reading constants a, b_vs and b_hh multiplied together by each scale; every arm replays at the common tau and is compared with the cheapest arm."""
    import pandas as pd                                                  # the bootstrap helper works on a table
    from analysis.stats import paired_diff                               # paired mean difference with bootstrap interval
    scales = tuple(scales)                                               # a fixed list
    if not scales:                                                       # nothing to scale
        raise ValueError("scales must not be empty")                     # clear message
    if any(m < 0 for m in scales):                                       # a negative reading time makes no sense
        raise ValueError(f"scales must not be negative, got {scales}")   # clear message
    s = Setup(**common)                                                  # settings
    check_tau(s.tau)                                                     # stop early on a bad threshold
    with open(s.constants_path, encoding="utf-8") as f:                  # the frozen constants
        constants = json.load(f)["constants"]                            # name -> description block
    base = {name: constants[name]["value"] for name in READING_CONSTANTS}  # the unscaled values
    rows = []                                                            # output rows
    for m in scales:                                                     # each scale
        tag = f"reading_x{m}"                                            # run name and raw folder
        result = s.run(tag, [s.tau], overrides={name: value * m for name, value in base.items()})  # agents replan under the scaled constants
        means = s.means(result)                                          # mean cost per arm
        ranks = rank_arms(means)                                         # competition ranks
        if not means:                                                    # no arm has a usable cost
            continue                                                     # nothing to compare
        best = min(means, key=lambda arm: (means[arm], list(s.arms).index(arm) if arm in s.arms else len(s.arms)))  # cheapest arm, ties by the order of the arms
        incident_file = next((s.sen / "raw" / tag).rglob("incidents_replay.csv"))  # the incident file this run wrote
        table = pd.read_csv(incident_file, dtype={"tau": str})           # read it back with text thresholds
        for arm in s.arms:                                               # every arm
            if arm == best:                                              # the best arm against itself
                pairs = paired_diff(table, arm, best, s.tau, n_boot=n_boot, seed=boot_seed)["n_pairs"]  # number of incidents it has
                diff, lo, hi = 0.0, 0.0, 0.0                             # exactly zero
            else:                                                        # any other arm
                d = paired_diff(table, arm, best, s.tau, n_boot=n_boot, seed=boot_seed)  # arm minus best, paired by incident
                diff, lo, hi, pairs = d["mean_diff"], d["lo"], d["hi"], d["n_pairs"]  # mean, interval, number of pairs
            rows.append({"scale": m, "arm": arm, "mean_cost": means.get(arm, math.nan), "rank": ranks.get(arm, ""), "best_arm": best,  # cost, rank, cheapest arm
                         "diff_vs_best": diff, "diff_lo": lo, "diff_hi": hi, "n_pairs": pairs})  # comparison with the cheapest arm
    return s.write("reading_scale.csv", ["scale", "arm", "mean_cost", "rank", "best_arm", "diff_vs_best", "diff_lo", "diff_hi", "n_pairs"], rows)  # file


# ------------------------------------------------------------------------------------------------ command line

def parse_items(text: str) -> list[int]:                                 # "1,2,7" -> [1, 2, 7]
    """Item numbers 1 to 7, in the order given, without repeats."""
    try:                                                                 # int() raises for text
        items = [int(x) for x in text.split(",")]                        # the numbers
    except ValueError:                                                   # not numbers
        raise ValueError(f"--items must be numbers from 1 to 7 separated by commas, got {text!r}") from None  # clear message
    if any(i not in ITEM_NAMES for i in items):                          # outside 1..7
        raise ValueError(f"--items must be between 1 and 7, got {text!r}")  # clear message
    return list(dict.fromkeys(items))                                    # no repeats


def main(argv: list[str] | None = None) -> int:                          # optional argument list -> exit code
    """Command line for E6; the inputs default to the standard result paths."""
    ap = argparse.ArgumentParser(description=__doc__)                    # option parser
    ap.add_argument("--items", default="1,2,3,4,5,6,7", help="analyses to run: 1 one-at-a-time, 2 R2 vs R3, 3 decision fragility, 4 cost perturbation, 5 tau schedule vs fixed, 6 units vs measured, 7 reading scale")  # which
    ap.add_argument("--tau", default="0.9", help="threshold of items 1-4, 6 and 7 (a number, or 'schedule')")  # baseline tau
    ap.add_argument("--n", type=int, default=20, help="replays per scoring instance (DESIGN 8: 20)")  # incidents per instance
    ap.add_argument("--arms", default=",".join(ARM_NAMES), help="comma-separated arms (A,B,E,Ex0.5,Ex2,Ex3)")  # which arms
    ap.add_argument("--draws", type=int, default=200, help="draws of item 4")  # perturbation draws
    ap.add_argument("--bank", default="results/bank", help="E1 bank folder")  # input
    ap.add_argument("--matrix", default="results/repair_matrix.csv", help="E2 repair matrix")  # input
    ap.add_argument("--tables", default="results/tables_v1.json", help="likelihood tables built from tuning runs")  # input
    ap.add_argument("--calibration", default="results/calibration_v1.json", help="output of cost.calibrate")  # input
    ap.add_argument("--constants", default="cost/constants_v1.1.json", help="frozen constants")  # input
    ap.add_argument("--out-dir", default="results", help="results folder; outputs go to <out-dir>/sensitivity/")  # output
    ap.add_argument("--real-clock", action="store_true", help="count real CPU time as the agent's cost (results then differ slightly from run to run)")  # default is deterministic
    args = ap.parse_args(argv)                                           # parse the command line
    arms = tuple(args.arms.split(","))                                   # arm names
    try:                                                                 # check every option before anything is run or written
        items = parse_items(args.items)                                  # which analyses
        check_tau(args.tau)                                              # threshold
        unknown = [a for a in arms if a not in ARM_NAMES]                # arms that cannot run without an API
        if unknown:                                                      # say which
            raise ValueError(f"unknown arms {unknown}; available: {list(ARM_NAMES)}")  # clear message
        if args.n < 1 or args.draws < 0:                                 # counts must make sense
            raise ValueError("--n must be at least 1 and --draws at least 0")  # clear message
        for flag, path in (("--bank", args.bank), ("--matrix", args.matrix), ("--tables", args.tables), ("--calibration", args.calibration), ("--constants", args.constants)):  # inputs
            if not Path(path).exists():                                  # missing file or folder
                raise ValueError(f"{flag} {path} does not exist")        # clear message
    except ValueError as err:                                            # report plainly, without a traceback
        print(f"error: {err}", file=sys.stderr)                          # message
        return 2                                                         # failure
    common = dict(bank_dir=args.bank, matrix_csv=args.matrix, tables_path=args.tables, calibration_path=args.calibration,  # shared settings
                  constants_path=args.constants, out_dir=args.out_dir, arms=arms, tau=args.tau, n_per_instance=args.n)  # shared settings
    if args.real_clock:                                                  # the user wants real CPU time
        import time                                                      # only needed here
        common["cpu_clock"] = time.process_time                          # replaces the deterministic clock
    try:                                                                 # the runs themselves
        for item in items:                                               # in the order asked
            function = globals()[ITEM_NAMES[item]]                       # item number -> function
            extra = {"n_draws": args.draws} if item == 4 else {}         # only item 4 has draws
            rows = function(**common, **extra)                           # run and write
            print(f"item {item} {ITEM_NAMES[item]}: {len(rows)} rows -> {Path(args.out_dir) / 'sensitivity'}")  # progress line
    except (ValueError, KeyError, RuntimeError, FileNotFoundError, SystemExit) as err:  # a clean message, not a traceback
        print(f"error: {err}", file=sys.stderr)                          # message
        return 1                                                         # failure
    return 0                                                             # success


if __name__ == "__main__":                                  # run as: uv run python -m experiments.e6_sensitivity
    sys.exit(main())                                        # exit code
