"""Likelihood tables P(label | fault) and median costs from the E1 bank; smoothing chosen by leave-one-instance-out (docs/DESIGN.md §7.1)."""

from __future__ import annotations                                   # type hints may name classes defined below
import argparse                                                      # command-line options
import json                                                          # tables_v1.json
import math                                                          # logarithm for the log-loss
import statistics                                                    # medians of time, lines, tokens, bytes
import sys                                                           # exit code
from collections import Counter                                      # label counts
from pathlib import Path                                             # file-system paths

from contracts import MUST_FAULTS                                    # the 9 hypotheses, in the order of belief vectors
from tools import catalog, store                                     # tool names and labels; bank file readers

ALPHAS = (0.1, 0.25, 0.5, 1.0)                                       # smoothing strengths tried (DESIGN §7.1)
TICKET_LABELS = ("no_address", "dns_fail", "connect_fail", "dns_slow", "slow")  # lab.UserCheck labels a ticket can carry: the first abnormal check is never "ok"
DEFAULT_OUT = "results/tables_v1.json"                               # where the CLI writes the tables


def smoothed(counts: Counter, labels: tuple[str, ...], alpha: float) -> list[float]:  # P(label | one fault) with additive smoothing, one value per label
    """P(label | one fault) with additive smoothing, one value per label."""
    total = sum(counts[label] for label in labels) + alpha * len(labels)  # observations plus the pseudo-counts
    return [(counts[label] + alpha) / total for label in labels]     # (count + alpha) / (N + alpha * number of labels)


def tally(visible: list[dict], runs: list[dict]) -> tuple[dict, dict, dict]:  # (tool -> instance -> label counts, instance -> ticket counts, instance -> fault)
    """Count labels per tool and instance, ticket labels per instance, and the fault of each instance."""
    fault_of = {i["instance_id"]: i["fault_id"] for i in visible}    # which fault each instance carries
    tool_counts = {t: {iid: Counter() for iid in fault_of} for t in catalog.TOOL_NAMES}  # one empty tally per (tool, instance)
    for r in runs:                                                   # every measured run
        if r["instance_id"] not in fault_of:                         # run of an instance outside the selection
            continue                                                 # not counted
        if r["label"] not in catalog.LABELS[r["tool"]]:              # a label the catalogue does not know: parser and bank disagree
            raise ValueError(f"unknown label {r['label']!r} for tool {r['tool']} in {r['instance_id']}")  # fail loudly
        tool_counts[r["tool"]][r["instance_id"]][r["label"]] += 1    # one more run with this label
    ticket_counts = {i["instance_id"]: Counter([i["ticket_label"]]) for i in visible}  # one ticket label per instance
    for iid, c in ticket_counts.items():                             # check the labels against the ticket set
        if next(iter(c)) not in TICKET_LABELS:                       # a visible instance must have an abnormal first check
            raise ValueError(f"ticket label {next(iter(c))!r} of {iid} is not an abnormal user-check label")  # fail loudly
    return tool_counts, ticket_counts, fault_of                      # per-instance tallies


def pool(per_instance: dict[str, Counter], fault_of: dict[str, str], fault: str, skip: str | None = None) -> Counter:  # sum the tallies of all instances of one fault
    """Sum the tallies of all instances of one fault, optionally leaving one out."""
    total = Counter()                                                # label -> count
    for iid, c in per_instance.items():                              # every instance
        if fault_of[iid] == fault and iid != skip:                   # same fault, and not the held-out instance
            total.update(c)                                          # add its counts
    return total                                                     # pooled counts for this fault


def loo_logloss(alpha: float, tool_counts: dict, ticket_counts: dict, fault_of: dict) -> float:  # mean -log P of each held-out instance under tables built from the others
    """Mean negative log-likelihood of each held-out instance under tables built from the others."""
    loss, n = 0.0, 0                                                 # summed log-loss and number of observations
    tables = [(tool_counts[t], catalog.LABELS[t]) for t in catalog.TOOL_NAMES] + [(ticket_counts, TICKET_LABELS)]  # every table, the ticket's included
    for held, fault in fault_of.items():                             # hold out one instance at a time
        for per_instance, labels in tables:                          # each tool, then the ticket
            probs = dict(zip(labels, smoothed(pool(per_instance, fault_of, fault, skip=held), labels, alpha)))  # this fault's column without the held-out instance
            for label, k in per_instance[held].items():              # label counts of the held-out runs
                loss -= k * math.log(probs[label])                   # each observation costs -log P(label | fault)
                n += k                                               # observations so far
    return loss / n if n else float("nan")                           # per observation; nan when there is nothing to hold out


def median_of(values: list[float], default: float = 0.0) -> float:  # median, or a default for an empty list
    """Median of a list, or a default when the list is empty."""
    return statistics.median(values) if values else default          # statistics.median raises on empty input


