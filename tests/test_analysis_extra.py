"""Tests of --extra (arms from other result folders) in the analysis command line, and of figures with arm names the code has never seen."""

from __future__ import annotations                                       # type hints may name classes defined further down
import json                                                              # summary.json and step lines
import subprocess                                                        # a few tests run the real command
import sys                                                               # the interpreter running the tests
from pathlib import Path                                                 # file-system paths
import matplotlib                                                        # backend must be non-interactive
matplotlib.use("Agg")                                                    # no display in tests
import matplotlib.pyplot as plt                                          # open-figure bookkeeping
import pandas as pd                                                      # tables
import pytest                                                            # test runner
from contracts import MUST_FAULTS                                        # fault order of belief vectors
from analysis import figures, stats                                      # modules under test
from analysis.__main__ import main                                       # command-line entry point: main(argv) -> exit code

REPO = Path(__file__).resolve().parent.parent                            # repository root
COMPONENTS = ["cost_tests_s", "cost_repairs_s", "cost_damage_s", "cost_agent_s", "cost_escalation_s", "cost_outage_s"]  # cost terms
FAULTS = ["dns_service_down", "netem_random_loss", "ospf_neighbor_missing"]  # three of the nine
TAUS = ["0.9", "0.7"]                                                    # two thresholds
BASE = {"A": 300.0, "B": 250.0, "E": 150.0, "Ex0.5": 200.0, "Ex3": 170.0, "C": 220.0, "D": 190.0, "Z": 400.0}  # mean cost per arm


def make_rows(arms, per_fault=6):                                        # synthetic IncidentResult rows for the given arms
    """Rows for every (arm, tau, fault, seed); seeds are the same for every arm, so the arms are paired; arms with an odd index err on even seeds."""
    rows = []                                                            # all rows
    for tau in TAUS:                                                     # each threshold
        for ai, arm in enumerate(arms):                                  # each arm
            for fi, fault in enumerate(FAULTS):                          # each fault
                for rep in range(per_fault):                             # each repetition
                    seed = 100000 + 1000 * fi + rep                      # shared pairing key
                    wrong = int(ai % 2 == 1 and seed % 2 == 0)           # some arms err
                    cost = BASE[arm] + 7.0 * rep + 3.0 * fi + (11.0 if rep % 3 == 0 else 0.0)  # varied but deterministic
                    row = {"incident_id": f"replay-{arm}-{tau}-{fault}-{seed}", "arm": arm, "tau": tau, "mode": "replay", "cost_model": "v1.1-R2",  # identity
                           "seed": seed, "fault_id": fault, "instance_id": f"{fault}__i{fi}", "ticket_pc": "pc_1_1_1_1"}  # which incident
                    row.update({c: 0.0 for c in COMPONENTS})             # cost terms zero
                    row.update({"cost_tests_s": cost * 0.6, "cost_outage_s": cost * 0.4, "cost_total_s": cost, "tokens_in": 0, "tokens_out": 0,  # cost block
                                "restored": not wrong, "escalated": False, "n_tests": 2, "n_repairs": 1, "n_wrong_repairs": wrong,  # outcome block
                                "first_repair_correct": not wrong, "first_repair_confidence": 0.9, "n_failed_repairs": wrong,  # safety
                                "new_failures": 0, "t_restore_s": 100.0})  # time
                    rows.append(row)                                     # keep
    return rows                                                          # list of dicts


def steps_for(rows):                                                     # incident rows -> {arm: [step dicts]} with one repair step each
    """One repair step per incident: right cause with belief 0.9, or the next cause when the incident was wrong."""
    by_arm = {}                                                          # step lines per arm
    for r in rows:                                                       # each incident
        true_i = MUST_FAULTS.index(r["fault_id"])                        # true cause
        name_i = (true_i + 1) % 9 if r["n_wrong_repairs"] else true_i    # repaired cause
        bel = [0.1 / 8] * 9                                              # remainder shared
        bel[name_i] = 0.9                                                # belief in the repaired cause
        by_arm.setdefault(r["arm"], []).append({"incident_id": r["incident_id"], "arm": r["arm"], "step": 1, "kind": "repair",  # a StepRecord line
                                                "name": "repair_" + MUST_FAULTS[name_i], "label": "", "belief": bel, "eig_bits": 0.0, "cost_s": 5.0,
                                                "runner_up": "", "ratio_best": 0.0, "ratio_runner_up": 0.0, "elapsed_s": 50.0})
    return by_arm                                                        # grouped


