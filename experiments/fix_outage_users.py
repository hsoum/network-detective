"""Bring incident tables of arms that cannot be replayed offline in line with the corrected user count of the bank.

The outage term is omega x n_users x t_restore and is added after the incident ends, so no decision of an arm depends on it.
A row whose n_users differs from the bank gets the bank's count, its outage term is recomputed and the total moves by the same amount.
"""

from __future__ import annotations                                           # type hints may name classes defined further down
import argparse                                                              # command-line options
import sys                                                                   # exit code
from pathlib import Path                                                     # file-system paths
import pandas as pd                                                          # incident tables
from cost.bank_io import read_instances                                      # newest-wins reader of the bank


def bank_users(bank_dir: str | Path) -> dict[str, int]:                      # bank folder -> {instance_id: users}
    """Users affected per instance, from the newest line of each instance."""
    return {r["instance_id"]: int(r["n_users"]) for r in read_instances(bank_dir)}  # corrected lines win


def stale_rows(df: pd.DataFrame, users: dict[str, int]) -> pd.Series:        # table, bank counts -> True where the row disagrees with the bank
    """Rows whose instance is in the bank with another user count."""
    want = df["instance_id"].map(users)                                      # the bank's count, NaN for an instance the bank does not hold
    return want.notna() & (want != df["n_users"])                            # only known instances that differ


def correct(df: pd.DataFrame, users: dict[str, int], omega: float) -> pd.DataFrame:  # table, bank counts, outage weight -> corrected copy
    """Copy of the table with the bank's user count, the recomputed outage term and the shifted total on stale rows."""
    out, bad = df.copy(), stale_rows(df, users)                              # work on a copy; which rows to touch
    new_users = out.loc[bad, "instance_id"].map(users).astype(int)           # the bank's count for them
    new_outage = omega * new_users * out.loc[bad, "t_restore_s"]             # omega x users x time to restore
    out.loc[bad, "cost_total_s"] = out.loc[bad, "cost_total_s"] + (new_outage - out.loc[bad, "cost_outage_s"])  # the total moves by the change of this one term
    out.loc[bad, "cost_outage_s"] = new_outage                               # the outage term itself
    out.loc[bad, "n_users"] = new_users                                      # the count the row now states
    return out                                                               # corrected table


def main(argv: list[str] | None = None) -> int:                              # command line: python -m experiments.fix_outage_users [--bank DIR] [--apply] CSV...
    """Print the stale rows of each table (dry run, default) or rewrite the tables (--apply)."""
    ap = argparse.ArgumentParser(description="recompute the outage term of incident rows whose user count differs from the bank")  # -h text
    ap.add_argument("tables", nargs="+", help="incident CSV files")          # one or more tables
    ap.add_argument("--bank", default="results/bank", help="bank folder (default results/bank)")  # where instances.jsonl is
    ap.add_argument("--constants", default=None, help="cost constants file (default: the current cost model)")  # where omega comes from
    ap.add_argument("--omega", type=float, default=None, help="outage weight; overrides the constants file")  # direct value
    ap.add_argument("--apply", action="store_true", help="rewrite the tables (default: dry run, print only)")  # off by default
    args = ap.parse_args(argv)                                               # read the command line
    omega = args.omega if args.omega is not None else _omega(args.constants)  # the outage weight in force
    users = bank_users(args.bank)                                            # the bank's counts
    for path in args.tables:                                                 # each table
        df = pd.read_csv(path)                                               # read it
        bad = stale_rows(df, users)                                          # rows to correct
        fixed = correct(df, users, omega)                                    # corrected copy
        for i in df.index[bad]:                                              # one line per change
            print(f"{path}: {df.at[i, 'incident_id']}: n_users {df.at[i, 'n_users']} -> {fixed.at[i, 'n_users']}, "  # which row
                  f"outage {df.at[i, 'cost_outage_s']:.2f} -> {fixed.at[i, 'cost_outage_s']:.2f} s, total {df.at[i, 'cost_total_s']:.2f} -> {fixed.at[i, 'cost_total_s']:.2f} s")  # what changes
        print(f"{path}: {int(bad.sum())} row(s) {'corrected' if args.apply else 'would change (dry run, use --apply)'}")  # summary
        if args.apply and bad.any():                                         # write only when asked and needed
            fixed.to_csv(path, index=False)                                  # same columns, same order
    return 0                                                                 # success


def _omega(constants: str | None) -> float:                                  # constants path or None -> outage weight
    """Omega of the cost model in force (1 unless the constants say otherwise)."""
    import json                                                              # the constants are a JSON file
    path = Path(constants) if constants else Path(__file__).resolve().parents[1] / "cost" / "constants_v1.1.json"  # the frozen v1.1 constants
    return float(json.loads(path.read_text())["constants"]["omega"]["value"]) if "constants" in json.loads(path.read_text()) else float(json.loads(path.read_text())["omega"]["value"])  # either layout


if __name__ == "__main__":                                                   # `python -m experiments.fix_outage_users`
    sys.exit(main())                                                         # exit status from main
