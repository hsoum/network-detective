"""Tests of analysis/figures.py and the analysis command line (python -m analysis): figures, tables, summary.json (DESIGN 9.1-9.2)."""

from __future__ import annotations                                       # type hints may name classes defined further down
import json                                                              # summary.json and step lines
import subprocess                                                        # one test runs the real command
import sys                                                               # the interpreter running the tests
from pathlib import Path                                                 # file-system paths
import matplotlib                                                        # backend must be non-interactive
matplotlib.use("Agg")                                                    # no display in tests
import matplotlib.figure                                                 # Figure.savefig is wrapped below
import matplotlib.pyplot as plt                                          # open-figure bookkeeping
import numpy as np                                                       # seeded invented data
import pandas as pd                                                      # tables
import pytest                                                            # test runner
from contracts import MUST_FAULTS                                        # fault order
from analysis import figures, stats                                      # modules under test (do not exist yet)
from analysis.__main__ import main                                       # command-line entry point: main(argv) -> exit code

REPO = Path(__file__).resolve().parent.parent                            # repository root
ARMS = ["A", "B", "E", "Ex0.5", "Ex3"]                                   # arms that need no model API (subset)
TAUS = ["0.9", "0.7"]                                                    # two thresholds
FAULTS = ["dns_service_down", "netem_random_loss", "ospf_neighbor_missing"]  # three of the nine
COMPONENTS = ["cost_tests_s", "cost_repairs_s", "cost_damage_s", "cost_agent_s", "cost_escalation_s", "cost_outage_s"]  # cost terms
ARM_BASE = {"A": 300.0, "B": 250.0, "E": 150.0, "Ex0.5": 200.0, "Ex3": 170.0}  # E cheapest
N_PER_FAULT = 6                                                          # incidents per (arm, tau, fault)


def make_rows(mode="replay", arms=ARMS, taus=TAUS, per_fault=N_PER_FAULT, seed0=100000, noise=10.0):  # synthetic IncidentResult rows
    """Rows shaped like results/incidents_<mode>.csv; one repair per incident; arm E never wrong, arm A wrong on even seeds."""
    rng = np.random.default_rng(7)                                       # seeded invented numbers
    rows = []                                                            # all rows
    for tau in taus:                                                     # each threshold
        for arm in arms:                                                 # each arm
            for fi, fault in enumerate(FAULTS):                          # each fault
                for rep in range(per_fault):                             # each repetition
                    seed = seed0 + 1000 * fi + rep                       # the pairing key, equal across arms
                    cost_tests = ARM_BASE[arm] * 0.5 + 10 * fi + float(rng.normal(0, noise))  # tests term
                    cost_rep = ARM_BASE[arm] * 0.3                       # repairs term
                    cost_out = ARM_BASE[arm] * 0.2                       # outage term
                    wrong = int(arm == "A" and seed % 2 == 0)            # arm A errs on even seeds
                    rows.append({"incident_id": f"{mode}-{arm}-{tau}-{fault}-{seed}", "arm": arm, "tau": tau, "mode": mode,  # identity
                                 "cost_model": "v1.1-R2", "seed": seed, "fault_id": fault, "instance_id": f"{fault}__i{fi}",
                                 "ticket_pc": "pc_1_1_1_1",
                                 "cost_tests_s": cost_tests, "cost_repairs_s": cost_rep, "cost_damage_s": 0.0, "cost_agent_s": 0.0,  # cost block
                                 "cost_escalation_s": 0.0, "cost_outage_s": cost_out,
                                 "cost_total_s": cost_tests + cost_rep + cost_out, "tokens_in": 0, "tokens_out": 0,
                                 "restored": not wrong, "escalated": False, "n_tests": 2 + fi, "n_repairs": 1, "n_wrong_repairs": wrong,  # outcome block
                                 "first_repair_correct": not wrong, "first_repair_confidence": 0.9, "n_failed_repairs": wrong,
                                 "repair_log": "[]", "repair_confidences": "[]", "new_failures": 0, "t_restore_s": 100.0 + 10 * fi,
                                 "first_repair_fault": fault, "escalation_reason": "", "n_users": 2, "provider_tag": "exact"})
    return rows                                                          # list of dicts


