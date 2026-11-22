"""Build the tables of the results-only report (report/results_only.tex) from the result files.

Usage: .venv/bin/python report/make_results_tables.py [--results results] [--out report/tables] [--tau 0.9]
Statistics are read from the files written by `python -m analysis` and by the sensitivity scripts; nothing is re-estimated here.
Three tables hold plain means and counts of incident rows that no analysis file carries: the live incidents per arm, the two
vendor-model samples, and arm E on the same seeds as those samples.
"""
from __future__ import annotations                                       # type hints may use newer syntax
import argparse                                                          # command line
import json                                                              # replay_limit.json
import math                                                              # powers of ten
import re                                                                # minus signs and arm names inside sentences
import sys                                                               # import path
from pathlib import Path                                                 # paths
import pandas as pd                                                      # reads the CSV files

sys.path.insert(0, str(Path(__file__).resolve().parent))                 # make_tables.py sits next to this file
sys.path.insert(1, str(Path(__file__).resolve().parent.parent))          # the repository root, for the analysis package
from analysis import figures                                             # noqa: E402  the project's own figure functions
from make_tables import arm_label, arm_table, calibration_table, num, p_text, pct, wrap  # noqa: E402  the formatting of the other report tables

REGISTERED = ("A", "B", "E", "Ex0.5", "Ex2", "Ex3")                      # the arms of the registered plan, in the order of the report
MODEL_ARMS = ("E", "C-qwen", "D-logprob", "D-kev")                       # the reference arm, then the exploratory arms on local models
TAUS = ("0.7", "0.8", "0.9", "0.95", "schedule")                         # the thresholds, in the order of the report
BASELINES = {"baseline": "baseline", "baseline_R3": "baseline (R3)"}      # the two reference runs of the one-at-a-time sweep: reading effort R2, then R3
FAULTS = ("dns_service_down", "host_incorrect_dns", "dns_lookup_latency", "netem_random_loss", "link_packet_corruption",  # the nine faults ...
          "ospf_neighbor_missing", "host_incorrect_gateway", "link_capacity_bottleneck", "incast_traffic_network_limitation")  # ... in the order of DESIGN 3.3


def tex(text: str) -> str:                                               # plain text -> LaTeX-safe text
    """Escape the two characters of our data that LaTeX reads as commands."""
    return str(text).replace("_", r"\_").replace("%", r"\%")             # underscore (subscript) and percent (comment)


def only(df: pd.DataFrame, arms: tuple[str, ...] = REGISTERED) -> pd.DataFrame:  # any table with an arm column, arms wanted -> those rows, in that order
    """Keep the rows of `arms` and sort them in the order of `arms`; rows of one arm keep their own order."""
    order = {arm: i for i, arm in enumerate(arms)}                       # position of each arm
    kept = df[df["arm"].isin(order)].copy()                              # the other arms are dropped
    kept["_order"] = kept["arm"].map(order)                              # sort key
    return kept.sort_values("_order", kind="stable").drop(columns="_order")  # stable: thresholds stay as written


def at(df: pd.DataFrame, tau: str) -> pd.DataFrame:                      # table with a tau column, threshold -> its rows
    """Rows of one threshold; an unknown threshold is an error, not an empty table."""
    rows = df[df["tau"].astype(str) == str(tau)]                         # thresholds are compared as text ("schedule" is one of them)
    if rows.empty:                                                       # nothing was run at this threshold
        raise ValueError(f"no rows at tau {tau}")                        # say which one
    return rows                                                          # the rows asked for


def tau_label(tau: str) -> str:                                          # threshold as stored -> column title
    """0.9 becomes tau = 0.9; the cost-dependent schedule keeps its name."""
    return r"$\tau$ schedule" if tau == "schedule" else rf"$\tau = {tau}$"  # math mode for the Greek letter


def cell(value, digits: int = 1) -> str:                                 # number or missing -> table cell
    """Fixed decimals; a missing value becomes a dash."""
    return "--" if pd.isna(value) else f"{value:.{digits}f}"             # never print "nan"


