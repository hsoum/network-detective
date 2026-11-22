"""Tests of report/make_results_tables.py: the tables of the results-only report, built from the result files."""
import importlib.util                                                    # the script lives outside the packages
from pathlib import Path                                                 # paths
import pandas as pd                                                      # small input tables
import pytest                                                            # raises, approx

ROOT = Path(__file__).resolve().parent.parent                            # repository root
spec = importlib.util.spec_from_file_location("make_results_tables", ROOT / "report" / "make_results_tables.py")  # load the script by path
rt = importlib.util.module_from_spec(spec)                               # module object
spec.loader.exec_module(rt)                                              # run its definitions


def summary() -> pd.DataFrame:                                           # a small arm summary: three arms, two thresholds, one model arm
    cols = ["arm", "tau", "n", "cost_mean", "cost_lo", "cost_hi", "cost_tests_s", "cost_repairs_s", "cost_damage_s", "cost_agent_s", "cost_escalation_s",  # the columns the analysis writes ...
            "cost_outage_s", "tests_mean", "repairs_mean", "wrong_per_100_repairs", "first_repair_correct_rate", "escalation_rate", "restored_rate"]  # ... and the tables read
    rows = [("Ex2", "0.9", 520, 89.9, 82.8, 96.9, 4.0, 34.0, 1.0, 0.0, 0.0, 50.9, 1.67, 1.10, 8.9, 0.902, 0.0, 1.0),  # written out of order on purpose
            ("A", "0.9", 520, 97.4, 89.6, 105.2, 12.5, 34.3, 0.0, 0.0, 0.0, 50.6, 5.24, 1.06, 5.1, 0.946, 0.0, 1.0),  # baseline arm
            ("E", "0.9", 520, 85.6, 78.9, 92.3, 4.4, 33.2, 0.0, 0.0, 0.0, 48.0, 1.83, 1.05, 2.4, 0.975, 0.0, 1.0),  # reference arm
            ("E", "0.7", 520, 87.7, 80.9, 94.2, 4.0, 33.3, 1.2, 0.0, 0.0, 49.2, 1.61, 1.08, 5.5, 0.94, 0.0, 1.0),  # another threshold
            ("C-qwen", "0.9", 520, 1361.6, 1268.9, 1451.2, 20.0, 60.0, 5.0, 7.9, 559.0, 709.7, 7.99, 1.9, 83.2, 0.298, 0.621, 0.379),  # a model arm
            ("D-kev", "0.9", 520, 2271.5, 2231.5, 2311.8, 50.0, 0.0, 0.0, 24.5, 900.0, 1297.0, 20.0, 0.0, float("nan"), float("nan"), 1.0, 0.0)]  # an arm that never repaired
    return pd.DataFrame(rows, columns=cols)                              # as the analysis writes it


def test_only_keeps_the_registered_arms_in_the_report_order():
    kept = rt.only(summary())                                            # default: the six registered arms
    assert list(kept["arm"]) == ["A", "E", "E", "Ex2"]                   # A before E before the tempered arm, model arms gone
    assert list(rt.only(summary(), ("E", "C-qwen"))["arm"].unique()) == ["E", "C-qwen"]  # any other list is kept in the order given


def test_tex_escapes_what_would_break_latex():
    assert rt.tex("dns_service_down") == r"dns\_service\_down"           # underscores
    assert rt.tex("50%") == r"50\%"                                      # percent sign starts a comment otherwise


def test_cost_by_tau_has_one_row_per_registered_arm_and_a_dash_where_nothing_ran():
    tex = rt.cost_by_tau(summary(), taus=("0.7", "0.9"))                 # two thresholds
    assert "C-qwen" not in tex and "D-kev" not in tex                    # model arms are not in this table
    assert tex.count(r"\\") == 4                                         # header plus A, E, Ex2
    assert r"E & 87.7 & 85.6 \\" in tex                                  # E at both thresholds
    assert r"A & -- & 97.4 \\" in tex                                    # A was not run at 0.7 here: a dash, not "nan"