def write_results(root, with_live=False, with_steps=False):             # build a results folder under root
    """Write incidents_replay.csv (+ live, + raw step files) and return the folder."""
    root.mkdir(parents=True, exist_ok=True)                              # folder
    pd.DataFrame(make_rows("replay")).to_csv(root / "incidents_replay.csv", index=False)  # tau written as 0.9 / 0.7 (floats on read)
    if with_live:                                                        # E5 data: arms A, B, E at tau 0.9, 2 per fault
        pd.DataFrame(make_rows("live", arms=["A", "B", "E"], taus=["0.9"], per_fault=2, seed0=900000)).to_csv(root / "incidents_live.csv", index=False)  # live file
    if with_steps:                                                       # raw/steps/replay/<arm>.jsonl
        steps_dir = root / "raw" / "steps" / "replay"                    # where run_batch writes them
        steps_dir.mkdir(parents=True)                                    # folder
        by_arm = {a: [] for a in ARMS}                                   # step lines per arm
        for r in make_rows("replay"):                                    # one repair step per incident
            true_i = MUST_FAULTS.index(r["fault_id"])                    # index of the true fault
            if r["arm"] == "E" and r["tau"] == "0.9":                    # E at 0.9: right cause, belief 0.9 (rest 0.1/8 = 0.0125)
                name_i, conf = true_i, 0.9                               # right
            elif r["arm"] == "E":                                        # E at 0.7: wrong cause, belief 0.5 (rest 0.5/8 = 0.0625)
                name_i, conf = (true_i + 1) % 9, 0.5                     # wrong
            else:                                                        # other arms: whatever, still well-formed
                name_i, conf = (true_i + (r["seed"] % 2)) % 9, 0.6       # sometimes wrong
            bel = [(1.0 - conf) / 8] * 9                                 # remainder shared by the other eight
            bel[name_i] = conf                                           # belief in the repaired cause
            by_arm[r["arm"]].append({"incident_id": r["incident_id"], "arm": r["arm"], "step": 1, "kind": "repair",  # a StepRecord line
                                     "name": "repair_" + MUST_FAULTS[name_i], "label": "", "belief": bel, "eig_bits": 0.0, "cost_s": 5.0,
                                     "runner_up": "", "ratio_best": 0.0, "ratio_runner_up": 0.0, "elapsed_s": 50.0})
        for arm, lines in by_arm.items():                                # one file per arm
            (steps_dir / f"{arm}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")  # JSON lines
    return root                                                          # the folder


def snapshot(folder):                                                    # {relative path: (size, bytes hash-free mtime)} of every file under folder
    """Sizes and modification times of all files below folder, to detect writes."""
    return {str(p.relative_to(folder)): (p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(folder.rglob("*")) if p.is_file()}  # listing


def strict_json(path):                                                   # JSON that rejects NaN / Infinity tokens
    """Load a JSON file, failing on the non-standard NaN tokens (summary.json must be valid JSON)."""
    def bad(token):                                                      # called for NaN, Infinity
        raise ValueError(f"non-standard JSON constant {token}")          # reject
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=bad)  # parsed document


# ================================================================ figures
@pytest.fixture(scope="module")
def tables():                                                            # summaries shared by the figure tests
    """arm_summary, per_fault_summary, reliability tables and a replay-vs-live table built from the synthetic rows."""
    df = pd.DataFrame(make_rows("replay"))                               # replay rows
    live = pd.DataFrame(make_rows("live", arms=["A", "B", "E"], taus=["0.9"], per_fault=2, seed0=900000))  # live rows
    rng = np.random.default_rng(1)                                       # decisions
    conf = rng.random(50)                                                # confidences
    ok = rng.random(50) < conf                                           # outcomes
    return {"summary": stats.arm_summary(df, n_boot=100), "per_fault": stats.per_fault_summary(df, n_boot=100),  # data
            "reliability": {"E": stats.reliability_table(conf, ok), "A": stats.reliability_table(conf[:20], ok[:20])},
            "rvl": stats.replay_vs_live(df, live, tau="0.9", n_boot=100)}