def cost_by_tau(summary: pd.DataFrame, taus: tuple[str, ...] = TAUS) -> str:  # arm_summary.csv, thresholds -> LaTeX
    """Mean incident cost: one row per registered arm, one column per threshold."""
    rows = only(summary)                                                 # registered arms, report order
    body = []                                                            # table body
    for arm in dict.fromkeys(rows["arm"]):                               # each arm once, order kept
        mine = rows[rows["arm"] == arm]                                  # its rows, one per threshold
        costs = [mine[mine["tau"].astype(str) == tau]["cost_mean"] for tau in taus]  # the mean at each threshold (empty when not run)
        body.append([arm_label(arm)] + [cell(c.iloc[0]) if len(c) else "--" for c in costs])  # arm, then one cell per threshold
    return wrap("l" + "r" * len(taus), ["Arm"] + [tau_label(t) for t in taus], body)  # one column per threshold


def components(summary: pd.DataFrame, tau: str) -> str:                  # arm_summary.csv, threshold -> LaTeX
    """Mean incident cost split into its six terms, then the total."""
    terms = ["cost_tests_s", "cost_repairs_s", "cost_damage_s", "cost_agent_s", "cost_escalation_s", "cost_outage_s", "cost_mean"]  # the six terms of DESIGN 6.1 and their sum
    body = [[arm_label(r["arm"])] + [cell(r[t]) for t in terms] for _, r in at(only(summary), tau).iterrows()]  # one row per arm
    return wrap("lrrrrrrr", ["Arm", "Tests", "Repairs", "Clean-up", "Agent", "Escalation", "Outage", "Total"], body)  # eight columns


def comparisons(planned: pd.DataFrame, clustered: pd.DataFrame) -> str:  # planned_comparisons.csv, clustered_comparisons.csv -> LaTeX
    """One row per planned comparison: replay-level difference and interval, instance-level interval, counts and adjusted p."""
    by_name = {r["name"]: r for _, r in clustered.iterrows()}            # instance-level row of each comparison
    body = []                                                            # table body
    for _, r in planned.iterrows():                                      # one comparison per row
        x, y = r["name"].split(" vs ")                                   # "E vs A" -> E, A
        k = by_name.get(r["name"])                                       # its instance-level row, if the analysis wrote one
        inst = ["--", "--", "--"] if k is None else [f"[{num(k['lo'])}, {num(k['hi'])}]", f"{int(k['n_favour_x'])} / {int(k['n_favour_y'])} / {int(k['n_ties'])}", p_text(k["p_holm"])]  # interval, counts, p
        body.append([f"{arm_label(x)} $-$ {arm_label(y)}", f"{num(r['mean_diff'])} [{num(r['lo'])}, {num(r['hi'])}]"] + inst)  # name, difference, instance columns
    header = ["Comparison", "Difference (s) [95\\% CI, replays]", "[95\\% CI, instances]", "Lower / higher / tied", "$p$ (Holm)"]  # column titles
    return wrap("lllll", header, body)                                   # five columns


def promise(h1: pd.DataFrame) -> str:                                    # h1_promise.csv -> LaTeX
    """Wrong repairs against the promise 1 - tau: one row per registered arm and fixed threshold."""
    rows = only(h1).copy()                                               # registered arms, report order
    rows["_tau"] = rows["tau"].astype(str).map({t: i for i, t in enumerate(TAUS)})  # position of the threshold
    rows = rows.sort_values("_tau", kind="stable").sort_values("arm", key=lambda s: s.map({a: i for i, a in enumerate(REGISTERED)}), kind="stable")  # by arm, then by threshold
    body = [[arm_label(r["arm"]), str(r["tau"]), str(int(r["n_repairs"])), str(int(r["n_wrong"])), cell(100 * r["rate"]),  # arm, threshold, repairs, wrong ones, rate in percent
             f"[{100 * r['lo']:.1f}, {100 * r['hi']:.1f}]", f"{100 * r['promise']:.0f}", str(r["status"])] for _, r in rows.iterrows()]  # Wilson interval, promise, status
    header = ["Arm", r"$\tau$", "Repairs", "Wrong", r"Rate (\%)", r"95\% Wilson interval (\%)", r"Promise $1-\tau$ (\%)", "Status"]  # column titles
    return wrap("llrrrlrl", header, body)                                # eight columns


def fault_cell(fault: str) -> str:                                       # fault identifier -> table cell
    """The identifier as it is written in the code, in typewriter."""
    return r"\texttt{" + tex(fault) + "}"                                # underscores escaped


def fault_order(faults) -> list[str]:                                    # fault identifiers found in a file -> the same, in report order
    """The order of DESIGN 3.3; a fault that is not in that list goes last."""
    found = list(dict.fromkeys(faults))                                  # each fault once
    return [f for f in FAULTS if f in found] + sorted(f for f in found if f not in FAULTS)  # known ones first


