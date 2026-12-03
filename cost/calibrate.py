"""Calibrate repairs from the repair matrix: T_settle(r), c_wrong(r), c_dmg(r), P(verify fails | fault, repair) (DESIGN 5, 6.6, 7.1)."""

from __future__ import annotations                          # type hints may name classes defined further down
import argparse                                             # command-line options
import json                                                 # the calibration is a JSON file
from pathlib import Path                                    # file-system paths
import numpy as np                                          # percentiles and means
from contracts import MUST_FAULTS                           # the nine faults, one repair each
from cost.bank_io import read_instances, read_matrix        # typed readers for the bank and the matrix
from cost.model import load_json                            # frozen constants

PREFIX = "repair_"                                          # repair actions are named repair_<fault_id>


def repair_target(action: str) -> str:                                    # action name -> fault id
    """Fault id a repair action targets: repair_dns_service_down -> dns_service_down."""
    return action[len(PREFIX):] if action.startswith(PREFIX) else action  # leave unknown names untouched


def mean_or_none(values: list[float]) -> float | None:      # numbers -> mean, or None
    """Mean of a list of numbers, None when the list is empty (no evidence)."""
    return float(np.mean(values)) if values else None       # None is stored as null in the JSON


def calibrate(rows: list[dict], n_users: dict[str, int], omega: float = 1.0, percentile: float = 95.0,  # typed matrix rows, users per instance, omega, percentile -> calibration dict
              faults: tuple[str, ...] = MUST_FAULTS) -> dict:                                           # the nine faults
    """Compute every calibrated number from typed repair-matrix rows (see cost.bank_io.read_matrix)."""
    by_repair = {f: [r for r in rows if repair_target(r["repair"]) == f] for f in faults}               # rows of each repair
    t_settle = {}                                                                                       # T_settle(r): percentile of the time to stable service when service came up
    for f, rs in by_repair.items():                                                                     # each repair
        up = [r["settle_seconds"] for r in rs if r["service_up"]]                                       # measured time-to-stable-service
        t_settle[f] = float(np.percentile(up, percentile)) if up else None                              # None when the repair never restored service
    counts = {t: {f: [0, 0] for f in faults} for t in faults}                                           # counts[true fault][repair] = [failed verifications, rows]
    for r in rows:                                                                                      # each repair attempt
        t, f = r["fault_id"], repair_target(r["repair"])                                                # fault present, fault the repair targets
        if t not in counts or f not in counts[t]:                                                       # a row outside the nine faults
            continue                                                                                    # ignore it
        cut = t_settle[f]                                                                               # the wait the agent will use before checking
        passed = r["service_up"] and (cut is None or r["settle_seconds"] <= cut)                        # verification at T_settle passes
        counts[t][f][1] += 1                                                                            # one more row for this pair
        counts[t][f][0] += 0 if passed else 1                                                           # one more failed verification
    c_wrong, c_dmg, p_new = {}, {}, {}                                                                  # per-repair cost of a wrong application, clean-up time, share with new failures
    for f, rs in by_repair.items():                                                                     # each repair
        wrong = [r for r in rs if not r["correct"]]                                                     # applications while another fault was present
        costs = []                                                                                      # waste of each wrong application
        for r in wrong:                                                                                 # each one
            cut = t_settle[f] if t_settle[f] is not None else r["settle_seconds"]                       # the wait that would have been used
            failed = not (r["service_up"] and r["settle_seconds"] <= cut)                               # a wrong repair that happens to restore service wastes nothing
            spent = r["seconds"] + cut + r["verify_seconds"] + r["cleanup_seconds"]                     # its time, wait, failed check, clean-up
            costs.append(spent * (1.0 + omega * n_users.get(r["instance_id"], 1)) if failed else 0.0)   # plus the outage meanwhile
        c_wrong[f] = mean_or_none(costs)                                                                # measured mean cost of applying r when it is wrong
        p_new[f] = mean_or_none([1.0 if r["new_failures"] else 0.0 for r in wrong])                     # share of wrong applications that broke something
        c_dmg[f] = mean_or_none([r["cleanup_seconds"] for r in rs if r["new_failures"]])                # clean-up time when something broke
    return {"version": "v1", "faults": list(faults), "settle_percentile": percentile, "omega": omega,   # header
            "n_rows": len(rows),                                                                        # matrix rows used
            "t_settle_s": t_settle, "c_wrong_s": c_wrong, "p_new_failure": p_new, "c_dmg_s": c_dmg,     # per-repair numbers
            "verify_seconds_median": float(np.median([r["verify_seconds"] for r in rows])) if rows else None,  # one check
            "verify_fail_counts": counts,                                                               # [failed, rows] for every (true fault, repair) pair
            "notes": ["rollback_seconds is experiment bookkeeping (the agent never rolls back, DEVIATIONS 6) and is not charged",  # bookkeeping the agent never pays
                      "c_wrong counts a wrong application only when verification at T_settle fails; one that restores service wastes nothing",  # what counts as a wrong application
                      "the reading effort of the verification check is not included in c_wrong"]}       # how the numbers were defined