def write_folder(root, arms, with_steps=True):                           # a results folder with its own incidents and step logs
    """incidents_replay.csv for the arms, and raw/steps/replay/<arm>.jsonl when with_steps."""
    root.mkdir(parents=True, exist_ok=True)                              # folder
    rows = make_rows(arms)                                               # incidents
    pd.DataFrame(rows).to_csv(root / "incidents_replay.csv", index=False)  # the table
    if with_steps:                                                       # step logs
        d = root / "raw" / "steps" / "replay"                            # where run_batch writes them
        d.mkdir(parents=True)                                            # create
        for arm, lines in steps_for(rows).items():                       # one file per arm
            (d / f"{arm}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")  # JSON lines
    return root                                                          # the folder


@pytest.fixture
def world(tmp_path):                                                     # main folder + two extra folders
    """results (A, B, E, Ex3), local_chat (C, D, Z), local_kev (D)."""
    return {"main": write_folder(tmp_path / "results", ["A", "B", "E", "Ex3"]),  # main results
            "chat": write_folder(tmp_path / "local_chat", ["C", "D", "Z"]),  # two listed arms and one to ignore
            "kev": write_folder(tmp_path / "local_kev", ["D"]),          # one more extra folder
            "tmp": tmp_path}                                             # for outputs


def run(w, out_name, *extra):                                            # run the command, return (exit code, output folder)
    """main() with a small bootstrap; each extra argument is a full --extra spec text."""
    argv = ["--results", str(w["main"]), "--out", str(w["tmp"] / out_name), "--n-boot", "100"]  # base options
    for spec in extra:                                                   # repeatable option
        argv += ["--extra", spec]                                        # one spec each
    return main(argv), w["tmp"] / out_name                               # code and folder


def outcome(w, out_name, *extra):                                        # run, turning SystemExit into its code
    """Exit code of a run that may end with return 2 or SystemExit; also whether summary.json was written."""
    try:                                                                 # either style is accepted
        code = run(w, out_name, *extra)[0]                               # normal return
    except SystemExit as e:                                              # sys.exit style
        code = e.code if e.code is not None else 0                       # its code (a message string counts as failure)
    return code, (w["tmp"] / out_name / "summary.json").exists()         # code and output flag


# ---------------------------------------------------------------- adding arms
def test_extra_arms_join_the_arm_summary_under_their_labels(world):      # the main feature
    """C and D from local_chat appear as C-qwen and D-logprob with their own incident counts; unlisted Z does not appear."""
    code, out = run(world, "o", f"{world['chat']}:C=C-qwen,D=D-logprob")  # one folder, two arms
    assert code == 0                                                     # success
    tab = pd.read_csv(out / "tables" / "arm_summary.csv", dtype={"tau": str})  # the table
    assert {"A", "B", "E", "Ex3", "C-qwen", "D-logprob"} <= set(tab["arm"])  # known and extra arms
    assert "Z" not in set(tab["arm"]) and "C" not in set(tab["arm"]) and "D" not in set(tab["arm"])  # unlisted and original names are absent
    row = tab[(tab["arm"] == "C-qwen") & (tab["tau"] == "0.9")].iloc[0]  # one extra row
    assert row["n"] == 18                                                # 3 faults x 6 repetitions
    assert row["cost_mean"] == pytest.approx(pd.DataFrame(make_rows(["C"])).query("tau == '0.9'")["cost_total_s"].mean())  # the numbers are the folder's own