FIGURE_CALLS = {                                                         # name -> callable(tables, out_path)
    "cost_by_arm": lambda t, out: figures.cost_by_arm(t["summary"], out),
    "cost_components": lambda t, out: figures.cost_components(t["summary"], "0.9", out),
    "safety_vs_cost": lambda t, out: figures.safety_vs_cost(t["summary"], out),
    "reliability_diagram": lambda t, out: figures.reliability_diagram(t["reliability"], out),
    "per_fault_heatmap": lambda t, out: figures.per_fault_heatmap(t["per_fault"], "0.9", out),
    "replay_vs_live_plot": lambda t, out: figures.replay_vs_live_plot(t["rvl"], out),
}


@pytest.mark.parametrize("name", list(FIGURE_CALLS))
def test_figure_writes_pdf_and_png_and_returns_paths(name, tables, tmp_path):
    """Each figure function writes <base>.pdf and <base>.png, returns (pdf_path, png_path), and leaves no figure open."""
    base = tmp_path / "out" / name                                       # sub-folder does not exist yet: the function creates it
    pdf, png = FIGURE_CALLS[name](tables, base)                          # call
    assert Path(pdf) == base.with_suffix(".pdf") and Path(png) == base.with_suffix(".png")  # returned paths
    assert Path(pdf).read_bytes().startswith(b"%PDF")                    # a real PDF
    assert Path(png).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")       # a real PNG
    assert Path(pdf).stat().st_size > 500 and Path(png).stat().st_size > 500  # not empty
    assert plt.get_fignums() == []                                       # figure closed again


@pytest.mark.parametrize("name", list(FIGURE_CALLS))
def test_figure_suffix_in_out_path_is_ignored(name, tables, tmp_path):
    """Passing 'fig.png' or 'fig' gives the same two files."""
    pdf, png = FIGURE_CALLS[name](tables, tmp_path / f"{name}.png")      # suffix given
    assert Path(pdf).name == f"{name}.pdf" and Path(png).name == f"{name}.png"  # stripped and replaced


@pytest.mark.parametrize("name", list(FIGURE_CALLS))
def test_figure_is_deterministic(name, tables, tmp_path):
    """Same data twice gives byte-identical PDF and PNG (no creation date inside the PDF)."""
    a = FIGURE_CALLS[name](tables, tmp_path / "a" / name)                # first run
    b = FIGURE_CALLS[name](tables, tmp_path / "b" / name)                # second run
    for x, y in zip(a, b):                                               # pdf, png
        assert Path(x).read_bytes() == Path(y).read_bytes()              # identical bytes


@pytest.mark.parametrize("name", list(FIGURE_CALLS))
def test_figure_has_axis_labels_with_units_and_no_title(name, tables, tmp_path, monkeypatch):
    """Axes carry labels, no axes title or suptitle is baked in, and cost axes name seconds."""
    seen = []                                                            # figures handed to savefig
    original = matplotlib.figure.Figure.savefig                          # real method

    def spy(self, *args, **kwargs):                                      # record the figure, then save as usual
        seen.append(self)                                                # keep it
        return original(self, *args, **kwargs)                           # real save
    monkeypatch.setattr(matplotlib.figure.Figure, "savefig", spy)        # install
    FIGURE_CALLS[name](tables, tmp_path / name)                          # call
    assert seen, "figure was never saved"                                # at least one save
    for fig in seen:                                                     # every saved figure
        assert fig._suptitle is None or fig._suptitle.get_text() == ""   # no suptitle
        main_axes = fig.axes[0]                                          # the plotting axes
        assert all(ax.get_title() == "" for ax in fig.axes)              # no axes titles
        assert main_axes.get_xlabel().strip() != "" and main_axes.get_ylabel().strip() != ""  # both axes labelled
    if name in ("cost_by_arm", "cost_components", "safety_vs_cost"):     # cost on the y axis (x for safety_vs_cost)
        labels = " ".join(a.get_xlabel() + " " + a.get_ylabel() for a in seen[0].axes).lower()  # all label text
        assert "(s)" in labels or "seconds" in labels                    # unit stated