def per_fault(pf: pd.DataFrame, tau: str) -> str:                        # per_fault_summary.csv, threshold -> LaTeX
    """Mean incident cost: one row per fault, one column per registered arm."""
    rows = at(only(pf), tau)                                             # registered arms at this threshold
    arms = list(dict.fromkeys(rows["arm"]))                              # the arms present, report order
    wide = rows.pivot(index="fault_id", columns="arm", values="cost_mean")  # faults down, arms across
    body = [[fault_cell(f)] + [cell(wide.loc[f, a]) for a in arms] for f in fault_order(wide.index)]  # one row per fault
    return wrap("l" + "r" * len(arms), ["Fault"] + [arm_label(a) for a in arms], body)  # one column per arm


def live_per_fault(rvl: pd.DataFrame) -> str:                            # replay_vs_live.csv -> LaTeX
    """Live mean next to the replay mean, per fault and arm."""
    arms = [a for a in REGISTERED if a in set(rvl["arm"])]               # the arms that ran live, report order
    live = rvl.pivot(index="fault_id", columns="arm", values="live_mean")  # live means: faults down, arms across
    replay = rvl.pivot(index="fault_id", columns="arm", values="replay_mean")  # replay means, same shape
    body = [[fault_cell(f)] + [c for a in arms for c in (cell(live.loc[f, a]), cell(replay.loc[f, a]))] for f in fault_order(live.index)]  # live then replay, per arm
    header = ["Fault"] + [h for a in arms for h in (f"{arm_label(a)} live", f"{arm_label(a)} replay")]  # two columns per arm
    return wrap("l" + "rr" * len(arms), header, body)                    # seven columns for three arms


def live_overall(live: pd.DataFrame, summary: pd.DataFrame, tau: str) -> str:  # incidents_live.csv, arm_summary.csv, threshold -> LaTeX
    """Per arm: plain means and counts over its live incidents, next to the replay means of the analysis."""
    replay = at(summary, tau).set_index("arm")                           # replay row of each arm at this threshold
    body = []                                                            # table body
    for arm in [a for a in REGISTERED if a in set(live["arm"])]:         # the arms that ran live, report order
        mine = live[live["arm"] == arm]                                  # its live incidents
        body.append([arm_label(arm), str(len(mine)), cell(mine["cost_total_s"].mean()), cell(mine["n_tests"].mean(), 2), cell(mine["t_restore_s"].mean()),  # n, cost, tests, time to restore
                     str(int(mine["restored"].sum())), cell(replay.loc[arm, "cost_mean"]), cell(replay.loc[arm, "tests_mean"], 2)])  # restored, then the two replay means
    lines = [r"\begin{tabular}{lrrrrrrr}", r"\toprule", r" & \multicolumn{5}{c}{Live} & \multicolumn{2}{c}{Replay} \\", r"\cmidrule(lr){2-6} \cmidrule(lr){7-8}",  # opening, group titles
             r"Arm & Incidents & Cost (s) & Tests & Time to restore (s) & Restored & Cost (s) & Tests \\", r"\midrule"]  # column titles
    lines += [" & ".join(cells) + r" \\" for cells in body] + [r"\bottomrule", r"\end{tabular}"]  # rows and closing
    return "\n".join(lines) + "\n"                                       # the file content


def value_text(value: float) -> str:                                     # value of a swept constant -> short text
    """1e8 becomes 10^8; other values lose their trailing zeros."""
    if value >= 1e6 and math.isclose(value, 10 ** round(math.log10(value))):  # a large power of ten
        return rf"$10^{{{round(math.log10(value))}}}$"                   # written as a power
    return f"{value:g}"                                                  # 1800.0 -> 1800, 0.042 -> 0.042