def test_extra_option_is_repeatable_and_accepts_several_folders(world):  # two --extra
    """Two --extra options add D-logprob from chat and D-kev from kev, both in the same run."""
    code, out = run(world, "o", f"{world['chat']}:D=D-logprob", f"{world['kev']}:D=D-kev")  # two folders, same source arm name
    assert code == 0                                                     # success
    arms = set(pd.read_csv(out / "tables" / "arm_summary.csv")["arm"])   # arms in the table
    assert {"D-logprob", "D-kev"} <= arms                                # both labels


def test_extra_leaves_main_arms_unchanged(world):                        # nothing else moves
    """Rows of the original arms are identical with and without --extra, in the table and in summary.json."""
    _, base = run(world, "base")                                         # no extra
    _, with_extra = run(world, "with", f"{world['chat']}:C=C-qwen")      # with extra
    a = pd.read_csv(base / "tables" / "arm_summary.csv", dtype={"tau": str})  # base table
    b = pd.read_csv(with_extra / "tables" / "arm_summary.csv", dtype={"tau": str})  # table with extras
    pd.testing.assert_frame_equal(a.reset_index(drop=True), b[b["arm"].isin(a["arm"])].reset_index(drop=True))  # main rows equal, same order
    assert json.loads((base / "summary.json").read_text())["n_incidents"] <= json.loads((with_extra / "summary.json").read_text())["n_incidents"]  # more rows, never fewer


# ---------------------------------------------------------------- comparisons
def comps(out):                                                          # summary.json -> (planned, extra)
    """The planned_comparisons and extra_comparisons lists of a run."""
    s = json.loads((out / "summary.json").read_text(encoding="utf-8"))   # the summary
    return s["planned_comparisons"], s.get("extra_comparisons", [])      # missing key counts as empty


def test_pre_registered_family_is_untouched_by_extras(world):            # raw p and Holm p of the four existing comparisons
    """The planned comparisons (names, raw p, adjusted p) are exactly the same with and without --extra, and contain no extra label."""
    _, base = run(world, "base")                                         # no extra
    _, with_extra = run(world, "with", f"{world['chat']}:C=C-qwen,D=D-logprob")  # with extras
    p0, e0 = comps(base)                                                 # baseline lists
    p1, e1 = comps(with_extra)                                           # lists with extras
    assert p1 == p0                                                      # identical, p_holm included: the family is intact
    assert not any("qwen" in c["name"] or "logprob" in c["name"] for c in p1)  # no extra label leaks in
    assert e0 == []                                                      # nothing extra without --extra


def test_extra_comparisons_are_e_versus_each_label_with_their_own_holm(world):  # separate list, separate family
    """extra_comparisons holds 'E vs C-qwen' and 'E vs D-logprob' (in the order given) with paired statistics and their own Holm adjustment."""
    _, out = run(world, "o", f"{world['chat']}:C=C-qwen,D=D-logprob")    # two extras
    _, extra = comps(out)                                                # the list
    assert [c["name"] for c in extra] == ["E vs C-qwen", "E vs D-logprob"]  # one per label, in order
    for c in extra:                                                      # each entry
        assert {"arm_x", "arm_y", "mean_diff", "lo", "hi", "n_pairs", "n_dropped", "wilcoxon_p", "p_holm"} <= set(c)  # same fields as planned ones
        assert c["arm_x"] == "E" and c["n_pairs"] == 18                  # E against the extra, paired on seed
    again = stats.holm({c["name"]: c["wilcoxon_p"] for c in extra})      # Holm over the extra family only
    for c in extra:                                                      # check each adjustment
        assert c["p_holm"] == pytest.approx(again[c["name"]])            # family of two extras, not six


