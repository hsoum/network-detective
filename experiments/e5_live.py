"""E5: live validation, arms A, B and E end to end on the real network, one fresh injection per (incident, arm) (DESIGN 8, row E5)."""

from __future__ import annotations                                       # type hints may name classes defined further down
import argparse                                                          # command-line options
import csv                                                               # incidents_live.csv
import dataclasses                                                       # fields of the result record
import shutil                                                            # removes the scratch folder of one attempt
import sys                                                               # exit code and error stream
import time                                                              # pauses and CPU clock
from pathlib import Path                                                 # file-system paths
from contracts import MUST_FAULTS, IncidentResult                        # the nine faults and the result row
from experiments.check_leakage import find_leaks                         # the run refuses to start on a leak
from faults.sampler import make_instance                                 # the incident sampler
from lab import ExecFailure                                              # a command that could not run in a lab host: a failed measurement, not a result

E5_SEED_BASE = 200000                                                    # above E4's seeds (about 154000), outside E1's ranges
LIVE_ARMS = ("A", "B", "E")                                              # arms that run live without a model API
TAUS = ("0.7", "0.8", "0.9", "0.95", "schedule")                         # the thresholds that exist
FRESH_PAUSE_S = 5.0                                                      # pause after a fresh session was started, seconds


def live_leaks(bank_dir, tables_path=None, matrix_csv=None, incidents=None) -> list[str]:  # same inputs as find_leaks -> messages
    """The leakage check for live runs: E5 draws new instances, so one that is absent from the bank is not a leak."""
    return find_leaks(bank_dir, tables_path, matrix_csv, incidents, allow_fresh=True)  # banked tuning or healthy instances are still refused


def plan_incidents(n_per_fault: int = 2, only=None) -> list[dict]:       # incidents per fault, optional fault filter -> incident dicts
    """n incidents of every fault (or of the faults in `only`); seed = base + 100 x fault index + repetition."""
    if n_per_fault < 1:                                                  # nothing to run
        raise ValueError(f"n_per_fault must be at least 1, got {n_per_fault}")  # say so
    wanted = list(only) if only else list(MUST_FAULTS)                   # all faults when no filter
    for fault in wanted:                                                 # check every name
        if fault not in MUST_FAULTS:                                     # not one of the nine
            raise ValueError(f"unknown fault {fault!r}; known faults: {list(MUST_FAULTS)}")  # name the culprit
    plan = []                                                            # incident dicts
    for index, fault in enumerate(MUST_FAULTS):                          # fixed fault order
        if fault not in wanted:                                          # filtered out
            continue                                                     # skip it, the index keeps its meaning
        for rep in range(n_per_fault):                                   # repetitions of this fault
            seed = E5_SEED_BASE + 100 * index + rep                      # the pairing key, also the instance seed
            spec = make_instance(fault, seed)                            # the sampler's draw
            plan.append({"fault_id": fault, "seed": seed, "instance_id": spec.instance_id, "ticket_pc": spec.ticket_pc})  # identity
    return plan                                                          # fault-major order


def read_done(csv_path: Path) -> set[tuple]:                             # incidents_live.csv -> finished (arm, tau, seed) keys
    """The resume keys already in the table; empty when the file does not exist."""
    if not csv_path.exists():                                            # first run
        return set()                                                     # nothing done
    with open(csv_path, newline="", encoding="utf-8") as f:              # the table written so far
        return {(r["arm"], r["tau"], r["seed"]) for r in csv.DictReader(f)}  # one key per row


def append_attempt(scratch: Path, out: Path, names: list[str]) -> None:  # scratch folder of run_batch, output folder, csv columns -> appends to the real files
    """Add the row and the step lines that run_batch wrote in `scratch` to the files in `out`."""
    target = out / "incidents_live.csv"                                  # the table
    fresh = not target.exists() or target.stat().st_size == 0            # header needed on the first row only
    with open(scratch / "incidents_live.csv", newline="", encoding="utf-8") as f:  # the single row of this attempt
        rows = list(csv.DictReader(f))                                   # as dicts
    with open(target, "a", newline="", encoding="utf-8") as f:           # append: old rows stay in place
        writer = csv.DictWriter(f, fieldnames=names)                     # one column per field
        if fresh:                                                        # new file
            writer.writeheader()                                         # header row
        writer.writerows(rows)                                           # the new row
    for src in (scratch / "raw" / "steps" / "live").glob("*.jsonl"):     # step log of the arm
        dst = out / "raw" / "steps" / "live" / src.name                  # the real step log
        dst.parent.mkdir(parents=True, exist_ok=True)                    # make sure the folder exists
        with open(dst, "a", encoding="utf-8") as f:                      # append
            f.write(src.read_text(encoding="utf-8"))                     # copy the lines


