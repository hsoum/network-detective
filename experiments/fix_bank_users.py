"""Correct recorded instances that are visible but list zero affected users (the ticket PC was not counted by the campaign)."""

from __future__ import annotations                                           # type hints may name classes defined further down
import argparse                                                              # command-line options
import json                                                                  # one JSON object per line
import os                                                                    # fsync after the append
import sys                                                                   # exit code
from pathlib import Path                                                     # file-system paths
from cost.bank_io import read_instances                                      # newest-wins reader, the same one every consumer uses

SCRIPT = "experiments/fix_bank_users.py"                                     # written into every corrected line as n_users_corrected_by


def corrections(bank_dir: str | Path) -> list[tuple[dict, dict]]:            # bank folder -> (current line, corrected line) pairs
    """Instances whose newest line is visible with n_users 0; the corrected line has n_users 1 (the ticket PC) and keeps the old value."""
    found = []                                                               # pairs to write
    for rec in read_instances(bank_dir):                                     # newest line of every instance
        if rec.get("visible") and int(rec.get("n_users", 0)) == 0:           # ticket seen as abnormal, yet nobody counted
            fixed = dict(rec)                                                # same fields as the recorded line
            fixed["n_users_recorded"] = rec["n_users"]                       # the value that was recorded, kept as evidence
            fixed["n_users"] = 1                                             # the ticket PC alone is the lower bound; the other PCs were measured ok
            fixed["n_users_corrected_by"] = SCRIPT                           # who changed it
            found.append((rec, fixed))                                       # one change
    return found                                                             # empty once corrected (idempotent: n_users is now 1)


def main(argv: list[str] | None = None) -> int:                              # command line: python -m experiments.fix_bank_users [--bank DIR] [--apply]
    """Print the corrections (dry run, default) or append them to instances.jsonl (--apply)."""
    ap = argparse.ArgumentParser(description="append a corrected line for visible instances recorded with n_users 0")  # -h text
    ap.add_argument("--bank", default="results/bank", help="bank folder (default results/bank)")  # where instances.jsonl is
    ap.add_argument("--apply", action="store_true", help="append the corrected lines (default: dry run, print only)")  # off by default
    args = ap.parse_args(argv)                                               # read the command line
    changes = corrections(args.bank)                                         # what would change
    for old, new in changes:                                                 # one line per change
        print(f"{old['instance_id']} ({old.get('split')}, seed {old.get('seed')}): n_users {old['n_users']} -> {new['n_users']}")  # exactly what changes
    print(f"{len(changes)} instance(s) {'corrected' if args.apply else 'would change (dry run, use --apply)'}")  # summary
    if args.apply and changes:                                               # write only when asked and needed
        with open(Path(args.bank) / "instances.jsonl", "a", encoding="utf-8") as f:  # append: the original lines stay untouched
            for _, new in changes:                                           # the corrected lines
                f.write(json.dumps(new) + "\n")                              # a later line replaces the earlier one for every reader
            f.flush()                                                        # hand it to the operating system ...
            os.fsync(f.fileno())                                             # ... and to the disk
    return 0                                                                 # success


if __name__ == "__main__":                                                   # `python -m experiments.fix_bank_users`
    sys.exit(main())                                                         # exit status from main