def test_components_add_up_to_the_total_shown():
    tex = rt.components(summary(), "0.9")                                # cost split at the primary threshold
    assert r"E & 4.4 & 33.2 & 0.0 & 0.0 & 0.0 & 48.0 & 85.6 \\" in tex   # six terms then the mean total
    with pytest.raises(ValueError):                                      # a threshold that was never run
        rt.components(summary(), "0.5")                                  # must fail loudly, not write an empty table


def test_promise_table_shows_rates_as_percentages_with_the_promise():
    h1 = pd.DataFrame([{"arm": "Ex3", "tau": "0.95", "n_repairs": 592, "n_wrong": 71, "rate": 0.1199, "lo": 0.096, "hi": 0.149, "promise": 0.05, "status": "breaks"},  # an overconfident arm
                       {"arm": "E", "tau": "0.9", "n_repairs": 545, "n_wrong": 13, "rate": 0.0239, "lo": 0.014, "hi": 0.040, "promise": 0.10, "status": "keeps"},  # the reference arm
                       {"arm": "C-qwen", "tau": "0.9", "n_repairs": 996, "n_wrong": 829, "rate": 0.832, "lo": 0.81, "hi": 0.85, "promise": 0.10, "status": "breaks"}])  # a model arm: left out
    tex = rt.promise(h1)                                                 # build
    assert r"E & 0.9 & 545 & 13 & 2.4 & [1.4, 4.0] & 10 & keeps \\" in tex  # counts, rate, Wilson interval, promise, status
    assert tex.index("E & 0.9") < tex.index(r"E$\times$3 & 0.95") and "C-qwen" not in tex  # report order, registered arms only


def test_per_fault_table_is_faults_by_arms():
    pf = pd.DataFrame([{"arm": a, "tau": "0.9", "fault_id": f, "cost_mean": c} for a, f, c in  # long format, as the analysis writes it
                       [("A", "dns_service_down", 51.66), ("E", "dns_service_down", 53.70), ("A", "host_incorrect_dns", 16.21), ("E", "host_incorrect_dns", 18.10)]])  # two faults, two arms
    tex = rt.per_fault(pf, "0.9")                                        # build
    assert r"\texttt{dns\_service\_down} & 51.7 & 53.7 \\" in tex        # one row per fault, one column per arm
    assert tex.splitlines()[2].startswith("Fault & A & E")               # the arms are the column titles


def test_live_overall_means_are_taken_over_the_live_incidents_of_each_arm():
    live = pd.DataFrame({"arm": ["E", "E", "A", "A"], "cost_total_s": [100.0, 200.0, 300.0, 500.0], "n_tests": [2, 3, 5, 6],  # two live incidents per arm
                         "restored": [True, True, True, False], "t_restore_s": [40.0, 60.0, 80.0, 120.0]})  # one not restored
    tex = rt.live_overall(live, summary(), "0.9")                        # build
    assert r"A & 2 & 400.0 & 5.50 & 100.0 & 1 & 97.4 & 5.24 \\" in tex   # n, live cost, live tests, live time to restore, restored, replay cost, replay tests
    assert r"E & 2 & 150.0 & 2.50 & 50.0 & 2 & 85.6 & 1.83 \\" in tex    # same for E


def test_sample_counts_wrong_repairs_and_escalations_per_threshold():
    inc = pd.DataFrame({"tau": ["0.9", "0.9", "0.8"], "cost_total_s": [100.0, 300.0, 50.0], "n_tests": [2, 4, 1], "n_repairs": [1, 2, 1],  # three incidents, two thresholds
                        "n_wrong_repairs": [0, 1, 0], "escalated": [False, True, False]})  # one wrong repair, one escalation
    s = rt.sample(inc)                                                   # aggregate
    row = s[s["tau"] == "0.9"].iloc[0]                                   # the two incidents at 0.9
    assert (row["n"], row["cost"], row["tests"], row["wrong"], row["repairs"], row["escalated"]) == (2, 200.0, 3.0, 1, 3, 1)  # means and counts


