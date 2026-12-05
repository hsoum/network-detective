"""Command line: python -m analysis --results results --out results/analysis [--tau 0.9] [--n-boot 10000] [--extra DIR:ARM=LABEL,...]."""

from __future__ import annotations                                       # type hints may name classes defined further down
import argparse                                                          # command-line options
import json                                                              # summary.json and step lines
import sys                                                               # exit code and error output
from pathlib import Path                                                 # file-system paths
import numpy as np                                                       # type checks when cleaning numbers
import pandas as pd                                                      # tables
from analysis import figures, stats                                      # the two modules we drive


def tex_escape(text: str) -> str:                                        # cell text -> LaTeX-safe text
    """Escape the characters LaTeX treats specially (underscores above all)."""
    for ch in ("&", "%", "$", "#", "_", "{", "}"):                       # characters to protect
        text = text.replace(ch, "\\" + ch)                               # put a backslash in front
    return text                                                          # safe text


def tex_cell(value) -> str:                                              # one table value -> text
    """Format a value: floats with two decimals, missing as a dash, everything else as text."""
    if isinstance(value, (bool, np.bool_)):                              # flags before numbers, bool is an int
        return "yes" if value else "no"                                  # words
    if isinstance(value, (int, np.integer)):                             # whole numbers
        return str(int(value))                                           # plain
    if isinstance(value, (float, np.floating)):                          # decimals
        return "--" if np.isnan(value) else f"{value:.2f}"               # two decimals or a dash
    return tex_escape(str(value))                                        # text


def write_table(df: pd.DataFrame, base: Path) -> None:                   # table, path without suffix -> .csv and .tex
    """Write the table as CSV and as a LaTeX booktabs tabular fragment."""
    base.parent.mkdir(parents=True, exist_ok=True)                       # create the folder
    df.to_csv(base.with_suffix(".csv"), index=False)                     # the data
    spec = "".join("r" if pd.api.types.is_numeric_dtype(df[c]) else "l" for c in df.columns)  # numbers right, text left
    lines = ["\\begin{tabular}{" + spec + "}", "\\toprule", " & ".join(tex_escape(str(c)) for c in df.columns) + " \\\\", "\\midrule"]  # header
    for row in df.itertuples(index=False):                               # each data row
        lines.append(" & ".join(tex_cell(v) for v in row) + " \\\\")     # cells joined
    lines += ["\\bottomrule", "\\end{tabular}"]                          # close
    base.with_suffix(".tex").write_text("\n".join(lines) + "\n", encoding="utf-8")  # the fragment


def clean(obj):                                                          # any structure -> JSON-safe structure
    """Replace NaN and infinity by None and numpy types by Python ones, so the file is strict JSON."""
    if isinstance(obj, dict):                                            # mapping
        return {str(k): clean(v) for k, v in obj.items()}                # clean the values
    if isinstance(obj, (list, tuple)):                                   # sequence
        return [clean(v) for v in obj]                                   # clean the items
    if isinstance(obj, (bool, np.bool_)):                                # flag
        return bool(obj)                                                 # plain bool
    if isinstance(obj, (int, np.integer)):                               # whole number
        return int(obj)                                                  # plain int
    if isinstance(obj, (float, np.floating)):                            # decimal
        return None if not np.isfinite(obj) else float(obj)              # NaN becomes null
    return obj                                                           # text and None


def read_csv_or_none(path: Path):                                        # path -> frame, or None when absent, empty or header-only
    """Read an incidents file with tau as text; None if it is missing or holds no incident."""
    if not path.is_file():                                               # not there
        return None                                                      # absent
    try:                                                                 # a zero-byte file has no header at all
        df = pd.read_csv(path, dtype={"tau": str})                       # tau stays text
    except pd.errors.EmptyDataError:                                     # zero bytes
        return None                                                      # empty
    if len(df) == 0:                                                     # header only
        return None                                                      # empty
    df["tau"] = df["tau"].map(stats.tau_text)                            # one spelling per threshold
    return df                                                            # the incidents