def test_extra_comparison_values_match_paired_diff(world):               # the statistics come from the same helper
    """E vs C-qwen mean difference equals paired_diff on the combined table at the primary tau."""
    _, out = run(world, "o", f"{world['chat']}:C=C-qwen")                # one extra
    _, extra = comps(out)                                                # list
    main_df = pd.read_csv(world["main"] / "incidents_replay.csv", dtype={"tau": str})  # main rows
    extra_df = pd.read_csv(world["chat"] / "incidents_replay.csv", dtype={"tau": str})  # extra rows
    extra_df = extra_df[extra_df["arm"] == "C"].assign(arm="C-qwen")     # relabelled
    combined = pd.concat([main_df, extra_df], ignore_index=True)         # as the command sees them
    want = stats.paired_diff(combined, "E", "C-qwen", "0.9", n_boot=100)  # the reference number
    assert extra[0]["mean_diff"] == pytest.approx(want["mean_diff"]) and extra[0]["wilcoxon_p"] == pytest.approx(want["wilcoxon_p"])  # same


# ---------------------------------------------------------------- step logs and calibration
def test_step_logs_are_relabelled_so_calibration_includes_extras(world):  # reliability and ECE for extra arms
    """With step logs in the extra folder, calibration.csv and reliability.csv have rows for the labels, not for the source names; unlisted Z is ignored."""
    code, out = run(world, "o", f"{world['chat']}:C=C-qwen,D=D-logprob")  # extras with logs
    assert code == 0                                                     # success
    cal = pd.read_csv(out / "tables" / "calibration.csv")                # ECE and Brier per arm
    assert {"E", "C-qwen", "D-logprob"} <= set(cal["arm"])               # extras scored
    assert not ({"C", "D", "Z"} & set(cal["arm"]))                       # no source names
    rel = pd.read_csv(out / "tables" / "reliability.csv")                # binned data
    assert {"C-qwen", "D-logprob"} <= set(rel["arm"])                    # extras binned
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))  # summary
    assert {"C-qwen", "D-logprob"} <= set(summary["calibration"])        # in the headline block too
    assert (out / "figures" / "reliability_diagram.png").is_file()       # the figure is drawn


def test_extra_folder_without_step_logs_still_adds_the_arm(world):       # logs are optional
    """No raw/steps in the extra folder: the arm is in the summary, calibration covers only the main arms, no failure."""
    bare = write_folder(world["tmp"] / "bare", ["C"], with_steps=False)  # incidents only
    code, out = run(world, "o", f"{bare}:C=C-bare")                      # extra without logs
    assert code == 0                                                     # success
    assert "C-bare" in set(pd.read_csv(out / "tables" / "arm_summary.csv")["arm"])  # in the summary
    assert "C-bare" not in set(pd.read_csv(out / "tables" / "calibration.csv")["arm"])  # nothing to calibrate


def test_hypotheses_ignore_nothing_and_do_not_crash_with_extras(world):  # H1 rows may include extras, H4 stays 'not run'
    """The run with extras still writes the hypothesis tables and keeps H4 'not run'."""
    code, out = run(world, "o", f"{world['chat']}:C=C-qwen")             # extras
    assert code == 0                                                     # success
    hyp = pd.read_csv(out / "tables" / "hypotheses.csv")                 # verdicts
    assert str(hyp.set_index("hypothesis").loc["H4", "verdict"]).startswith("not run")  # still not run


# ---------------------------------------------------------------- figures with unseen arm names
def test_all_figures_are_drawn_with_unseen_arm_names(world):             # end to end
    """cost_by_arm, cost_components, safety_vs_cost, per_fault_heatmap and reliability_diagram exist as PDF and PNG with extras."""
    code, out = run(world, "o", f"{world['chat']}:C=C-qwen,D=D-logprob", f"{world['kev']}:D=D-kev")  # three extras
    assert code == 0                                                     # success
    for name in ("cost_by_arm", "cost_components", "safety_vs_cost", "per_fault_heatmap", "reliability_diagram"):  # figures that show arms
        for ext in ("pdf", "png"):                                       # both formats
            assert (out / "figures" / f"{name}.{ext}").stat().st_size > 500  # a real file