def one_at_a_time(oat: pd.DataFrame, arms: tuple[str, ...] = REGISTERED) -> str:  # one_at_a_time.csv -> LaTeX
    """One row per run (one constant moved to one value): mean cost of each arm, rank of arm E, whether the order of the arms changed."""
    present = [a for a in arms if a in set(oat["arm"])]                  # the arms in the file, report order
    body = []                                                            # table body
    for _, run in oat[["constant", "value"]].drop_duplicates().iterrows():  # each run once, in the order of the file
        same_value = oat["value"].isna() if pd.isna(run["value"]) else oat["value"] == run["value"]  # a baseline run has no value
        rows = oat[(oat["constant"] == run["constant"]) & same_value].set_index("arm")  # the rows of this run, one per arm
        name = BASELINES.get(run["constant"]) or r"\texttt{" + tex(run["constant"]) + "}"  # a baseline by its name for readers, a constant in typewriter
        body.append([name, "--" if pd.isna(run["value"]) else value_text(run["value"])] + [cell(rows.loc[a, "mean_cost"]) for a in present]  # run, value, one cost per arm
                    + [str(int(rows.loc["E", "rank"])), "yes" if bool(rows["ranking_changed"].any()) else "no"])  # rank of E, order changed
    header = ["Constant", "Value"] + [arm_label(a) for a in present] + ["Rank of E", "Order changed"]  # column titles
    return wrap("ll" + "r" * len(present) + "rl", header, body)          # one cost column per arm


def reading_and_units(r2r3: pd.DataFrame, units: pd.DataFrame) -> str:   # reading_r2_vs_r3.csv, units_vs_measured.csv -> LaTeX
    """Per arm: mean cost and rank with reading effort R2, with R3, and when planning in effort units."""
    u = units.set_index("arm")                                           # effort-unit row of each arm
    body = [[arm_label(r["arm"]), cell(r["mean_cost_R2"]), str(int(r["rank_R2"])), cell(r["mean_cost_R3"]), str(int(r["rank_R3"])),  # arm, R2 cost and rank, R3 cost and rank
             cell(u.loc[r["arm"], "mean_cost_units"]), str(int(u.loc[r["arm"], "rank_units"]))] for _, r in only(r2r3).iterrows()]  # effort-unit cost and rank
    header = ["Arm", "R2 (s)", "Rank", "R3 (s)", "Rank", "Effort units (s)", "Rank"]  # column titles
    return wrap("lrrrrrr", header, body)                                 # seven columns


def reading_scale(scale: pd.DataFrame) -> str:                           # reading_scale.csv -> LaTeX
    """Mean cost per arm when the three reading constants are multiplied together: one row per factor."""
    arms = [a for a in REGISTERED if a in set(scale["arm"])]             # the arms in the file, report order
    wide = scale.pivot(index="scale", columns="arm", values="mean_cost")  # factors down, arms across
    best = scale.drop_duplicates("scale").set_index("scale")["best_arm"]  # cheapest arm at each factor
    body = [[rf"$\times${s:g}"] + [cell(wide.loc[s, a]) for a in arms] + [arm_label(best.loc[s])] for s in sorted(wide.index)]  # smallest factor first
    return wrap("l" + "r" * len(arms) + "l", ["Factor"] + [arm_label(a) for a in arms] + ["Cheapest"], body)  # one cost column per arm


def fragility(frag: pd.DataFrame) -> str:                                # decision_fragility_summary.csv -> LaTeX
    """Per arm: number of logged decisions and five quantiles of the relative cost change that flips the chosen test."""
    body = [[arm_label(r["arm"]), str(int(r["n"]))] + [cell(r[q], 2) for q in ("q10", "q25", "q50", "q75", "q90")] for _, r in only(frag).iterrows()]  # one row per arm
    return wrap("lrrrrrr", ["Arm", "Decisions", "10\\%", "25\\%", "Median", "75\\%", "90\\%"], body)  # seven columns


def perturbation(pert: pd.DataFrame) -> str:                             # cost_perturbation_summary.csv -> LaTeX
    """The one summary line of the random perturbation of every test cost."""
    r = pert.iloc[0]                                                     # the file has one line
    body = [[str(int(r["n_draws"])), pct(r["share_best_stays_best"]), pct(r["share_ranking_survives"])]]  # draws, two shares
    return wrap("rrr", ["Draws", "Cheapest arm unchanged", "Order of the six arms unchanged"], body)  # three columns