def build_tables(bank_dir: str = "results/bank", split: str = "tuning", alpha: float | None = None) -> dict:  # the tables the agents use (interfaces.md)
    """Build the likelihood tables and the median costs from the E1 bank (interfaces.md)."""
    if alpha is not None and alpha <= 0:                             # additive smoothing needs positive pseudo-counts
        raise ValueError("alpha must be positive")                   # refuse a zero or negative strength
    insts = [i for i in store.load_instances(Path(bank_dir)) if i["split"] == split and i["fault_id"] in MUST_FAULTS]  # instances of this split
    visible = [i for i in insts if i["visible"]]                     # invisible instances are excluded from the tables (DESIGN §3.5)
    ids = {i["instance_id"] for i in visible}                        # the instances that count
    runs = [r for r in store.load_runs(Path(bank_dir)) if r["instance_id"] in ids]  # their runs
    if not runs:                                                     # nothing to estimate from
        raise ValueError(f"no runs for split {split!r} in {bank_dir}")  # say where we looked
    tool_counts, ticket_counts, fault_of = tally(visible, runs)      # label counts per instance
    alpha_cv = {a: loo_logloss(a, tool_counts, ticket_counts, fault_of) for a in ALPHAS}  # leave-one-instance-out log-loss per candidate
    chosen = alpha if alpha is not None else min(ALPHAS, key=lambda a: alpha_cv[a])  # a given alpha wins; otherwise the best by cross-validation
    tools_out, runtime, n_runs = {}, {}, {}                          # per-tool tables, median times, run counts
    for tool in catalog.TOOL_NAMES:                                  # one table per tool
        labels = catalog.LABELS[tool]                                # rows of the table
        cols = [smoothed(pool(tool_counts[tool], fault_of, f), labels, chosen) for f in MUST_FAULTS]  # one column of probabilities per fault
        tools_out[tool] = {"labels": list(labels), "p": [[cols[j][i] for j in range(len(MUST_FAULTS))] for i in range(len(labels))]}  # p[i][j] = P(label i | fault j)
        secs = {f: [r["seconds"] for r in runs if r["tool"] == tool and fault_of[r["instance_id"]] == f] for f in MUST_FAULTS}  # run times per fault
        overall = median_of([s for v in secs.values() for s in v])   # fallback for a fault this tool has no run for
        runtime[tool] = {f: median_of(v, overall) for f, v in secs.items()}  # x_run(t | f), DESIGN §6.2
        n_runs[tool] = {f: len(v) for f, v in secs.items()}          # how many runs each median rests on
    ticket_cols = [smoothed(pool(ticket_counts, fault_of, f), TICKET_LABELS, chosen) for f in MUST_FAULTS]  # ticket probabilities per fault
    return {"faults": list(MUST_FAULTS), "alpha": chosen, "alpha_cv": alpha_cv,  # hypotheses, smoothing and its cross-validation
            "tools": tools_out,                                      # P(label | fault) per tool
            "ticket": {"labels": list(TICKET_LABELS), "p": [[ticket_cols[j][i] for j in range(len(MUST_FAULTS))] for i in range(len(TICKET_LABELS))]},  # P(ticket | fault)
            "runtime_median_s": runtime,                             # median seconds per (tool, fault)
            "lines_median": {t: median_of([r["lines"] for r in runs if r["tool"] == t]) for t in catalog.TOOL_NAMES},        # n(t), reading effort R2
            "tokens_median": {t: median_of([r["tokens"] for r in runs if r["tool"] == t]) for t in catalog.TOOL_NAMES},      # L_tok(t), reading effort R3
            "bytes_median": {t: median_of([r["bytes_sent"] for r in runs if r["tool"] == t]) for t in catalog.TOOL_NAMES},   # bytes sent, user impact (D3)
            "hops": {t: catalog.BY_NAME[t].hops for t in catalog.TOOL_NAMES},  # routers crossed, fixed by the design
            "n_runs": n_runs,                                        # runs behind each median and each column
            "n_instances": {f: sum(1 for i in visible if i["fault_id"] == f) for f in MUST_FAULTS},  # visible instances used per fault
            "invisible_excluded": {f: sum(1 for i in insts if i["fault_id"] == f and not i["visible"]) for f in MUST_FAULTS},  # instances no user would report
            "not_persisted": {f: sum(1 for i in visible if i["fault_id"] == f and not i["persisted"]) for f in MUST_FAULTS}}  # kept, but their later runs may show a healed network


def main(argv: list[str] | None = None) -> int:                      # uv run python -m tools.likelihood [--bank DIR] [--split tuning] [--alpha A] [--out FILE]
    """Command line: build the tables and write results/tables_v1.json."""
    ap = argparse.ArgumentParser(description="Build results/tables_v1.json from the E1 bank")  # -h text
    ap.add_argument("--bank", default="results/bank", help="bank folder with instances.jsonl and runs.jsonl.gz")  # input
    ap.add_argument("--split", default="tuning", help="split to estimate from (default tuning; scoring data must never be used)")  # DESIGN §7.1
    ap.add_argument("--alpha", type=float, default=None, help="smoothing strength; default: chosen by leave-one-instance-out")  # override for sensitivity runs
    ap.add_argument("--out", default=DEFAULT_OUT, help="output file (default results/tables_v1.json)")  # output
    args = ap.parse_args(argv)                                       # read the command line
    tables = build_tables(args.bank, args.split, args.alpha)         # estimate
    out = Path(args.out)                                             # target file
    out.parent.mkdir(parents=True, exist_ok=True)                    # create results/ if needed
    out.write_text(json.dumps(tables, indent=1) + "\n", encoding="utf-8")  # JSON turns the float keys of alpha_cv into strings
    print(f"alpha={tables['alpha']} (leave-one-instance-out log-loss {tables['alpha_cv']})")  # which smoothing won, and by how much
    print(f"visible instances per fault: {tables['n_instances']}")   # data behind the tables
    print(f"invisible instances excluded: {tables['invisible_excluded']}")  # DESIGN §3.5: counted, not used
    print(f"visible instances whose fault did not persist (kept): {tables['not_persisted']}")  # a healed fault makes later runs look healthy
    print(f"wrote {out}")                                            # where the tables went
    return 0                                                         # success


if __name__ == "__main__":                                           # `python -m tools.likelihood`
    sys.exit(main())                                                 # exit status from main