@pytest.fixture(scope="module")
def odd_tables():                                                        # tables with arm names no code has seen
    """arm_summary and per_fault_summary over known and unknown arms."""
    df = pd.DataFrame(make_rows(["A", "E", "C", "D", "Z"]))              # known and unknown arms
    df["arm"] = df["arm"].map({"A": "A", "E": "E", "C": "C-qwen", "D": "D-logprob", "Z": "D-kev"})  # labels
    return {"df": df, "summary": stats.arm_summary(df, n_boot=100), "per_fault": stats.per_fault_summary(df, n_boot=100)}  # tables


def test_figure_functions_accept_unseen_arms(odd_tables, tmp_path):      # direct calls
    """Every arm-aware figure function draws a table containing unseen labels, closing its figure."""
    figures.cost_by_arm(odd_tables["summary"], tmp_path / "a")           # bars
    figures.cost_components(odd_tables["summary"], "0.9", tmp_path / "b")  # stacked bars
    figures.safety_vs_cost(odd_tables["summary"], tmp_path / "c")        # frontier
    figures.per_fault_heatmap(odd_tables["per_fault"], "0.9", tmp_path / "d")  # heatmap
    rel = {a: stats.reliability_table([0.6, 0.9, 0.95], [True, True, False]) for a in ("E", "C-qwen", "D-logprob", "D-kev")}  # tables
    figures.reliability_diagram(rel, tmp_path / "e")                     # reliability
    assert all((tmp_path / n).with_suffix(".png").is_file() for n in "abcde")  # all drawn
    assert plt.get_fignums() == []                                       # nothing left open


def test_unseen_arms_are_ordered_after_the_known_ones():                 # stable ordering
    """Known arms keep the fixed order; unseen labels follow, sorted by name, whatever the input order."""
    got = figures._arms(["D-kev", "Ex3", "C-qwen", "A", "E", "D-logprob"])  # shuffled input
    assert got == ["A", "E", "Ex3", "C-qwen", "D-kev", "D-logprob"]      # known first, others alphabetical


def test_unseen_arm_colours_are_stable_and_distinct():                   # colour per label
    """The same label always gets the same colour, known colours do not change, and different extra labels do not share one colour."""
    labels = ["C-qwen", "D-logprob", "D-kev"]                            # three extras
    first = [figures._arm_color(a) for a in labels]                      # first call
    assert first == [figures._arm_color(a) for a in labels]              # stable
    assert len(set(first)) == 3                                          # distinguishable from each other
    assert figures._arm_color("E") == figures.PALETTE[figures.ARM_ORDER.index("E")]  # known arms keep their colour
    assert not set(first) & {figures._arm_color(a) for a in figures.ARM_ORDER}  # and are not confused with a known arm


# ---------------------------------------------------------------- errors
def make_bad_specs(w):                                                   # name -> spec text that must be rejected
    """Specs covering: no colon, no ARM=LABEL, empty label, empty arm, missing folder, missing file, label collision (known arm and between extras), unknown ARM."""
    nofile = w["tmp"] / "no_incidents"                                   # folder without the CSV
    nofile.mkdir()                                                       # create
    chat = w["chat"]                                                     # shorthand
    return {"no_colon": "just-text", "no_equals": f"{chat}:C", "empty_label": f"{chat}:C=", "empty_arm": f"{chat}:=X",  # malformed
            "empty_spec": "", "missing_folder": f"{w['tmp'] / 'nowhere'}:C=C-x", "missing_file": f"{nofile}:C=C-x",  # missing input
            "collides_with_known": f"{chat}:C=E", "unknown_arm": f"{chat}:Q=C-q"}  # semantic errors


@pytest.mark.parametrize("case", ["no_colon", "no_equals", "empty_label", "empty_arm", "empty_spec", "missing_folder", "missing_file", "collides_with_known", "unknown_arm"])
def test_bad_extra_spec_fails_cleanly(world, case, capsys):              # exit 2 or SystemExit with a message, no output
    """Each bad spec ends the run with a non-zero code (2 preferred), a readable message and no traceback."""
    assert outcome(world, "good", f"{world['chat']}:C=C-ok")[0] == 0     # guard: a valid spec works, so the failure below is about the spec
    spec = make_bad_specs(world)[case]                                   # the spec
    code, wrote = outcome(world, "o", spec)                              # run it
    assert code not in (0, None) and wrote is False                      # failure and nothing half-written
    seen = capsys.readouterr()                                           # what was printed
    message = seen.err + seen.out + (code if isinstance(code, str) else "")  # a SystemExit message counts
    assert message.strip() != "" and "Traceback" not in message          # a clear message