def test_cost_by_arm_one_arm_one_tau(tmp_path):
    """A summary with a single arm and tau still draws."""
    one = stats.arm_summary(pd.DataFrame([r for r in make_rows() if r["arm"] == "E" and r["tau"] == "0.9"]), n_boot=50)  # one row
    pdf, png = figures.cost_by_arm(one, tmp_path / "one")                # call
    assert Path(pdf).exists() and Path(png).exists()                     # drawn


def test_figures_raise_value_error_on_empty_input(tables, tmp_path):
    """Empty data is an error with a clear type, not a blank figure."""
    empty = tables["summary"].iloc[0:0]                                  # no rows
    with pytest.raises(ValueError):                                      # cost_by_arm
        figures.cost_by_arm(empty, tmp_path / "e1")
    with pytest.raises(ValueError):                                      # safety_vs_cost
        figures.safety_vs_cost(empty, tmp_path / "e2")
    with pytest.raises(ValueError):                                      # reliability with no arms
        figures.reliability_diagram({}, tmp_path / "e3")
    with pytest.raises(ValueError):                                      # heatmap
        figures.per_fault_heatmap(tables["per_fault"].iloc[0:0], "0.9", tmp_path / "e4")
    assert not list(tmp_path.glob("e*"))                                 # nothing written
    assert plt.get_fignums() == []                                       # nothing left open


def test_cost_components_and_heatmap_unknown_tau(tables, tmp_path):
    """A tau absent from the data raises ValueError."""
    with pytest.raises(ValueError):                                      # components
        figures.cost_components(tables["summary"], "0.123", tmp_path / "x1")
    with pytest.raises(ValueError):                                      # heatmap
        figures.per_fault_heatmap(tables["per_fault"], "0.123", tmp_path / "x2")


def test_cost_components_accepts_float_tau(tables, tmp_path):
    """tau 0.9 (float) selects the same rows as '0.9'."""
    pdf, _ = figures.cost_components(tables["summary"], 0.9, tmp_path / "f")  # float tau
    assert Path(pdf).exists()                                            # drawn


def test_replay_vs_live_plot_empty_comparison_raises(tables, tmp_path):
    """No comparison rows means nothing to plot: ValueError."""
    with pytest.raises(ValueError):                                      # empty
        figures.replay_vs_live_plot(tables["rvl"].iloc[0:0], tmp_path / "r")


# ================================================================ command line
def run_cli(results, out, *extra):                                       # call main() and return its exit code
    """Run the command in-process with absolute paths."""
    return main(["--results", str(results), "--out", str(out), "--n-boot", "200", *extra])  # small bootstrap for speed


TABLE_NAMES = ["arm_summary", "per_fault_summary", "planned_comparisons"]  # tables that need only incidents_replay.csv
FIGURE_NAMES = ["cost_by_arm", "cost_components", "safety_vs_cost", "per_fault_heatmap"]  # figures that need only incidents_replay.csv


def test_cli_minimal_run_writes_tables_figures_summary(tmp_path, capsys):
    """Only incidents_replay.csv: exit 0; tables as .csv and .tex, figures as .pdf and .png, summary.json; optional parts skipped with a note."""
    res = write_results(tmp_path / "results")                            # replay only
    out = tmp_path / "out"                                               # separate output folder
    assert run_cli(res, out) == 0                                        # success
    for t in TABLE_NAMES:                                                # each table in both formats
        assert (out / "tables" / f"{t}.csv").stat().st_size > 0 and (out / "tables" / f"{t}.tex").stat().st_size > 0, t
    for f in FIGURE_NAMES:                                               # each figure in both formats
        assert (out / "figures" / f"{f}.pdf").stat().st_size > 0 and (out / "figures" / f"{f}.png").stat().st_size > 0, f
    assert (out / "summary.json").stat().st_size > 0                     # headline numbers
    printed = capsys.readouterr().out + capsys.readouterr().err          # notes about skipped inputs
    assert "incidents_live.csv" in printed and "steps" in printed        # both optional inputs named in a note
    assert not (out / "tables" / "replay_vs_live.csv").exists()          # skipped
    assert not (out / "figures" / "replay_vs_live.pdf").exists() and not (out / "figures" / "reliability_diagram.pdf").exists()  # skipped