def run_e5(session_id, arms=LIVE_ARMS, tau="0.9", n_per_fault=2, out_dir="results", *, only=None, dry_run=False, model=None,  # session, arms, threshold, incidents per fault, folder, options
           make_lab=None, api=None, make_env=None, make_arms=None, sleep=time.sleep, cpu_clock=time.process_time,  # stand-ins for the lab, faults api, environment, arms, pause, clock
           result_cls=IncidentResult, leak_check=live_leaks, bank_dir="results/bank", tables_path=None, matrix_csv=None,  # result record, leakage check and its inputs
           calibration_path="results/calibration_v1.json", constants_path="cost/constants_v1.1.json") -> dict:  # model inputs used when no model is given
    """Check, then for every incident and every arm: inject, ticket, run the arm, reset. Returns plan, rows, invisible, failed, measurement_failed, measurement_retries, cleaned_by_reset, session_id."""
    arms = tuple(arms)                                                   # a fixed sequence
    if not arms or any(a not in LIVE_ARMS for a in arms):                # only A, B and E run live
        raise ValueError(f"arms must be a non-empty selection of {LIVE_ARMS}, got {arms}")  # refused before anything is written
    tau = str(tau)                                                       # thresholds are text
    if tau not in TAUS:                                                  # not a known threshold
        raise ValueError(f"tau must be one of {TAUS}, got {tau!r}")      # refused
    incidents = plan_incidents(n_per_fault, only)                        # the incidents, fault-major
    out = Path(out_dir)                                                  # output folder
    csv_path = out / "incidents_live.csv"                                # the table
    done = read_done(csv_path)                                           # resume keys
    plan = [{"arm": a, "tau": tau, "fault_id": inc["fault_id"], "seed": inc["seed"], "instance_id": inc["instance_id"],  # one attempt per incident and arm
             "done": (a, tau, str(inc["seed"])) in done} for inc in incidents for a in arms]  # incident-major, arms in the given order
    report = {"plan": plan, "rows": [], "invisible": {}, "failed": [], "measurement_failed": [], "measurement_retries": [], "cleaned_by_reset": [], "session_id": session_id}  # what the caller gets back
    if dry_run:                                                          # only show the plan
        return report                                                    # nothing is created or called
    leaks = leak_check(bank_dir, tables_path, matrix_csv, incidents)     # refuse to run on contaminated data
    if leaks:                                                            # tuning data reached the scoring side
        raise SystemExit("refusing to run, leak found:\n  " + "\n  ".join(leaks))  # stop
    todo = [p for p in plan if not p["done"]]                            # attempts still to run
    if not todo:                                                         # everything finished earlier
        return report                                                    # no lab, no file touched
    api = api or _real_api()                                             # the five faults/ calls
    make_lab = make_lab or _real_lab                                     # session id -> lab
    if model is None:                                                    # the real run builds the cost model
        model = _real_model(constants_path, bank_dir, tables_path, calibration_path)  # frozen constants, tables, calibration
    make_env = make_env or _real_env_factory(model)                      # lab, truth, ticket -> LiveEnv
    make_arms = make_arms or _real_arm_factory(model, bank_dir)          # names, tau -> arms
    arm_of = dict(zip(arms, make_arms(list(arms), tau)))                 # one arm object per name
    names = [f.name for f in dataclasses.fields(result_cls)]  # csv columns
    (out / "raw").mkdir(parents=True, exist_ok=True)                     # output folders
    log_file = out / "raw" / "e5_live.log"                               # progress file, appended to on every run

    def log(line: str) -> None:                                          # one progress line
        """Print the line and append it to the log file."""
        print(line, flush=True)                                          # for the person watching
        with open(log_file, "a", encoding="utf-8") as f:                 # append: a resumed run continues the same log
            f.write(line + "\n")                                         # keep it for the report

    lab = make_lab(session_id)                                           # the running lab
    for n, p in enumerate(todo, 1):                                      # every attempt, incident by incident
        spec = make_instance(p["fault_id"], p["seed"])                   # the same draw as in the plan
        gt, status = None, "ok"                                          # ground truth once injected, outcome word for the log
        broke = 0                                                        # new failures the agent left in this attempt
        envs = []                                                        # the environment of this attempt, kept to read its measurement retries
        try:                                                             # whatever happens, the fault is reset below
            gt = api.inject(lab, spec)                                   # break the network
            ticket = api.ticket(lab, spec.ticket_pc)                     # first abnormal user check, None when nobody would call
            if ticket is None:                                           # invisible fault
                status = "invisible"                                     # skipped and counted
                report["invisible"][p["fault_id"]] = report["invisible"].get(p["fault_id"], 0) + 1  # one more skipped attempt
            else:                                                        # visible: run the arm
                scratch = out / "raw" / "_attempt"                       # run_batch writes here
                shutil.rmtree(scratch, ignore_errors=True)               # start empty
                inc = {k: p[k] for k in ("fault_id", "seed", "instance_id")} | {"ticket_pc": spec.ticket_pc}  # incident dict for run_batch
                from agent.runner import run_batch                       # imported here so a dry run needs nothing
                rows = run_batch([arm_of[p["arm"]]], [tau], [inc], lambda _i: envs.append(make_env(lab, gt, ticket)) or envs[-1], model, "live", scratch,  # one arm, one incident
                                 result_cls=result_cls, cpu_clock=cpu_clock)  # the result row
                append_attempt(scratch, out, names)                      # add it to the real files
                shutil.rmtree(scratch, ignore_errors=True)               # clean up
                report["rows"].extend(rows)                              # reported to the caller
                broke = int(getattr(rows[-1], "new_failures", 0) or 0) if rows else 0  # repairs of this attempt that broke something
        except ExecFailure as e:                                         # a command could not run (docker, shell, exec timeout), also after the one retry
            status = f"MEASUREMENT FAILED {e!r}"                         # not a result and not an arm error: no row is written, the attempt is redone on resume
            report["measurement_failed"].append({"arm": p["arm"], "seed": p["seed"], "fault_id": p["fault_id"], "tool": getattr(e, "tool", ""),  # which attempt, which tool ("" for a user check or a health probe)
                                                 "reason": e.reason, "retries": [r for env in envs for r in getattr(env, "measurement_retries", [])]})  # why, and the failed tries before it
        except Exception as e:                                           # the arm or the lab failed: keep the campaign alive
            status = f"FAILED {e!r}"                                     # the reason goes to the log
            report["failed"].append((p["arm"], p["seed"]))               # named by arm and seed
        finally:                                                         # always undo the fault, also on ctrl-C
            retried = [r for env in envs for r in getattr(env, "measurement_retries", [])]  # measurements of this attempt that could not run at first
            if retried and status == "ok":                               # the retry worked: the result stands, the retry is still reported
                report["measurement_retries"].append({"arm": p["arm"], "seed": p["seed"], "retries": retried})  # named by arm and seed
                status = f"ok after {len(retried)} measurement retry(ies): {retried}"  # and written to the log
            lab, fresh = _reset(lab, gt, api, make_lab, log)             # reset, or start a fresh session
            if broke:                                                    # the agent left new failures: only the reset cleaned them, no clean-up was run
                report["cleaned_by_reset"].append({"arm": p["arm"], "seed": p["seed"], "new_failures": broke, "reset_ok": not fresh})  # reset_ok: the reset made the network healthy
                status += f"; left {broke} repair(s) with new failures, cleaned by the reset (reset_ok={not fresh})"  # kept in the log file too
            if fresh:                                                    # the lab changed
                report["session_id"] = lab.session_id                    # later injections use the new session
                sleep(FRESH_PAUSE_S)                                     # let the new session settle
        log(f"[{n}/{len(todo)}] arm={p['arm']} tau={tau} fault={p['fault_id']} seed={p['seed']} {status}")  # progress line
    after = leak_check(bank_dir, None, None, str(csv_path)) if csv_path.exists() else []  # check the file that was written
    if after:                                                            # cannot happen unless the plan was changed
        raise SystemExit("leak in the written incidents:\n  " + "\n  ".join(after))  # stop
    return report                                                        # for the caller and the tests