def model_arms(summary: pd.DataFrame, cal: pd.DataFrame, tau: str, arms: tuple[str, ...] = MODEL_ARMS) -> str:  # arm_summary.csv, calibration.csv, threshold, arms -> LaTeX
    """The exploratory arms next to arm E: cost with its interval, tests, safety, outcome rates and calibration error."""
    ece = cal.set_index("arm")["ece"]                                    # calibration error of each arm that took a repair decision
    body = []                                                            # table body
    for _, r in at(only(summary, arms), tau).iterrows():                 # one row per arm
        body.append([arm_label(r["arm"]), f"{r['cost_mean']:.1f} [{r['cost_lo']:.1f}, {r['cost_hi']:.1f}]", cell(r["tests_mean"], 2), cell(r["wrong_per_100_repairs"]),  # arm, cost, tests, wrong repairs
                     pct(r["first_repair_correct_rate"]), pct(r["escalation_rate"]), pct(r["restored_rate"]), cell(ece.get(r["arm"]), 3)])  # three rates, calibration error
    header = ["Arm", "Cost (s) [95\\% CI]", "Tests", "Wrong / 100", "First correct", "Escalated", "Restored", "ECE"]  # column titles
    return wrap("llrrrrrr", header, body)                                # eight columns


def sample(incidents: pd.DataFrame) -> pd.DataFrame:                     # incident rows of one arm -> one line per threshold
    """Plain means and counts per threshold: incidents, mean cost, mean tests, wrong repairs, repairs, escalations."""
    by_tau = incidents.assign(tau=incidents["tau"].astype(str)).groupby("tau", sort=False)  # thresholds as text
    return by_tau.agg(n=("cost_total_s", "size"), cost=("cost_total_s", "mean"), tests=("n_tests", "mean"), wrong=("n_wrong_repairs", "sum"),  # incidents, two means, wrong repairs
                      repairs=("n_repairs", "sum"), escalated=("escalated", "sum")).reset_index()  # repairs, escalations


def vendor(samples: dict[str, pd.DataFrame]) -> str:                     # model name -> its sample() lines -> LaTeX
    """One row per threshold; for each model: mean cost, mean tests, wrong repairs out of repairs, escalated incidents."""
    taus = sorted({t for s in samples.values() for t in s["tau"]}, key=float)  # every threshold any model ran, increasing
    body = []                                                            # table body
    for tau in taus:                                                     # one row per threshold
        cells = [tau]                                                    # first column
        for s in samples.values():                                       # one group of four columns per model
            hit = s[s["tau"] == tau]                                     # its line at this threshold
            cells += ["--"] * 4 if hit.empty else [cell(hit["cost"].iloc[0]), cell(hit["tests"].iloc[0]), f"{int(hit['wrong'].iloc[0])} / {int(hit['repairs'].iloc[0])}", str(int(hit["escalated"].iloc[0]))]  # dashes when not run
        body.append(cells)                                               # the row
    groups = " & ".join([""] + [rf"\multicolumn{{4}}{{c}}{{{name}}}" for name in samples])  # model names over their four columns
    rules = " ".join(rf"\cmidrule(lr){{{2 + 4 * i}-{5 + 4 * i}}}" for i in range(len(samples)))  # a short rule under each name
    lines = [r"\begin{tabular}{l" + "rrrr" * len(samples) + "}", r"\toprule", groups + r" \\", rules,  # opening, group titles
             " & ".join([r"$\tau$"] + ["Cost (s)", "Tests", "Wrong", "Esc."] * len(samples)) + r" \\", r"\midrule"]  # column titles
    lines += [" & ".join(cells) + r" \\" for cells in body] + [r"\bottomrule", r"\end{tabular}"]  # rows and closing
    return "\n".join(lines) + "\n"                                       # the file content


def replay_limit(rl: pd.DataFrame, tau: str) -> str:                     # replay_limit_table.csv, threshold -> LaTeX
    """Per arm: replays with a failed repair, replays that ran a test after it, and the share of the summed cost each group carries."""
    body = [[arm_label(r["arm"]), str(int(r["n"])), f"{int(r['n_failed'])} ({pct(r['share_failed'])})", f"{int(r['n_exposed'])} ({pct(r['share_exposed_of_all'])})",  # arm, replays, failed, exposed
             pct(r["share_cost_exposed"]), pct(r["share_cost_failed"])] for _, r in at(only(rl), tau).iterrows()]  # two cost shares
    header = ["Arm", "Replays", "Failed repair", "Exposed", "Cost share, exposed", "Cost share, failed"]  # column titles
    return wrap("lrrrrr", header, body)                                  # six columns