def test_cli_full_run_with_live_and_steps(tmp_path):
    """With live incidents and step files the calibration and replay-vs-live outputs appear too."""
    res = write_results(tmp_path / "results", with_live=True, with_steps=True)  # everything
    out = tmp_path / "out"                                               # output folder
    assert run_cli(res, out) == 0                                        # success
    for t in ["calibration", "reliability", "replay_vs_live"]:           # extra tables (calibration = per-arm ECE / Brier; reliability = binned table)
        assert (out / "tables" / f"{t}.csv").exists() and (out / "tables" / f"{t}.tex").exists(), t
    for f in ["reliability_diagram", "replay_vs_live"]:                  # extra figures
        assert (out / "figures" / f"{f}.pdf").exists() and (out / "figures" / f"{f}.png").exists(), f


def test_cli_tex_fragments_are_booktabs_tabulars(tmp_path):
    """Every .tex table is a booktabs fragment and has no unescaped underscore (column names such as cost_total_s)."""
    res = write_results(tmp_path / "results", with_live=True, with_steps=True)  # everything
    out = tmp_path / "out"                                               # output folder
    assert run_cli(res, out) == 0                                        # success
    tex_files = sorted((out / "tables").glob("*.tex"))                   # all fragments
    assert len(tex_files) >= 5                                           # the five or more tables
    for p in tex_files:                                                  # each fragment
        text = p.read_text(encoding="utf-8")                             # contents
        assert "\\toprule" in text and "\\midrule" in text and "\\bottomrule" in text, p.name  # booktabs rules
        assert "\\begin{tabular}" in text and "\\end{tabular}" in text, p.name  # a tabular
        assert "\\begin{document}" not in text, p.name                   # a fragment, not a document
        assert "_" not in text.replace("\\_", ""), p.name                # underscores escaped


def test_cli_arm_summary_csv_matches_stats(tmp_path):
    """tables/arm_summary.csv holds one row per (arm, tau) with the numbers of stats.arm_summary."""
    res = write_results(tmp_path / "results")                            # replay only
    out = tmp_path / "out"                                               # output folder
    assert run_cli(res, out) == 0                                        # success
    table = pd.read_csv(out / "tables" / "arm_summary.csv")              # written table
    assert len(table) == len(ARMS) * len(TAUS)                           # 5 arms x 2 taus
    raw = pd.read_csv(res / "incidents_replay.csv")                      # what the command read
    e = table[(table["arm"] == "E") & (table["tau"].astype(str) == "0.9")].iloc[0]  # arm E at 0.9
    want = raw[(raw["arm"] == "E") & (raw["tau"].astype(str) == "0.9")]["cost_total_s"].mean()  # direct mean
    assert e["cost_mean"] == pytest.approx(want) and e["n"] == len(FAULTS) * N_PER_FAULT  # mean and count


def test_cli_summary_json_headline_numbers(tmp_path):
    """summary.json is strict JSON and carries the headline numbers the report quotes."""
    res = write_results(tmp_path / "results", with_live=True, with_steps=True)  # everything
    out = tmp_path / "out"                                               # output folder
    assert run_cli(res, out) == 0                                        # success
    s = strict_json(out / "summary.json")                                # no NaN tokens allowed
    assert float(s["tau"]) == 0.9 and s["n_boot"] == 200                 # run settings recorded
    assert s["n_incidents"] == len(make_rows("replay"))                  # all replay incidents counted
    assert set(s["arm_summary"][0]) >= {"arm", "tau", "n", "cost_mean", "cost_lo", "cost_hi", "wrong_per_100_repairs"}  # list of row dicts
    assert len(s["arm_summary"]) == len(ARMS) * len(TAUS)                # all arm x tau rows
    names = [c["name"] for c in s["planned_comparisons"]]                # primary-tau comparisons
    assert names == ["E vs A", "E vs B", "E vs Ex3", "E vs Ex0.5"]       # D vs C absent: no C or D data
    assert all(c["mean_diff"] < 0 for c in s["planned_comparisons"])     # E is cheapest everywhere in the synthetic data
    assert isinstance(s["replay_vs_live"], list) and len(s["replay_vs_live"]) > 0  # live comparison present