def _reset(lab, gt, api, make_lab, log):                                 # lab, ground truth, api, lab maker, logger -> (lab, True if a fresh session started)
    """Reset the lab; if that fails or raises, ask for a fresh session and bind a new lab to it."""
    try:                                                                 # the reset itself may raise
        ok = bool(api.reset(lab, gt))                                    # True when the network is healthy again
    except Exception as e:                                               # treat an error like a failed reset
        log(f"reset raised {e!r}")                                       # keep the reason
        ok = False                                                       # go on to the fresh session
    if ok:                                                               # healthy again
        return lab, False                                                # same lab
    old = lab.session_id                                                 # remembered for the log
    new = api.fresh_session(old)                                         # close the old session, start a new one
    log(f"RESET FAILED on session {old}; continuing on fresh session {new}")  # say so
    return make_lab(new), True                                           # a lab bound to the new session


def _real_api():                                                         # no arguments -> the real faults/ calls
    """The real FaultsApi (imported here so offline code never needs docker)."""
    from tools.bank import real_api                                      # builds the record
    return real_api()                                                    # five calls


def _real_lab(session_id):                                               # session id -> real Lab
    """A Lab bound to a running NIKA session."""
    from lab import Lab                                                  # imported here so offline code never needs docker
    return Lab(session_id)                                               # bind