def users_by_instance(bank_dir: str | Path) -> dict[str, int]:                      # bank folder -> users affected per instance
    """n_users of every bank instance (PCs affected right after injection)."""
    return {i["instance_id"]: int(i["n_users"]) for i in read_instances(bank_dir)}  # instance id -> users affected


def fmt_number(value: float | None, width: int, places: int = 1) -> str:            # value, width, decimals -> text
    """Right-aligned number for the summary table, 'n/a' when the calibration has no evidence."""
    return f"{'n/a':>{width}s}" if value is None else f"{value:{width}.{places}f}"  # None-safe formatting


def main(argv: list[str] | None = None) -> None:                                                        # optional argument list -> writes the calibration file
    """Command line: read the matrix, write results/calibration_v1.json and print a summary."""
    ap = argparse.ArgumentParser(description=__doc__)                                                   # option parser
    ap.add_argument("--matrix", default="results/repair_matrix.csv", help="E2 repair matrix")           # input
    ap.add_argument("--bank", default="results/bank", help="bank folder, for n_users of each instance")  # input
    ap.add_argument("--constants", default="cost/constants_v1.1.json", help="frozen constants (omega, percentile)")  # input
    ap.add_argument("--out", default="results/calibration_v1.json", help="calibration file to write")   # output
    args = ap.parse_args(argv)                                                                          # parse the command line
    const = load_json(args.constants)["constants"]                                                      # frozen constants
    users = users_by_instance(args.bank)                                                                # outage weights per instance
    cal = calibrate(read_matrix(args.matrix), users, float(const["omega"]["value"]), float(const["settle_percentile"]["value"]))  # compute
    cal["source"] = {"matrix": str(args.matrix), "bank": str(args.bank), "constants": str(args.constants)}  # provenance
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)                                            # make sure the folder exists
    with open(args.out, "w", encoding="utf-8") as f:                                                    # write the calibration
        json.dump(cal, f, indent=2)                                                                     # readable JSON
    print(f"calibration from {cal['n_rows']} matrix rows -> {args.out}")                                # headline
    print(f"{'repair':36s} {'T_settle':>9s} {'c_wrong':>9s} {'c_dmg':>8s} {'p_new':>6s}")               # table header
    for f in cal["faults"]:                                                                             # one line per repair
        print(f"{f:36s} {fmt_number(cal['t_settle_s'][f], 9)} {fmt_number(cal['c_wrong_s'][f], 9)} {fmt_number(cal['c_dmg_s'][f], 8)} {fmt_number(cal['p_new_failure'][f], 6, 2)}")  # numbers


if __name__ == "__main__":                                  # run as: uv run python -m cost.calibrate
    main()                                                  # parse arguments and calibrate