def read_steps(folder: Path) -> list[dict]:                              # raw/steps/replay -> step dicts
    """All step lines of every <arm>.jsonl in the folder, in file-name order."""
    steps = []                                                           # collected records
    for p in sorted(folder.glob("*.jsonl")) if folder.is_dir() else []:  # each arm file
        for line in p.read_text(encoding="utf-8").splitlines():          # each JSON line
            if line.strip():                                             # skip blank lines
                steps.append(json.loads(line))                           # one StepRecord as a dict
    return steps                                                         # all of them


def calibration(steps: list[dict], replay: pd.DataFrame, tau: str):      # steps, incidents, primary tau -> (per-arm dict, reliability tables)
    """ECE, Brier score and reliability table per arm, pooling the repair decisions of the primary tau only."""
    result, tables = {}, {}                                              # outputs
    for arm in sorted({s["arm"] for s in steps}):                        # each arm in the step files
        rows = replay[(replay["tau"] == tau) & (replay["arm"] == arm)]   # this arm's incidents at the primary tau
        truth = dict(zip(rows["incident_id"], rows["fault_id"]))         # true fault of each of its incidents
        arm_steps = [s for s in steps if s["arm"] == arm]                # its steps
        conf, correct = stats.repair_decisions(arm_steps, truth)         # confidence and outcome of each repair
        if len(conf) == 0:                                               # this arm never repaired at this tau
            continue                                                     # nothing to score
        beliefs, true_index = stats.repair_beliefs(arm_steps, truth)     # for the Brier score
        result[arm] = {"ece": stats.ece(conf, correct), "brier": stats.brier_multiclass(beliefs, true_index), "n_decisions": int(len(conf))}  # scores
        tables[arm] = stats.reliability_table(conf, correct)             # binned data
    return result, tables                                                # both


H3_FIXED_ARMS = ["E", "Ex0.5", "Ex2", "Ex3"]                             # belief arms of H3 (A has E's belief; B is a tree, see README); extras are added after these


def ece_by_arm_tau(steps: list[dict], replay: pd.DataFrame, arms: list[str]) -> dict:  # steps, incidents, arms -> {(arm, tau): ECE}
    """ECE of the repair decisions of each arm at each threshold it ran at; arms without repairs at a threshold are left out."""
    out = {}                                                             # the map
    for arm in arms:                                                     # each belief arm
        arm_steps = [s for s in steps if s["arm"] == arm]                # its step lines
        if not arm_steps:                                                # no log for this arm
            continue                                                     # nothing to score
        for tau in sorted(set(replay[replay["arm"] == arm]["tau"])):     # each threshold it ran at
            rows = replay[(replay["tau"] == tau) & (replay["arm"] == arm)]  # incidents of this point
            truth = dict(zip(rows["incident_id"], rows["fault_id"]))     # their true faults
            conf, correct = stats.repair_decisions(arm_steps, truth)     # only repairs of these incidents count
            if len(conf):                                                # at least one repair
                out[(arm, tau)] = stats.ece(conf, correct)               # its calibration error
    return out                                                           # all points


def parse_extra(spec: str) -> tuple[Path, list[tuple[str, str]]]:        # "DIR:ARM=LABEL,..." -> (folder, [(arm, label)])
    """Split one --extra text; ValueError with a readable message when it is malformed."""
    folder, sep, pairs = spec.rpartition(":")                            # the folder is everything before the last colon
    if not sep or not folder.strip() or not pairs.strip():               # no colon, or one side empty
        raise ValueError(f"--extra {spec!r}: expected DIR:ARM=LABEL[,ARM=LABEL...]")  # say what is expected
    out = []                                                             # (arm, label) pairs
    for item in pairs.split(","):                                        # each ARM=LABEL
        arm, eq, label = item.partition("=")                             # split at the equals sign
        if not eq or not arm.strip() or not label.strip():               # missing part
            raise ValueError(f"--extra {spec!r}: {item!r} is not ARM=LABEL")  # name the bad item
        out.append((arm.strip(), label.strip()))                         # keep
    return Path(folder.strip()), out                                     # folder and pairs