def test_vendor_table_puts_each_model_next_to_the_other_at_each_threshold():
    one = rt.sample(pd.DataFrame({"tau": ["0.9"], "cost_total_s": [936.3], "n_tests": [9.1], "n_repairs": [16], "n_wrong_repairs": [0], "escalated": [True]}))  # one model
    two = rt.sample(pd.DataFrame({"tau": ["0.8", "0.9"], "cost_total_s": [159.2, 1115.4], "n_tests": [2.9, 10.2], "n_repairs": [30, 14], "n_wrong_repairs": [3, 0], "escalated": [False, True]}))  # another, two thresholds
    tex = rt.vendor({"Sonnet": one, "Haiku": two})                       # build
    assert r"0.8 & -- & -- & -- & -- & 159.2 & 2.9 & 3 / 30 & 0 \\" in tex  # the first model was not run at 0.8
    assert r"0.9 & 936.3 & 9.1 & 0 / 16 & 1 & 1115.4 & 10.2 & 0 / 14 & 1 \\" in tex  # both at 0.9


def test_one_at_a_time_has_one_row_per_run_and_flags_a_changed_order():
    oat = pd.DataFrame([("baseline", float("nan"), "A", 97.43, 2, False), ("baseline", float("nan"), "E", 85.63, 1, False),  # the baseline run
                        ("T_h_s", 300.0, "A", 97.43, 2, True), ("T_h_s", 300.0, "E", 85.63, 1, True)],  # one constant at its low value
                       columns=["constant", "value", "arm", "mean_cost", "rank", "ranking_changed"])  # as the sensitivity script writes it
    tex = rt.one_at_a_time(oat)                                          # build
    assert r"baseline & -- & 97.4 & 85.6 & 1 & no \\" in tex             # no value for the baseline, rank of E, order unchanged
    assert r"\texttt{T\_h\_s} & 300 & 97.4 & 85.6 & 1 & yes \\" in tex   # the constant in typewriter, its value without trailing zeros
    r3 = oat[oat["constant"] == "baseline"].assign(constant="baseline_R3")  # the second baseline of the file: reading effort R3
    assert r"baseline (R3) & -- & 97.4 & 85.6 & 1 & no \\" in rt.one_at_a_time(r3)  # named for readers, not with its file name


def test_value_text_is_short_for_small_and_large_numbers():
    assert rt.value_text(1e8) == r"$10^{8}$" and rt.value_text(0.042) == "0.042" and rt.value_text(47.5) == "47.5" and rt.value_text(1800.0) == "1800"  # powers of ten, decimals, integers


def test_model_arms_table_shows_a_dash_for_an_arm_that_never_repaired():
    cal = pd.DataFrame([{"arm": "E", "ece": 0.003, "brier": 0.046, "n_decisions": 545}, {"arm": "C-qwen", "ece": 0.786, "brier": 1.587, "n_decisions": 996}])  # no line for D-kev: it took no repair decision
    tex = rt.model_arms(summary(), cal, "0.9", arms=("E", "C-qwen", "D-kev"))  # build
    assert r"D-kev & 2271.5 [2231.5, 2311.8] & 20.00 & -- & -- & 100.0\% & 0.0\% & -- \\" in tex  # dashes where there is nothing to divide by
    assert r"C-qwen & 1361.6 [1268.9, 1451.2] & 7.99 & 83.2 & 29.8\% & 62.1\% & 37.9\% & 0.786 \\" in tex  # the calibration error is the last column


def test_replay_limit_table_reads_counts_and_shares_at_one_threshold():
    rl = pd.DataFrame([{"arm": "E", "tau": "0.9", "n": 520, "n_failed": 25, "share_failed": 0.048, "n_exposed": 18, "share_exposed_of_all": 0.035, "share_cost_exposed": 0.130, "share_cost_failed": 0.142},  # the row to show
                       {"arm": "E", "tau": "0.7", "n": 520, "n_failed": 42, "share_failed": 0.081, "n_exposed": 18, "share_exposed_of_all": 0.035, "share_cost_exposed": 0.1, "share_cost_failed": 0.2}])  # another threshold
    tex = rt.replay_limit(rl, "0.9")                                     # build
    assert r"E & 520 & 25 (4.8\%) & 18 (3.5\%) & 13.0\% & 14.2\% \\" in tex and "42" not in tex  # only the threshold asked for