def test_cli_calibration_uses_primary_tau_only(tmp_path):
    """Arm E calibration, by hand. At tau 0.9 every repair is right with belief .9 (rest .0125 each):
    ECE = |1 - .9| = .1 ; Brier = (1-.9)^2 + 8 * .0125^2 = .01 + .00125 = .01125.
    At tau 0.7 every repair is wrong with belief .5 on the wrong cause (others .0625, true cause included):
    ECE = .5 ; Brier = .5^2 + (.0625-1)^2 + 7 * .0625^2 = .25 + .87890625 + .02734375 = 1.15625.
    The summary pools only the primary tau, chosen with --tau."""
    res = write_results(tmp_path / "results", with_steps=True)           # replay + steps
    n_dec = len(FAULTS) * N_PER_FAULT                                    # E repair decisions per tau
    out9 = tmp_path / "out9"                                             # default tau 0.9
    assert run_cli(res, out9) == 0                                       # success
    cal9 = strict_json(out9 / "summary.json")["calibration"]["E"]        # arm E at 0.9
    assert cal9["ece"] == pytest.approx(0.1) and cal9["brier"] == pytest.approx(0.01125) and cal9["n_decisions"] == n_dec  # worked above
    out7 = tmp_path / "out7"                                             # explicit tau 0.7
    assert run_cli(res, out7, "--tau", "0.7") == 0                       # success
    s7 = strict_json(out7 / "summary.json")                              # summary
    assert float(s7["tau"]) == 0.7                                       # recorded
    cal7 = s7["calibration"]["E"]                                        # arm E at 0.7
    assert cal7["ece"] == pytest.approx(0.5) and cal7["brier"] == pytest.approx(1.15625) and cal7["n_decisions"] == n_dec  # worked above


def test_cli_replay_vs_live_in_summary_and_table(tmp_path):
    """Live incidents give one row per live (arm, fault) in the table, with an 'inside' flag."""
    res = write_results(tmp_path / "results", with_live=True)            # replay + live
    out = tmp_path / "out"                                               # output folder
    assert run_cli(res, out) == 0                                        # success
    table = pd.read_csv(out / "tables" / "replay_vs_live.csv")           # written table
    assert len(table) == 3 * len(FAULTS)                                 # arms A, B, E x three faults
    assert set(table.columns) >= {"arm", "fault_id", "live_mean", "replay_lo", "replay_hi", "inside"}  # columns


def test_cli_deterministic_outputs(tmp_path):
    """Two runs on the same input give byte-identical summary.json, CSV tables and figures."""
    res = write_results(tmp_path / "results", with_live=True, with_steps=True)  # everything
    a, b = tmp_path / "a", tmp_path / "b"                                # two output folders
    assert run_cli(res, a) == 0 and run_cli(res, b) == 0                 # two runs
    files = sorted(p.relative_to(a) for p in a.rglob("*") if p.is_file())  # every produced file
    assert files and files == sorted(p.relative_to(b) for p in b.rglob("*") if p.is_file())  # same file set
    for rel in files:                                                    # each one
        assert (a / rel).read_bytes() == (b / rel).read_bytes(), str(rel)  # same bytes


def test_cli_does_not_touch_the_results_folder(tmp_path):
    """With --out elsewhere, nothing under --results is created, changed or removed."""
    res = write_results(tmp_path / "results", with_live=True, with_steps=True)  # everything
    before = snapshot(res)                                               # sizes and times
    assert run_cli(res, tmp_path / "elsewhere") == 0                     # run
    assert snapshot(res) == before                                       # untouched


def test_cli_missing_replay_file_exits_2_with_message(tmp_path, capsys):
    """No incidents_replay.csv: exit code 2, a message naming the file, no traceback, no output folder content."""
    res = tmp_path / "results"                                           # folder exists, file does not
    res.mkdir()                                                          # empty folder
    assert run_cli(res, tmp_path / "out") == 2                           # clear failure code
    text = capsys.readouterr()                                           # captured output
    assert "incidents_replay.csv" in text.out + text.err                 # says what is missing
    assert "Traceback" not in text.out + text.err                        # no stack trace