def test_label_colliding_between_two_extras_fails(world):                # D-x twice
    """Two extras with the same label collide even though neither is a known arm."""
    assert outcome(world, "good", f"{world['chat']}:C=C-ok")[0] == 0     # guard: --extra exists
    code, wrote = outcome(world, "o", f"{world['chat']}:C=Same", f"{world['kev']}:D=Same")  # same label twice
    assert code not in (0, None) and wrote is False                      # rejected


def test_label_colliding_with_a_previous_extra_in_the_same_spec_fails(world):  # C=Same,D=Same
    """Two arms of one folder given the same label are rejected."""
    assert outcome(world, "good", f"{world['chat']}:C=C-ok")[0] == 0     # guard: --extra exists
    code, wrote = outcome(world, "o", f"{world['chat']}:C=Same,D=Same")  # same label twice in one spec
    assert code not in (0, None) and wrote is False                      # rejected


def test_error_exit_code_is_2_from_the_real_command(world):              # exit code 2 as for other bad input
    """python -m analysis exits with 2 and no traceback on a collision and on a missing folder."""
    for spec in (f"{world['chat']}:C=E", f"{world['tmp'] / 'nowhere'}:C=C-x"):  # two failures
        res = subprocess.run([sys.executable, "-m", "analysis", "--results", str(world["main"]), "--out", str(world["tmp"] / "o"), "--n-boot", "100", "--extra", spec],  # real command
                             cwd=REPO, capture_output=True, text=True, timeout=300)
        assert res.returncode == 2 and "Traceback" not in res.stderr + res.stdout  # clear failure
        assert (res.stderr + res.stdout).strip() != "" and "unrecognized arguments" not in res.stderr  # says what is wrong, and the option itself is known


def test_extra_works_through_the_real_command(world):                    # success path as a subprocess
    """python -m analysis --extra ... exits 0 and writes the labelled arm."""
    res = subprocess.run([sys.executable, "-m", "analysis", "--results", str(world["main"]), "--out", str(world["tmp"] / "o"), "--n-boot", "100",  # real command
                          "--extra", f"{world['chat']}:C=C-qwen"], cwd=REPO, capture_output=True, text=True, timeout=300)
    assert res.returncode == 0, res.stderr                               # success
    assert "C-qwen" in set(pd.read_csv(world["tmp"] / "o" / "tables" / "arm_summary.csv")["arm"])  # labelled arm present


# ---- H3 stays on its registered arms --------------------------------------------------------------------
def test_registered_h3_is_untouched_by_extras(world):                    # the verdict of H3 must not depend on exploratory arms
    _, base = run(world, "h3_base")                                      # no extra arm
    _, more = run(world, "h3_more", f"{world['chat']}:C=C-x,D=D-x")        # two extra arms
    h3 = lambda out: json.loads((out / "summary.json").read_text())["hypotheses"]["H3"]  # the H3 block of a run
    assert h3(more) == h3(base)                                          # same points, same rho, same verdict


def test_h3_with_extras_is_reported_apart_as_exploratory(world):         # the wider correlation is kept, under its own name
    _, base = run(world, "h3x_base")                                     # no extra arm
    _, more = run(world, "h3x_more", f"{world['chat']}:C=C-x,D=D-x")       # two extra arms
    assert "h3_exploratory" not in json.loads((base / "summary.json").read_text())  # nothing to report without extras
    block = json.loads((more / "summary.json").read_text())["h3_exploratory"]  # the wider version
    assert set(block["arms"]) >= {"E", "C-x", "D-x"} and "verdict" in block  # which arms it used, and its own verdict