def test_hypothesis_table_writes_minus_signs_and_arm_names_for_readers():
    hyp = pd.DataFrame([{"hypothesis": "H0", "statement": "Information gain per cost is cheaper", "rule": "interval of E-A below 0 at tau 0.9", "verdict": "supported", "evidence": "E vs A -11.80 [-13.67, -10.10] s"},  # a difference
                        {"hypothesis": "H1", "statement": "s", "rule": "r", "verdict": "not supported", "evidence": "E@0.9 keeps; Ex3@0.95 breaks"},  # status per arm and threshold
                        {"hypothesis": "H4", "statement": "s", "rule": "r", "verdict": "not run: needs a model API key (DESIGN 11)", "evidence": "Jev was not available"}])  # a verdict with a reason after a colon
    tex = rt.hypotheses(hyp)                                             # build
    assert "$-$11.80 [$-$13.67, $-$10.10] s" in tex                      # real minus signs
    assert r"E at 0.9 keeps; E$\times$3 at 0.95 breaks" in tex           # readable arm names
    assert "H4 & s & not run & Jev was not available" in tex             # the reason after the colon is not repeated in the verdict column
    assert rt.sentence("Ex3 not comparable -- [--, --] s (0 pts)") == r"E$\times$3 not comparable (0 points)"  # an empty interval is not printed


def test_comparisons_table_joins_the_replay_and_the_instance_level_rows():
    planned = pd.DataFrame([{"name": "E vs Ex3", "mean_diff": -4.90, "lo": -7.22, "hi": -2.82, "n_pairs": 520}])  # replay level
    clustered = pd.DataFrame([{"name": "E vs Ex3", "lo": -12.45, "hi": 0.14, "n_favour_x": 4, "n_favour_y": 9, "n_ties": 13, "p_holm": 0.97}])  # instance level
    tex = rt.comparisons(planned, clustered)                             # build
    assert r"E $-$ E$\times$3 & $-$4.9 [$-$7.2, $-$2.8] & [$-$12.4, 0.1] & 4 / 9 / 13 & 0.97 \\" in tex  # difference, two intervals, counts, adjusted p
    assert "--" in rt.comparisons(planned, clustered.iloc[0:0])          # no instance-level row: dashes, not an error


def test_reading_and_units_table_shows_each_cost_with_its_rank():
    r2r3 = pd.DataFrame([{"arm": "E", "mean_cost_R2": 85.63, "mean_cost_R3": 82.09, "rank_R2": 1, "rank_R3": 1}, {"arm": "A", "mean_cost_R2": 97.43, "mean_cost_R3": 86.19, "rank_R2": 5, "rank_R3": 4}])  # two arms
    units = pd.DataFrame([{"arm": "A", "mean_cost_units": 130.72, "rank_units": 5}, {"arm": "E", "mean_cost_units": 89.58, "rank_units": 1}])  # same arms, other order
    tex = rt.reading_and_units(r2r3, units)                              # build
    assert r"A & 97.4 & 5 & 86.2 & 4 & 130.7 & 5 \\" in tex and tex.index("A & 97.4") < tex.index("E & 85.6")  # cost and rank three times, report order


def test_reading_scale_table_is_scales_by_arms_with_the_cheapest_arm_last():
    scale = pd.DataFrame([(8.0, "E", 126.6, "Ex2"), (8.0, "Ex2", 125.9, "Ex2"), (0.25, "E", 81.6, "E"), (0.25, "Ex2", 86.0, "E")], columns=["scale", "arm", "mean_cost", "best_arm"])  # two scales, two arms
    tex = rt.reading_scale(scale)                                        # build
    assert r"$\times$0.25 & 81.6 & 86.0 & E \\" in tex and r"$\times$8 & 126.6 & 125.9 & E$\times$2 \\" in tex  # one row per scale, in increasing order
    assert tex.index(r"$\times$0.25") < tex.index(r"$\times$8")          # smallest scale first


def test_fragility_table_keeps_two_decimals_of_each_quantile():
    frag = pd.DataFrame([{"arm": "E", "n": 952, "q10": 0.0237, "q25": 0.0403, "q50": 0.232, "q75": 0.3884, "q90": 1.0711}])  # one arm
    assert r"E & 952 & 0.02 & 0.04 & 0.23 & 0.39 & 1.07 \\" in rt.fragility(frag)  # decisions then five quantiles