def test_cli_missing_results_folder_exits_2(tmp_path):
    """A results folder that does not exist is the same clear failure."""
    assert run_cli(tmp_path / "nope", tmp_path / "out") == 2             # exit code 2


def test_cli_header_only_csv_exits_2(tmp_path, capsys):
    """A CSV with a header and no incidents is empty input: exit 2 and a message, no traceback."""
    res = tmp_path / "results"                                           # folder
    res.mkdir()                                                          # create
    pd.DataFrame(make_rows("replay")).iloc[0:0].to_csv(res / "incidents_replay.csv", index=False)  # header only
    assert run_cli(res, tmp_path / "out") == 2                           # exit code 2
    text = capsys.readouterr()                                           # captured output
    assert "Traceback" not in text.out + text.err and (text.out + text.err).strip() != ""  # a message, no trace


def test_cli_zero_byte_csv_exits_2(tmp_path, capsys):
    """A zero-byte file (a run that died before the header) is handled the same way."""
    res = tmp_path / "results"                                           # folder
    res.mkdir()                                                          # create
    (res / "incidents_replay.csv").write_bytes(b"")                      # zero bytes
    assert run_cli(res, tmp_path / "out") == 2                           # exit code 2
    assert "Traceback" not in capsys.readouterr().out                    # no trace


def test_cli_unknown_tau_exits_2_and_lists_available(tmp_path, capsys):
    """--tau 0.5 is not in the data: exit 2, and the message lists the thresholds that exist."""
    res = write_results(tmp_path / "results")                            # replay only
    assert run_cli(res, tmp_path / "out", "--tau", "0.5") == 2           # clear failure
    text = capsys.readouterr()                                           # captured output
    assert "0.9" in text.out + text.err and "0.7" in text.out + text.err  # available values named


def test_cli_partial_live_file_does_not_break_run(tmp_path):
    """A live file that holds only the header (E5 not started) is skipped with a note, exit 0."""
    res = write_results(tmp_path / "results")                            # replay only
    pd.DataFrame(make_rows("live", arms=["A"], taus=["0.9"], per_fault=1)).iloc[0:0].to_csv(res / "incidents_live.csv", index=False)  # header only
    assert run_cli(res, tmp_path / "out") == 0                           # still succeeds
    assert not (tmp_path / "out" / "tables" / "replay_vs_live.csv").exists()  # nothing to compare


def test_cli_module_entry_point_as_subprocess(tmp_path):
    """python -m analysis works as a command: exit 2 and a readable message on a missing input, exit 0 on good input."""
    bad = subprocess.run([sys.executable, "-m", "analysis", "--results", str(tmp_path / "none"), "--out", str(tmp_path / "o1")],  # missing input
                         cwd=REPO, capture_output=True, text=True, timeout=120)
    assert bad.returncode == 2 and "Traceback" not in bad.stderr + bad.stdout  # clear failure
    res = write_results(tmp_path / "results")                            # replay only
    good = subprocess.run([sys.executable, "-m", "analysis", "--results", str(res), "--out", str(tmp_path / "o2"), "--n-boot", "100"],  # good input
                          cwd=REPO, capture_output=True, text=True, timeout=300)
    assert good.returncode == 0, good.stderr                             # success
    assert (tmp_path / "o2" / "summary.json").exists()                   # output written


def test_analysis_readme_exists_and_has_no_assistant_mentions():
    """analysis/README.md exists, explains how to run the command, and (repo rule 6) never mentions an AI or assistant."""
    text = (REPO / "analysis" / "README.md").read_text(encoding="utf-8")  # the file
    assert "python -m analysis" in text and "summary.json" in text       # how to run, what comes out
    for word in ("claude", "anthropic", "assistant", "chatgpt", "gpt", "llm-generated", "ai-generated"):  # forbidden
        assert word not in text.lower(), word
    for p in (REPO / "analysis").glob("*.py"):                           # the code too
        body = p.read_text(encoding="utf-8").lower()                     # contents
        assert "claude" not in body and "anthropic" not in body and "chatgpt" not in body, p.name  # no mention
