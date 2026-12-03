"""Leakage check (DESIGN 3.5 and 11): tuning data must not reach the scoring incidents, scoring data must not reach the tables."""

from __future__ import annotations                                           # type hints may name classes defined further down
import argparse                                                              # command-line options
import csv                                                                   # incidents file
import sys                                                                   # exit code
from collections import Counter                                              # tuning runs per (tool, fault)
from pathlib import Path                                                     # file-system paths
from cost.bank_io import find_bank_file, read_jsonl, read_matrix, read_runs  # bank and repair-matrix readers
from cost.model import load_json                                             # tables file

SCORING_SEED_FLOOR = 1000                                   # tuning seeds are 0-999, scoring seeds 1000 and above (DESIGN 3.5)


def incident_instances(incidents) -> set[str]:                        # incidents (list or CSV path) -> instance ids
    """Instance ids named by a list of incident dicts or by an incidents CSV (the instance_id column)."""
    if isinstance(incidents, (str, Path)):                            # a results/incidents_<mode>.csv file
        with open(incidents, newline="", encoding="utf-8") as f:      # read it
            return {row["instance_id"] for row in csv.DictReader(f)}  # distinct instance ids
    return {inc["instance_id"] for inc in incidents}                  # already a list of dicts


def find_leaks(bank_dir, tables_path=None, matrix_csv=None, incidents=None, allow_fresh=False) -> list[str]:  # bank, optional tables, matrix, incidents, live option -> messages
    """Return one message per leak found; an empty list means clean."""
    leaks: list[str] = []                                                                               # messages
    split: dict[str, str] = {}                                                                          # instance_id -> split recorded in instances.jsonl (the last line wins, as for every reader)
    for inst in read_jsonl(find_bank_file(bank_dir, "instances.jsonl")):                                # every raw line, re-runs included
        iid, sp, seed = inst["instance_id"], inst["split"], int(inst["seed"])                           # identity
        if iid in split and split[iid] != sp:                                                           # the same instance filed under two splits
            leaks.append(f"instance {iid} is recorded in two splits: {split[iid]} and {sp}")            # tuning and scoring overlap
        split[iid] = sp                                                                                 # remember
        if sp == "tuning" and seed >= SCORING_SEED_FLOOR:                                               # a scoring seed filed as tuning
            leaks.append(f"tuning instance {iid} has seed {seed} >= {SCORING_SEED_FLOOR} (scoring range)")  # inconsistent split
        if sp == "scoring" and seed < SCORING_SEED_FLOOR:                                               # a tuning seed filed as scoring
            leaks.append(f"scoring instance {iid} has seed {seed} < {SCORING_SEED_FLOOR} (tuning range)")  # inconsistent split
    tuning_runs: Counter = Counter()                                                                    # tuning runs per (tool, fault)
    wrong_split: set[str] = set()                                                                       # instances whose runs disagree with instances.jsonl
    for run in read_runs(bank_dir):                                                                     # every recorded run
        if run.get("split") != split.get(run["instance_id"]):                                           # the run's split differs from its instance's
            wrong_split.add(run["instance_id"])                                                         # report once per instance
        if split.get(run["instance_id"]) == "tuning":                                                   # runs of tuning instances build the tables
            tuning_runs[(run["tool"], run["fault_id"])] += 1                                            # count them
    for iid in sorted(wrong_split):                                                                     # one message per instance
        leaks.append(f"runs of instance {iid} carry a split different from instances.jsonl")            # inconsistent labels
    if tables_path is not None:                                                                         # check the likelihood tables
        for tool, per_fault in load_json(tables_path).get("n_runs", {}).items():                        # runs the tables say they used
            for fault, n in per_fault.items():                                                          # per fault
                if n > tuning_runs[(tool, fault)]:                                                      # more runs than the bank's tuning split holds
                    leaks.append(f"tables use {n} runs of {tool} under {fault} but the bank has only {tuning_runs[(tool, fault)]} tuning runs (scoring runs leaked in)")  # leak
    if matrix_csv is not None:                                                                          # check the repair matrix (it calibrates tau and the verification update)
        bad = {r["instance_id"] for r in read_matrix(matrix_csv) if split.get(r["instance_id"]) in ("scoring", "healthy")}  # non-tuning rows
        for iid in sorted(bad):                                                                         # one message per instance
            leaks.append(f"repair matrix has rows of {split[iid]} instance {iid}")                      # E2 must run on tuning instances only
    if incidents is not None:                                                                           # check the scoring incidents
        for iid in sorted(incident_instances(incidents)):                                               # each instance the incidents use
            if allow_fresh and iid not in split:                                                        # live validation: a new draw the bank never recorded
                continue                                                                                # no tuning data can come from it
            if split.get(iid) != "scoring":                                                             # anything but a scoring instance is a leak
                leaks.append(f"scoring incidents use instance {iid}, which is {split.get(iid, 'not in the bank')}")  # tuning, healthy or unknown
    return leaks                                                                                        # empty = clean


def existing(path) -> str | None:                           # path -> path, or None when the file is absent
    """The path if the file exists, else None (a file the campaign has not written yet is skipped)."""
    return str(path) if Path(path).exists() else None       # None means "skip this check"


def main(argv: list[str] | None = None) -> int:                                                         # optional argument list -> exit code
    """Command line: print every leak and return 1 if there is one."""
    ap = argparse.ArgumentParser(description=__doc__)                                                   # option parser
    ap.add_argument("--bank", default="results/bank", help="bank folder (instances.jsonl, runs.jsonl.gz)")  # input
    ap.add_argument("--tables", default="results/tables_v1.json", help="likelihood tables; skipped if the file is absent")  # input
    ap.add_argument("--matrix", default="results/repair_matrix.csv", help="repair matrix; skipped if the file is absent")  # input
    ap.add_argument("--incidents", default="results/incidents_replay.csv", help="scoring incidents; skipped if the file is absent")  # input
    args = ap.parse_args(argv)                                                                          # parse the command line
    leaks = find_leaks(args.bank, existing(args.tables), existing(args.matrix), existing(args.incidents))  # run every check
    for message in leaks:                                                                               # report
        print("LEAK:", message)                                                                         # one line each
    print(f"{len(leaks)} leak(s) found" if leaks else "no leakage found")                               # verdict
    return 1 if leaks else 0                                                                            # non-zero exit fails the run


if __name__ == "__main__":                                  # run as: uv run python -m experiments.check_leakage
    sys.exit(main())                                        # exit code 1 on a leak