def test_perturbation_table_shows_the_two_shares_as_percentages():
    pert = pd.DataFrame([{"n_draws": 200, "share_ranking_survives": 0.335, "share_best_stays_best": 0.91}])  # the one summary line
    assert r"200 & 91.0\% & 33.5\% \\" in rt.perturbation(pert)          # draws, cheapest arm unchanged, full order unchanged


def test_replay_kept_tables_show_all_seeds_next_to_the_seeds_kept():
    bound = {"n_seeds_full": 520, "n_seeds_kept": 474, "mean_cost_full": {"E": 85.63, "A": 97.43}, "mean_cost_kept": {"E": 76.37, "A": 86.11},  # means with and without the exposed seeds
             "diffs_full": {"E vs A": {"mean_diff": -11.80, "lo": -13.67, "hi": -10.10}}, "diffs_kept": {"E vs A": {"mean_diff": -9.73, "lo": -10.78, "hi": -8.68}}}  # paired differences, both ways
    means, diffs = rt.replay_kept(bound)                                 # two small tables
    assert r"A & 97.4 & 86.1 \\" in means and means.index("A & 97.4") < means.index("E & 85.6")  # report order
    assert "520" in means and "474" in means                             # the number of seeds is in the column titles
    assert r"E $-$ A & $-$11.8 [$-$13.7, $-$10.1] & $-$9.7 [$-$10.8, $-$8.7] \\" in diffs  # both differences with their intervals


def test_registered_figures_draw_only_the_registered_arms(tmp_path, monkeypatch):
    seen = {}                                                            # figure name -> (arms it was given, where it was told to write)
    def fake(name):                                                      # figure name -> a stand-in for the project's drawing function
        def draw(table, *rest):                                          # same call as the real one: table, [tau], path
            seen[name] = (set(table) if isinstance(table, dict) else set(table["arm"]), rest[-1])  # remember arms and path
            return rest[-1], rest[-1]                                    # the real ones return (pdf, png)
        return draw                                                      # the stand-in
    names = ("cost_by_arm", "cost_components", "safety_vs_cost", "per_fault_heatmap", "reliability_diagram")  # the five figures that carry model arms in results/analysis
    for name in names:                                                   # replace each drawing function
        monkeypatch.setattr(rt.figures, name, fake(name))                # nothing is drawn in this test
    pf = pd.DataFrame([{"arm": a, "tau": "0.9", "fault_id": "dns_service_down", "cost_mean": 1.0} for a in ("E", "C-qwen")])  # one registered arm, one model arm
    rel = pd.DataFrame([{"arm": a, "bin_lo": 0.9, "bin_hi": 1.0, "n": 5, "mean_conf": 0.95, "accuracy": 0.9} for a in ("E", "C-qwen")])  # same two arms
    made = rt.registered_figures(summary(), pf, rel, "0.9", tmp_path)    # draw
    assert set(seen) == set(names) and len(made) == 5                    # every figure once
    assert all(arms <= set(rt.REGISTERED) for arms, _ in seen.values())  # no model arm reached a figure
    assert seen["cost_by_arm"][1] == tmp_path / "reg_cost_by_arm"        # written under its own name, next to nothing it could overwrite


def test_cost_by_arm_legend_sits_above_the_bars(tmp_path, monkeypatch):
    kept = {}                                                            # the figure, caught before it is written and closed
    monkeypatch.setattr(rt.figures, "_save", lambda fig, path: (kept.setdefault("fig", fig), path))  # keep it open for inspection
    rt.figures.cost_by_arm(rt.only(summary()), tmp_path / "x")           # draw the registered arms
    fig = kept["fig"]                                                    # the figure as it would be saved
    fig.canvas.draw()                                                    # positions are only known once drawn
    ax = fig.axes[0]                                                     # the one panel
    above = ax.get_legend().get_window_extent().y0 >= ax.get_window_extent().y1 - 1  # does the legend start where the plot area ends
    rt.figures.plt.close(fig)                                            # this test kept the figure open: close it, the other tests count open figures
    assert above                                                         # a legend above the plot area cannot cover a bar