def load_extras(specs: list[str], known: set) -> tuple[pd.DataFrame, list[dict], list[str]]:  # specs, main arm names -> (rows, steps, labels)
    """Read every --extra folder; rows and step lines come back under their new labels. ValueError on any problem, before anything is written."""
    frames, steps, labels = [], [], []                                   # collected pieces and labels in the order given
    for spec in specs:                                                   # each --extra
        folder, pairs = parse_extra(spec)                                # parse it
        if not folder.is_dir():                                          # folder missing
            raise ValueError(f"--extra {spec!r}: folder {folder} does not exist")  # say which
        table = read_csv_or_none(folder / "incidents_replay.csv")        # its incidents
        if table is None:                                                # missing or empty
            raise ValueError(f"--extra {spec!r}: {folder / 'incidents_replay.csv'} is missing or holds no incidents")  # say which
        folder_steps = read_steps(folder / "raw" / "steps" / "replay")   # its step logs, if any
        for arm, label in pairs:                                         # each requested arm
            if arm not in set(table["arm"]):                             # the folder has no such arm
                raise ValueError(f"--extra {spec!r}: arm {arm} is not in {folder / 'incidents_replay.csv'} (it has: {', '.join(sorted(set(table['arm'])))})")  # list them
            if label in known or label in labels:                        # name already taken
                raise ValueError(f"--extra {spec!r}: label {label} is already used by another arm")  # no silent merging
            labels.append(label)                                         # reserve the label
            frames.append(table[table["arm"] == arm].assign(arm=label))  # its incidents under the new name
            steps += [{**s, "arm": label} for s in folder_steps if s["arm"] == arm]  # its steps under the new name
    return (pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()), steps, labels  # all pieces


def hypothesis_table(hyp: dict) -> pd.DataFrame:                         # verdict blocks -> one row per hypothesis
    """H0..H4 with the statement, the rule in short, the verdict and the numbers behind it."""
    def f(x):                                                            # number -> short text
        """Two decimals, or a dash for missing."""
        return "--" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:.2f}"  # text
    h0, h1, h2, h3 = hyp["H0"], hyp["H1"], hyp["H2"], hyp["H3"]          # the four computed blocks
    e0 = "; ".join(f"{c['name']} {f(c['mean_diff'])} [{f(c['lo'])}, {f(c['hi'])}] s" for c in h0["comparisons"])  # H0 numbers
    e1 = "; ".join(f"{r['arm']}@{r['tau']} {r['status']}" for r in h1["rows"] if r["arm"] in ("E", "Ex3"))  # H1 for the two named arms
    e2 = "; ".join(f"{a['arm']} {a['verdict']} {f(a['mean_diff'])} [{f(a['lo'])}, {f(a['hi'])}] s ({a['n_points']} pts)" for a in h2["arms"])  # H2 numbers
    e3 = f"rho {f(h3['rho'])} [{f(h3['lo'])}, {f(h3['hi'])}] over {h3['n_points']} points"  # H3 numbers
    rows = [("H0", "Information gain per cost is cheaper than cheapest-first (A) and the tree (B)", "interval of E-A and E-B below 0 at tau 0.9", h0["verdict"], e0),  # H0
            ("H1", "A calibrated belief keeps wrong repairs within 1 - tau", "E keeps at all four tau; Ex3 breaks at tau >= 0.9", h1["verdict"], e1),  # H1
            ("H2", "No free lunch: at equal wrong-repair rate E costs no more", "interpolated cost difference interval includes 0 or is below 0", h2["verdict"], e2),  # H2
            ("H3", "The promise gap grows with calibration error", "rho > 0 with bootstrap interval excluding 0", h3["verdict"], e3),  # H3
            ("H4", "Jev typed probabilities are better calibrated than verbalised ones", "pre-registered on the work-plan deck", hyp["H4"]["verdict"], hyp["H4"]["reason"])]  # H4
    return pd.DataFrame(rows, columns=["hypothesis", "statement", "rule", "verdict", "evidence"])  # the table