def replay_kept(bound: dict) -> tuple[str, str]:                         # exclusion_bound of replay_limit.json -> two LaTeX tables
    """Mean cost per arm, then the paired differences, on all seeds and with the exposed seeds dropped."""
    arms = [a for a in REGISTERED if a in bound["mean_cost_full"]]       # the arms in the file, report order
    means = wrap("lrr", ["Arm", f"All {bound['n_seeds_full']} seeds", f"{bound['n_seeds_kept']} seeds kept"],  # column titles carry the counts
                 [[arm_label(a), cell(bound["mean_cost_full"][a]), cell(bound["mean_cost_kept"][a])] for a in arms])  # one row per arm
    def diff(d: dict) -> str:                                            # one paired difference -> text
        return f"{num(d['mean_diff'])} [{num(d['lo'])}, {num(d['hi'])}]"  # mean and interval
    rows = [[" $-$ ".join(arm_label(a) for a in name.split(" vs ")), diff(full), diff(bound["diffs_kept"][name])] for name, full in bound["diffs_full"].items()]  # one row per comparison
    diffs = wrap("lll", ["Comparison", f"All {bound['n_seeds_full']} seeds", f"{bound['n_seeds_kept']} seeds kept"], rows)  # same column titles
    return means, diffs                                                  # the two tables


def sentence(text: str) -> str:                                          # a sentence of the analysis output -> LaTeX
    """Real minus signs, arm names for readers, Greek letters, and nothing LaTeX would misread."""
    text = tex(str(text)).replace("@", " at ").replace(" -- [--, --] s", "")  # escape first, then "E@0.9" -> "E at 0.9"; an empty interval is dropped
    text = re.sub(r"\bEx(?=\d)", r"E$\\times$", text)                    # Ex3 -> E x 3
    text = re.sub(r"(?<![\w.$])-(?=\d)", "$-$", text)                    # a hyphen in front of a number is a minus
    text = re.sub(r"\((\d+) pts\)", lambda m: f"({m.group(1)} point{'' if m.group(1) == '1' else 's'})", text)  # "(1 pts)" -> "(1 point)"
    return text.replace(">=", r"$\geq$").replace("rho", r"$\rho$").replace(" tau", r" $\tau$").replace(" - ", " $-$ ")  # symbols


def hypotheses(hyp: pd.DataFrame) -> str:                                # hypotheses.csv -> LaTeX
    """One row per hypothesis: identifier, statement, verdict of the registered rule, evidence."""
    body = [[r["hypothesis"], sentence(r["statement"]), str(r["verdict"]).split(":")[0], sentence(r["evidence"])] for _, r in hyp.iterrows()]  # "not run: ..." keeps its first words
    return wrap("lXlX", ["ID", "Hypothesis", "Verdict", "Evidence"], body, env="tabularx")  # the two sentences wrap


def registered_figures(summary: pd.DataFrame, per_fault_rows: pd.DataFrame, reliability: pd.DataFrame, tau: str, out: Path) -> list[Path]:  # three analysis tables, threshold, folder -> files written
    """Redraw, with the project's own figure functions, the five figures that also carry the model arms in results/analysis: registered arms only.

    The model arms cost ten to twenty times more, so on a shared axis the six registered arms cannot be read. Nothing is recomputed: the
    functions receive the rows of the analysis tables. The files get the prefix reg_ and go to their own folder.
    """
    rel = {arm: rows for arm, rows in only(reliability).groupby("arm", sort=False)}  # one binned table per registered arm
    made = [figures.cost_by_arm(only(summary), out / "reg_cost_by_arm"),  # mean cost per arm and threshold
            figures.cost_components(only(summary), tau, out / "reg_cost_components"),  # cost terms at the primary threshold
            figures.safety_vs_cost(only(summary), out / "reg_safety_vs_cost"),  # wrong repairs against cost
            figures.per_fault_heatmap(only(per_fault_rows), tau, out / "reg_per_fault_heatmap"),  # cost per arm and fault
            figures.reliability_diagram(rel, out / "reg_reliability_diagram")]  # confidence against accuracy
    return [pdf for pdf, _ in made]                                      # the PDF of each figure