def _real_model(constants_path, bank_dir, tables_path, calibration_path):  # input paths -> CostModel
    """The cost model with the frozen constants, the tables and the calibration."""
    from cost.model import CostModel                                     # imported here, only a real run needs it
    return CostModel(constants_path, tables_path or "results/tables_v1.json", calibration_path)  # build


def _real_env_factory(model):                                            # cost model -> function (lab, gt, ticket) -> LiveEnv
    """Build LiveEnv objects whose repairs wait the calibrated settling times."""
    from agent.env import LiveEnv, settle_waits                          # the real environment
    waits = settle_waits(model)                                          # seconds to wait before verifying, per repair
    return lambda lab, gt, ticket: LiveEnv(lab, gt, waits, model.calibration, ticket)  # one environment per attempt


def _real_arm_factory(model, bank_dir):                                  # cost model, bank folder -> function (names, tau) -> arms
    """The same arm construction as E4 (arm B is trained on the tuning incidents of the bank)."""
    from experiments.e4_replay import arm_factory                        # reuse E4's factory
    return lambda names, tau: arm_factory(names, model, bank_dir)(tau)   # arms in the order of names


def main(argv: list[str] | None = None) -> int:                          # optional argument list -> exit code
    """Command line for E5; --dry-run prints the plan and touches nothing."""
    ap = argparse.ArgumentParser(description=__doc__)                    # option parser
    ap.add_argument("--session", required=True, help="NIKA session id of the running lab")  # never hard-coded
    ap.add_argument("--arms", default=",".join(LIVE_ARMS), help="comma-separated arms (A,B,E)")  # which arms
    ap.add_argument("--tau", default="0.9", help="threshold: 0.7, 0.8, 0.9, 0.95 or schedule")  # one threshold
    ap.add_argument("--n", type=int, default=2, help="incidents per fault (DESIGN 8: 2)")  # incidents per fault
    ap.add_argument("--only", action="append", default=[], help="fault to run (repeat the flag or use commas)")  # subset
    ap.add_argument("--dry-run", action="store_true", help="print the plan and exit; the lab is not touched")  # plan only
    ap.add_argument("--out-dir", default="results", help="folder for incidents_live.csv and raw/")  # output
    ap.add_argument("--bank", default="results/bank", help="E1 bank folder")  # input
    ap.add_argument("--matrix", default="results/repair_matrix.csv", help="E2 repair matrix (leakage check)")  # input
    ap.add_argument("--tables", default="results/tables_v1.json", help="likelihood tables")  # input
    ap.add_argument("--calibration", default="results/calibration_v1.json", help="output of cost.calibrate")  # input
    ap.add_argument("--constants", default="cost/constants_v1.1.json", help="frozen constants")  # input
    args = ap.parse_args(argv)                                           # parse the command line
    only = [f for item in args.only for f in item.split(",") if f]       # repeated flags and comma lists
    try:                                                                 # bad options become a message, not a traceback
        report = run_e5(args.session, tuple(args.arms.split(",")), args.tau, args.n, args.out_dir, only=only or None,  # run
                        dry_run=args.dry_run, bank_dir=args.bank, tables_path=args.tables, matrix_csv=args.matrix,  # inputs
                        calibration_path=args.calibration, constants_path=args.constants)  # inputs
    except ValueError as e:                                              # unknown arm, tau, fault or n
        print(f"error: {e}", file=sys.stderr)                            # say what is wrong
        return 2                                                         # non-zero exit
    if args.dry_run:                                                     # show the plan
        for p in report["plan"]:                                         # one line per attempt
            print(f"{'done' if p['done'] else 'todo'}  arm={p['arm']}  tau={p['tau']}  fault={p['fault_id']}  seed={p['seed']}")  # what would run
        return 0                                                         # nothing was touched
    print(f"{len(report['rows'])} rows, invisible {report['invisible'] or 'none'}, failed {report['failed'] or 'none'}, "  # headline
          f"measurement failures {[(m['arm'], m['seed'], m['tool']) for m in report['measurement_failed']] or 'none'}, "  # attempts with no result because a command could not run
          f"measurement retries {len(report['measurement_retries'])}")  # attempts that needed one retry
    return 0                                                             # success


if __name__ == "__main__":                                               # run as: uv run python -m experiments.e5_live
    sys.exit(main())                                                     # exit code
