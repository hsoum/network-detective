"""Build the page-width tables of the report from the analysis CSV files.

Usage: .venv/bin/python report/make_tables.py [--analysis results/analysis] [--out report/tables] [--tau 0.9]
The numbers are read, never recomputed: `python -m analysis` stays the only place where statistics are made.
"""
from __future__ import annotations                                       # type hints may use newer syntax
import argparse                                                          # command line
from pathlib import Path                                                 # paths
import pandas as pd                                                      # reads the CSV files


def arm_label(arm: str) -> str:                                          # arm name in the data -> arm name for readers
    """Ex0.5 becomes E×0.5; the other names are kept."""
    if arm.startswith("Ex"):                                             # a tempered version of arm E
        return r"E$\times$" + arm[2:]                                    # times sign in math mode
    return arm.replace("_", r"\_")                                       # underscores would break LaTeX


def num(value: float, digits: int = 1) -> str:                           # number -> text with a math-mode minus
    """Fixed decimals; a negative number gets a real minus sign."""
    text = f"{abs(value):.{digits}f}"                                    # the digits
    return "$-$" + text if value < 0 else text                           # hyphen replaced by a minus


def pct(rate: float) -> str:                                             # share between 0 and 1 -> percentage text
    """0.975 becomes 97.5\\%; an undefined share becomes a dash."""
    if pd.isna(rate):                                                    # nothing to divide by (an arm that never repaired)
        return "--"                                                      # a dash, not "nan"
    return f"{100 * rate:.1f}" + r"\%"                                   # one decimal


def p_text(p: float) -> str:                                             # p-value -> short text
    """Two decimals from 0.001 up, scientific notation below."""
    if p >= 0.001:                                                       # an ordinary size
        return f"{p:.2f}" if p >= 0.01 else f"{p:.3f}"                   # 0.92 or 0.004
    mantissa, exponent = f"{p:.0e}".split("e")                           # "5e-63" -> "5", "-63"
    return rf"${mantissa} \times 10^{{{int(exponent)}}}$"                # 5 x 10^-63


def wrap(columns: str, header: list[str], rows: list[list[str]], env: str = "tabular") -> str:  # column spec, header cells, body cells -> LaTeX
    """One booktabs table; `env` is tabular or tabularx."""
    begin = rf"\begin{{{env}}}" + (r"{\linewidth}" if env == "tabularx" else "") + "{" + columns + "}"  # opening line
    lines = [begin, r"\toprule", " & ".join(header) + r" \\", r"\midrule"]  # top rule and header
    lines += [" & ".join(cells) + r" \\" for cells in rows]              # one line per row
    lines += [r"\bottomrule", rf"\end{{{env}}}"]                         # bottom rule and closing line
    return "\n".join(lines) + "\n"                                       # the file content


def arm_table(summary: pd.DataFrame, tau: str) -> str:                   # arm_summary.csv, threshold -> LaTeX
    """One row per arm at one threshold: cost with its interval, tests, safety and outcome rates."""
    rows = summary[summary["tau"].astype(str) == str(tau)]               # the threshold asked for
    if rows.empty:                                                       # nothing to show
        raise ValueError(f"no rows at tau {tau} in the arm summary")     # say which threshold
    body = []                                                            # table body
    for r in rows.itertuples():                                          # one arm per row
        cost = f"{r.cost_mean:.1f} [{r.cost_lo:.1f}, {r.cost_hi:.1f}]"   # mean and interval
        body.append([arm_label(r.arm), cost, f"{r.tests_mean:.2f}", "--" if pd.isna(r.wrong_per_100_repairs) else f"{r.wrong_per_100_repairs:.1f}",  # arm, cost, tests, wrong repairs (dash when it never repaired)
                     pct(r.first_repair_correct_rate), pct(r.escalation_rate), pct(r.restored_rate)])  # three rates
    header = ["Arm", "Cost (s) [95\\% CI]", "Tests", "Wrong / 100", "First correct", "Escalated", "Restored"]  # column titles
    return wrap("llrrrrr", header, body)                                 # seven columns