def main(argv: list[str] | None = None) -> int:                          # optional argument list -> exit code
    """Read the result files and write every table of the results-only report, then its registered-arms figures."""
    ap = argparse.ArgumentParser(description="tables of the results-only report")  # command line
    ap.add_argument("--results", default="results", help="results folder (read only)")  # input
    ap.add_argument("--out", default="report/tables", help="folder for the res_*.tex files")  # output
    ap.add_argument("--tau", default="0.9", help="primary threshold")    # the threshold of the single-threshold tables
    ap.add_argument("--figures", default="report/figures", help="folder for the reg_*.pdf figures")  # second output
    args = ap.parse_args(argv)                                           # parse
    res, out = Path(args.results), Path(args.out)                        # input and output folders
    def read(path: str) -> pd.DataFrame:                                 # path under results/ -> table
        return pd.read_csv(res / path, dtype={"tau": str})               # thresholds stay text ("0.9", "schedule")
    summary, cal = read("analysis/tables/arm_summary.csv"), read("analysis/tables/calibration.csv")  # used by several tables
    replay = read("incidents_replay.csv")                                # the registered replay incidents
    sonnet = pd.concat([read("claude_cli/lowtau/incidents_replay.csv"), read("claude_cli/incidents_replay.csv")])  # arm C on the first vendor model, every threshold
    haiku = pd.concat([read("claude_cli_haiku/lowtau/incidents_replay.csv"), read("claude_cli_haiku/incidents_replay.csv")])  # arm C on the second one
    same = replay[(replay["arm"] == "E") & replay["seed"].isin(set(sonnet["seed"])) & replay["tau"].isin(set(sonnet["tau"]) | set(haiku["tau"]))]  # arm E on the same seeds and thresholds
    kept_means, kept_diffs = replay_kept(json.loads((res / "analysis/replay_limit.json").read_text(encoding="utf-8"))["exclusion_bound"])  # with the exposed seeds dropped
    made = {"res_arms.tex": arm_table(only(summary), args.tau),          # registered arms at the primary threshold
            "res_cost_by_tau.tex": cost_by_tau(summary),                 # mean cost at every threshold
            "res_components.tex": components(summary, args.tau),         # cost terms
            "res_comparisons.tex": comparisons(read("analysis/tables/planned_comparisons.csv"), read("analysis/tables/clustered_comparisons.csv")),  # planned comparisons
            "res_hypotheses.tex": hypotheses(read("analysis/tables/hypotheses.csv")),  # verdicts
            "res_promise.tex": promise(read("analysis/tables/h1_promise.csv")),  # wrong repairs against 1 - tau
            "res_calibration.tex": calibration_table(only(cal)),         # calibration of the registered arms
            "res_per_fault.tex": per_fault(read("analysis/tables/per_fault_summary.csv"), args.tau),  # cost per fault
            "res_live_overall.tex": live_overall(read("incidents_live.csv"), summary, args.tau),  # live against replay, per arm
            "res_live_per_fault.tex": live_per_fault(read("analysis/tables/replay_vs_live.csv")),  # live against replay, per fault
            "res_one_at_a_time.tex": one_at_a_time(read("sensitivity/one_at_a_time.csv")),  # one constant at a time
            "res_reading_units.tex": reading_and_units(read("sensitivity/reading_r2_vs_r3.csv"), read("sensitivity/units_vs_measured.csv")),  # R2, R3, effort units
            "res_reading_scale.tex": reading_scale(read("sensitivity/reading_scale.csv")),  # reading constants scaled together
            "res_fragility.tex": fragility(read("sensitivity/decision_fragility_summary.csv")),  # decision fragility
            "res_perturbation.tex": perturbation(read("sensitivity/cost_perturbation_summary.csv")),  # random error on test costs
            "res_model_arms.tex": model_arms(summary, cal, args.tau),    # local-model arms
            "res_vendor.tex": vendor({"Sonnet 5.5 (arm C)": sample(sonnet), "Haiku 5.5 (arm C)": sample(haiku), "Arm E, same incidents": sample(same)}),  # vendor-model samples
            "res_replay_limit.tex": replay_limit(read("analysis/replay_limit_table.csv"), args.tau),  # failed repairs in replay
            "res_replay_kept_means.tex": kept_means, "res_replay_kept_diffs.tex": kept_diffs}  # exposed seeds dropped
    out.mkdir(parents=True, exist_ok=True)                               # make the folder
    for name, text in made.items():                                      # write each file
        (out / name).write_text(text, encoding="utf-8")                  # LaTeX source
    print(f"{len(made)} tables written to {out}")                        # confirmation
    drawn = registered_figures(summary, read("analysis/tables/per_fault_summary.csv"), read("analysis/tables/reliability.csv"), args.tau, Path(args.figures))  # registered arms only
    print(f"{len(drawn)} figures written to {args.figures}")             # confirmation
    return 0                                                             # success


if __name__ == "__main__":                                               # run as a script
    raise SystemExit(main())                                             # exit code