def main(argv: list[str] | None = None) -> int:                          # optional argument list -> exit code
    """Read the results folder, write tables, figures and summary.json; 2 for missing input or unknown tau."""
    ap = argparse.ArgumentParser(prog="python -m analysis", description=__doc__)  # option parser
    ap.add_argument("--results", default="results", help="folder holding incidents_replay.csv")  # input
    ap.add_argument("--out", default="results/analysis", help="folder for tables/, figures/ and summary.json")  # output
    ap.add_argument("--tau", default="0.9", help="primary threshold for comparisons, components, heatmap and calibration")  # primary tau
    ap.add_argument("--n-boot", type=int, default=stats.DEFAULT_N_BOOT, help="bootstrap resamples")  # resamples
    ap.add_argument("--extra", action="append", default=[], metavar="DIR:ARM=LABEL[,ARM=LABEL...]", help="add arms from another replay folder under new labels (repeatable)")  # extra arms
    args = ap.parse_args(argv)                                           # parse the command line
    results, out, tau = Path(args.results), Path(args.out), stats.tau_text(args.tau)  # paths and primary tau
    replay = read_csv_or_none(results / "incidents_replay.csv")          # the one required input
    if replay is None:                                                   # missing or empty
        print(f"error: {results / 'incidents_replay.csv'} is missing or holds no incidents", file=sys.stderr)  # say which file
        return 2                                                         # clear failure
    available = sorted(set(replay["tau"]))                               # thresholds in the data
    if tau not in available:                                             # the primary tau must exist
        print(f"error: tau {tau} is not in the data; available: {', '.join(available)}", file=sys.stderr)  # list what exists
        return 2                                                         # clear failure
    try:                                                                 # extras are checked before anything is written
        extra_rows, extra_steps, extra_labels = load_extras(args.extra, set(replay["arm"]))  # their incidents, steps and labels
    except ValueError as err:                                            # bad spec, missing folder, unknown arm, label collision
        print(f"error: {err}", file=sys.stderr)                          # say what is wrong
        return 2                                                         # clear failure
    if len(extra_rows):                                                  # something was added
        replay = pd.concat([replay, extra_rows], ignore_index=True)      # main arms first, extras after them
    nb = args.n_boot                                                     # shorthand
    arm_tab = stats.arm_summary(replay, nb)                              # one row per arm and tau
    fault_tab = stats.per_fault_summary(replay, nb)                      # one row per arm, tau and fault
    comps = stats.planned_comparisons(replay, tau, nb)                   # the planned comparisons at the primary tau
    comp_tab = pd.DataFrame(comps, columns=["name", "arm_x", "arm_y", "mean_diff", "lo", "hi", "n_pairs", "n_dropped", "wilcoxon_p", "p_holm"])  # as a table
    write_table(arm_tab, out / "tables" / "arm_summary")                 # always
    write_table(fault_tab, out / "tables" / "per_fault_summary")         # always
    write_table(comp_tab, out / "tables" / "planned_comparisons")        # always
    summary = {"tau": tau, "n_boot": nb, "seed": stats.DEFAULT_SEED, "n_incidents": len(replay),  # run settings
               "arm_summary": arm_tab.to_dict("records"), "planned_comparisons": comps, "extra_comparisons": [], "calibration": {}, "replay_vs_live": []}  # results
    if extra_labels:                                                     # a separate family, so the planned four are untouched
        extra = [{"name": f"E vs {lab}", "arm_x": "E", "arm_y": lab, **stats.paired_diff(replay, "E", lab, tau, n_boot=nb)} for lab in extra_labels]  # E against each label
        adjusted = stats.holm({c["name"]: c["wilcoxon_p"] for c in extra})  # Holm over this family only
        for c in extra:                                                  # attach adjusted values
            c["p_holm"] = adjusted[c["name"]]                            # adjusted p
        summary["extra_comparisons"] = extra                             # headline numbers
        write_table(pd.DataFrame(extra, columns=comp_tab.columns), out / "tables" / "extra_comparisons")  # the table
    figure_jobs = [("cost_by_arm", lambda p: figures.cost_by_arm(arm_tab, p)),  # figures that need only the replay file
                   ("cost_components", lambda p: figures.cost_components(arm_tab, tau, p)),
                   ("safety_vs_cost", lambda p: figures.safety_vs_cost(arm_tab, p)),
                   ("per_fault_heatmap", lambda p: figures.per_fault_heatmap(fault_tab, tau, p))]
    steps = read_steps(results / "raw" / "steps" / "replay") + extra_steps  # optional input: step logs, extras relabelled
    cal, rel = {}, {}                                                    # calibration results
    if steps:                                                            # logs exist
        try:                                                             # a bad repair name should not hide the other outputs
            cal, rel = calibration(steps, replay, tau)                   # scores per arm
        except ValueError as err:                                        # unknown repair name
            print(f"note: calibration skipped, {err}")                   # say why
    if cal:                                                              # something to report
        summary["calibration"] = cal                                     # headline numbers
        cal_tab = pd.DataFrame([{"arm": a, **v} for a, v in cal.items()])  # one row per arm
        rel_tab = pd.concat([t.assign(arm=a) for a, t in rel.items()], ignore_index=True)[["arm", "bin_lo", "bin_hi", "n", "mean_conf", "accuracy"]]  # long table
        write_table(cal_tab, out / "tables" / "calibration")             # ECE and Brier per arm
        write_table(rel_tab, out / "tables" / "reliability")             # binned data
        figure_jobs.append(("reliability_diagram", lambda p: figures.reliability_diagram(rel, p)))  # figure
    else:                                                                # nothing to calibrate
        print(f"note: no usable step logs under {results / 'raw' / 'steps' / 'replay'}; calibration and reliability skipped")  # name the input
    live = read_csv_or_none(results / "incidents_live.csv")              # optional input: live incidents
    if live is None:                                                     # absent or empty
        print(f"note: {results / 'incidents_live.csv'} is missing or empty; replay-vs-live skipped")  # name the file
    else:                                                                # compare
        rvl = stats.replay_vs_live(replay, live, tau, nb)                # live mean against replay interval
        if len(rvl) == 0:                                                # no common (arm, fault)
            print("note: incidents_live.csv shares no arm and fault with the replay at this tau; replay-vs-live skipped")  # say why
        else:                                                            # write
            summary["replay_vs_live"] = rvl.to_dict("records")           # headline numbers
            write_table(rvl, out / "tables" / "replay_vs_live")          # the table
            figure_jobs.append(("replay_vs_live", lambda p: figures.replay_vs_live_plot(rvl, p)))  # figure
    try:                                                                 # ECE per point needs step logs; a bad repair name must not hide the verdicts
        ece_map = ece_by_arm_tau(steps, replay, H3_FIXED_ARMS)           # the registered arms of H3 only: E and E x k
    except ValueError:                                                   # unknown repair name
        ece_map = {}                                                     # H3 then has too few points
    cl_comps = stats.clustered_planned(replay, tau, nb)                  # complementary analysis, added after the registered one
    cl_arms = [{"arm": a, "tau": t, **stats.clustered_arm_mean(replay, a, t, n_boot=nb)} for a, t in arm_tab[["arm", "tau"]].itertuples(index=False)]  # clustered cost interval per point
    n_inst = int(replay["instance_id"].nunique()) if "instance_id" in replay.columns else 0  # bank instances behind the replays
    summary["clustered"] = {"label": "Complementary analysis added after the registered one: bootstrap resamples bank instances, not replays; exploratory, the registered intervals above are unchanged",  # what it is
                            "unit": "bank instance (all replays of a drawn instance resampled together)", "n_instances": n_inst, "tau": tau,  # unit and size
                            "planned_comparisons": [{k: v for k, v in c.items() if k != "instance_diffs"} for c in cl_comps],  # headline numbers
                            "instance_diffs": {c["name"]: c["instance_diffs"] for c in cl_comps}, "arm_summary": cl_arms}  # per-instance differences and arm intervals
    write_table(pd.DataFrame([{k: v for k, v in c.items() if k != "instance_diffs"} for c in cl_comps], columns=["name", "arm_x", "arm_y", "mean_diff", "lo", "hi", "n_instances", "n_favour_x", "n_favour_y", "n_ties", "wilcoxon_p", "p_holm"]), out / "tables" / "clustered_comparisons")  # complementary table
    write_table(pd.DataFrame(cl_arms, columns=["arm", "tau", "n", "n_instances", "cost_mean", "lo", "hi"]), out / "tables" / "clustered_arm_summary")  # complementary table
    hyp = {"H0": stats.h0_cost(replay, tau="0.9", n_boot=nb), "H1": stats.h1_promise(replay), "H2": stats.h2_frontier(replay, n_boot=nb),  # verdicts at the frozen thresholds
           "H3": stats.h3_gap(replay, ece_map, n_boot=nb),               # correlation of ECE with the promise gap
           "H4": {"verdict": "not run: needs a model API key (DESIGN 11)", "reason": "Jev was not available; arms C and D on substitute models are exploratory (DEVIATIONS 21, 23)"}}  # pre-registered, not yet run
    h3_arms = sorted({p["arm"] for p in hyp["H3"].get("points", [])})   # arms behind the H3 points
    hyp["H3"]["n_independent_arms"] = len(h3_arms)                       # the points come from this many independent arms
    hyp["H3"]["dependence_note"] = (f"The {hyp['H3']['n_points']} (arm, tau) points are dependent: they reuse the same incidents across thresholds and arms, so the bootstrap over points understates uncertainty. Independent arms: {len(h3_arms)}. Treat the interval as descriptive.")  # explicit caveat
    summary["hypotheses"] = hyp                                          # headline verdicts
    if extra_labels:                                                     # the same correlation with the extra arms, reported apart
        try:                                                             # a bad repair name must not stop the run
            wide = stats.h3_gap(replay, ece_by_arm_tau(steps, replay, H3_FIXED_ARMS + extra_labels), n_boot=nb)  # exploratory: not the registered test
        except ValueError as err:                                        # unknown repair name
            wide = {"verdict": "not computed", "reason": str(err)}       # say why
        summary["h3_exploratory"] = {**wide, "arms": H3_FIXED_ARMS + extra_labels}  # which arms entered it
    write_table(hypothesis_table(hyp), out / "tables" / "hypotheses")    # H0..H4 in one table
    write_table(pd.DataFrame(hyp["H1"]["rows"]), out / "tables" / "h1_promise")  # the H1 detail
    for name, job in figure_jobs:                                        # draw every figure
        try:                                                             # one failure should not stop the rest
            job(out / "figures" / name)                                  # writes pdf and png
        except ValueError as err:                                        # nothing to draw
            print(f"note: figure {name} skipped, {err}")                 # say why
    (out / "summary.json").write_text(json.dumps(clean(summary), indent=2, allow_nan=False) + "\n", encoding="utf-8")  # strict JSON
    print(f"analysis written to {out}")                                  # where to look
    return 0                                                             # success


if __name__ == "__main__":                                               # run as: python -m analysis
    sys.exit(main())                                                     # exit code