def comparison_table(comparisons: pd.DataFrame, clustered: pd.DataFrame | None = None) -> str:  # planned_comparisons.csv, clustered_comparisons.csv -> LaTeX
    """One row per planned comparison: paired mean difference and interval, then the instance-level interval and counts when given, else pairs and adjusted p."""
    by_name = {} if clustered is None else {r.name: r for r in clustered.itertuples()}  # instance-level row of each comparison
    body = []                                                            # table body
    for r in comparisons.itertuples():                                   # one comparison per row
        x, y = r.name.split(" vs ")                                      # "E vs A" -> E, A
        diff = f"{num(r.mean_diff)} [{num(r.lo)}, {num(r.hi)}]"          # difference and interval
        if clustered is None:                                            # registered columns only
            body.append([f"{arm_label(x)} $-$ {arm_label(y)}", diff, str(int(r.n_pairs)), p_text(r.p_holm)])  # name, difference, pairs, p
            continue                                                     # next comparison
        k = by_name.get(r.name)                                          # its instance-level row, if any
        inst = f"[{num(k.lo)}, {num(k.hi)}]" if k is not None else "--"  # interval when instances are resampled
        counts = f"{int(k.n_favour_x)} / {int(k.n_favour_y)} / {int(k.n_ties)}" if k is not None else "--"  # first arm cheaper / second cheaper / tied
        body.append([f"{arm_label(x)} $-$ {arm_label(y)}", diff, inst, counts])  # name, difference, instance interval, counts
    if clustered is None:                                                # the four registered columns
        return wrap("llrl", ["Comparison", "Mean difference (s) [95\\% CI]", "Pairs", "Adjusted $p$"], body)  # four columns
    return wrap("llll", ["Comparison", "Mean difference (s) [95\\% CI over replays]", "95\\% CI over instances", "Instances: cheaper / dearer / tied"], body)  # four columns


def hypothesis_table(hyp: pd.DataFrame) -> str:                          # hypotheses.csv -> LaTeX
    """One row per hypothesis: identifier, verdict, evidence (wrapped)."""
    body = []                                                            # table body
    for r in hyp.itertuples():                                           # one hypothesis per row
        evidence = str(r.evidence).replace("@", " at ").replace("Ex", r"E$\times$").replace("%", r"\%").replace("_", r"\_")  # readable and LaTeX-safe
        body.append([r.hypothesis, str(r.verdict).split(":")[0], evidence])  # "not run: ..." keeps its first words
    return wrap("llX", ["ID", "Verdict", "Evidence"], body, env="tabularx")  # the evidence column wraps


def calibration_table(cal: pd.DataFrame) -> str:                         # calibration.csv -> LaTeX
    """One row per arm: expected calibration error, Brier score, number of repair decisions."""
    body = [[arm_label(r.arm), f"{r.ece:.3f}", f"{r.brier:.3f}", str(int(r.n_decisions))] for r in cal.itertuples()]  # four cells per arm
    return wrap("lrrr", ["Arm", "ECE", "Brier", "Repair decisions"], body)  # four columns


def main(argv: list[str] | None = None) -> int:                          # optional argument list -> exit code
    """Read the analysis tables and write the four report tables."""
    ap = argparse.ArgumentParser(description="page-width tables for the report")  # command line
    ap.add_argument("--analysis", default="results/analysis", help="folder written by python -m analysis")  # input
    ap.add_argument("--out", default="report/tables", help="folder for the .tex files")  # output
    ap.add_argument("--tau", default="0.9", help="threshold of the arm table")  # primary threshold
    args = ap.parse_args(argv)                                           # parse
    tables = Path(args.analysis) / "tables"                              # where the CSV files are
    out = Path(args.out)                                                 # where the .tex files go
    out.mkdir(parents=True, exist_ok=True)                               # make the folder
    made = {"arms.tex": arm_table(pd.read_csv(tables / "arm_summary.csv"), args.tau),  # arm summary at one threshold
            "comparisons.tex": comparison_table(pd.read_csv(tables / "planned_comparisons.csv"),  # planned comparisons ...
                                                pd.read_csv(tables / "clustered_comparisons.csv") if (tables / "clustered_comparisons.csv").exists() else None),  # ... with the instance-level columns when the analysis wrote them
            "hypotheses.tex": hypothesis_table(pd.read_csv(tables / "hypotheses.csv")),  # verdicts
            "calibration.tex": calibration_table(pd.read_csv(tables / "calibration.csv"))}  # calibration
    for name, text in made.items():                                      # write each file
        (out / name).write_text(text, encoding="utf-8")                  # LaTeX source
    print(f"{len(made)} tables written to {out}")                        # confirmation
    return 0                                                             # success


if __name__ == "__main__":                                               # run as a script
    raise SystemExit(main())                                             # exit code
