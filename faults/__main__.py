"""Command line of the faults package: plan, inject, reset, selftest.  See faults/README.md."""

from __future__ import annotations                                   # type hints may name classes defined further down
import argparse                                                      # sub-commands and options
import csv                                                           # the self-test result file
import dataclasses                                                   # turn the ground truth into a dict for printing
import json                                                          # print the ground truth readably
import sys                                                           # exit status
import time                                                          # clock for durations and pauses
import traceback                                                     # keep the full error of a failed self-test run in the log
from pathlib import Path                                             # output files
from contracts import MUST_FAULTS                                    # the 9 Must faults
from lab import Lab                                                  # one running NIKA session
from faults.sampler import InstanceSpec, make_instance, bank_plan, LINK_FAULTS  # incidents
from faults.inject import inject, ticket, n_users, artifact_present, proxy_qdisc, InjectError  # the injection side
from faults.reset import reset_report                                # the reversal side

COLUMNS = ["fault_id", "seed", "instance_id", "inject_ok", "effective_s", "ticket_label", "visible",  # one row of the self-test file
           "n_users", "persisted_30s", "reset_ok", "reset_s"]        # (the order is the contract of results/faults_selftest.csv)
DEFAULT_OUT = "results/faults_selftest.csv"                          # where the self-test writes its table
DEFAULT_LOG = "results/raw/faults_selftest.log"                      # where the self-test writes the details of every step (ignored by git)
DEFAULT_SETTLE_S = 30.0                                              # seconds to wait before the persistence check
SETTLE_S = {"host_incorrect_gateway": 90.0}                          # per-fault window: its DHCP client is frozen, and 90 s is past the 42-55 s a lease would take to undo it


def say(message: str, log=None) -> None:                             # one timestamped progress line, on screen and in the log
    """Print `message` with the time of day; also append it to the log file when one is open."""
    line = f"{time.strftime('%H:%M:%S')} {message}"                  # time of day first
    print(line, flush=True)                                          # on screen, at once (the self-test runs in the background)
    if log is not None:                                              # a log file is open
        log.write(line + "\n")                                       # keep it
        log.flush()                                                  # and make it visible to `tail -f`


# ---- plan ---------------------------------------------------------------------------------------------------------------
def cmd_plan(args) -> int:                                           # python -m faults plan
    """Print the E1 plan: one line per instance. Needs no lab."""
    for spec in bank_plan(args.tuning, args.scoring, args.healthy):  # in E1 order
        print(f"{spec.split:8s} seed={spec.seed:<5d} {spec.instance_id}  {spec.params}")  # split, seed, id, injection parameters
    return 0                                                         # always fine


# ---- inject / reset -----------------------------------------------------------------------------------------------------
def cmd_inject(args) -> int:                                         # python -m faults inject FAULT --seed N --session S
    """Inject the incident of (fault, seed), print the ground truth, the ticket and the number of users hurt. Leaves the fault in place."""
    lab = Lab(args.session)                                          # the session to break
    spec = make_instance(args.fault_id, args.seed)                   # the incident
    say(f"injecting {spec.instance_id}")                             # what is about to happen
    gt = inject(lab, spec)                                           # break it and wait until effective
    print(json.dumps(dataclasses.asdict(gt), indent=2))              # the ground truth
    seen = ticket(lab, spec.ticket_pc)                               # what the user reports
    print(f"ticket: {seen.label if seen else 'none (invisible)'}   users hurt: {n_users(lab, seen)}")  # DESIGN 3.5 and 6.5
    print(f"undo with: uv run python -m faults reset --session {args.session}")  # next step for the person typing
    return 0                                                         # injected


def cmd_reset(args) -> int:                                          # python -m faults reset --session S
    """Reverse whatever is found (no ground truth needed) and report whether the lab is healthy."""
    report = reset_report(Lab(args.session), None)                   # full sweep
    print(f"reversed: {list(report.actions) or 'nothing'}")          # what was undone
    print(f"healthy: {report.ok} after {report.seconds:.0f} s" + ("" if report.ok else f"   broken: {[k for k, v in report.probe.items() if not v]}"))  # verdict
    return 0 if report.ok else 1                                     # exit status for scripts


# ---- selftest -----------------------------------------------------------------------------------------------------------
def selftest_one(lab: Lab, spec: InstanceSpec, settle_s: float, log) -> dict:  # one inject -> look -> wait -> look -> reset cycle
    """Run one incident through the whole cycle and return the CSV row; never raises, the row says what failed."""
    row = {c: "" for c in COLUMNS}                                   # empty row
    row.update(fault_id=spec.fault_id, seed=spec.seed, instance_id=spec.instance_id, inject_ok=False,  # identity and defaults
               visible=False, persisted_30s=False, reset_ok=False)   # pessimistic until proven
    gt = None                                                        # ground truth, once injected
    began = time.time()                                              # for effective_s
    try:                                                             # any failure is recorded, not raised
        say(f"--- {spec.instance_id}", log)                          # header
        gt = inject(lab, spec)                                       # break and wait until effective
        row.update(inject_ok=True, effective_s=round(gt.injected_at - began, 1))  # injected
        say(f"injected; effective {row['effective_s']} s after the call", log)  # progress
        seen = ticket(lab, spec.ticket_pc)                           # first abnormal user check, None when invisible
        row.update(visible=seen is not None, ticket_label=seen.label if seen else "ok")  # DATA.md: "ok" when invisible
        row["n_users"] = n_users(lab, seen)                          # PCs hurt right now (the ticket PC counts as hurt)
        say(f"ticket={row['ticket_label']} visible={row['visible']} n_users={row['n_users']}", log)  # progress
        time.sleep(settle_s)                                         # does the fault heal by itself?
        still = artifact_present(lab, spec)                          # the thing we changed is still there
        if spec.fault_id in LINK_FAULTS:                             # cable faults: keep the proxy's own qdisc line as evidence
            say(f"proxy qdisc: {proxy_qdisc(lab, spec)}", log)       # exactly as `tc qdisc show` printed it
        again = ticket(lab, spec.ticket_pc) if seen else None        # a visible fault must still hurt (any of up to 5 looks)
        row["persisted_30s"] = bool(still and (seen is None or again is not None))  # persistence
        say(f"after {settle_s:.0f} s: artifact present={still}, still visible={again is not None}", log)  # progress
    except InjectError as exc:                                       # injection (or its cleanup) failed
        say(f"INJECT FAILED: {exc}", log)                            # the reason
    except Exception:                                                # anything unexpected
        say("UNEXPECTED ERROR:\n" + traceback.format_exc(), log)     # full traceback in the log
    finally:                                                         # always put the lab back
        report = reset_report(lab, gt)                               # ground-truth reversal, relays, health probe (a full sweep when gt is None)
        row.update(reset_ok=report.ok, reset_s=round(report.seconds, 1))  # outcome
        say(f"reset ok={report.ok} in {report.seconds:.0f} s; reversed {list(report.actions) or 'nothing'}"  # progress
            + ("" if report.ok else f"; still broken: {[k for k, v in report.probe.items() if not v]}"), log)  # and what is wrong, if anything
    return row                                                       # one line of results/faults_selftest.csv


def summary(rows: list[dict], repeat: int) -> str:                   # the table printed at the end
    """Per fault: how many of the runs injected, were visible, persisted and reset cleanly."""
    lines = [f"{'fault':36s} {'inject':>7s} {'visible':>8s} {'persist':>8s} {'reset':>6s}   (out of runs)"]  # header
    for fault in dict.fromkeys(r["fault_id"] for r in rows):         # faults in the order they ran
        mine = [r for r in rows if r["fault_id"] == fault]           # its runs
        count = lambda key: sum(bool(r[key]) for r in mine)          # runs where the column is True
        lines.append(f"{fault:36s} {count('inject_ok'):>5d}/{len(mine)} {count('visible'):>6d}/{len(mine)} {count('persisted_30s'):>6d}/{len(mine)} {count('reset_ok'):>4d}/{len(mine)}")  # one line
    return "\n".join(lines)                                          # the table


def pick_instances(fault: str, args) -> list[InstanceSpec]:          # which incidents the self-test runs for one fault
    """`--instances tuning|scoring`: the first --repeat such instances of bank_plan(); `seeds`: make_instance(fault, seed-start + r)."""
    if args.instances == "seeds":                                    # literal seeds, as in "make_instance(seed 0..)"
        return [make_instance(fault, args.seed_start + r) for r in range(args.repeat)]  # consecutive seeds
    mine = [s for s in bank_plan() if s.fault_id == fault and s.split == args.instances]  # the plan's balanced instances of this fault
    return mine[: args.repeat]                                       # the first few (three by default)


def cmd_selftest(args) -> int:                                       # python -m faults selftest --session S [--repeat 3]
    """For every Must fault: inject, read the ticket, wait, check persistence, reset, check health; repeat; write the CSV."""
    lab = Lab(args.session)                                          # the session under test
    out, log_path = Path(args.out), Path(args.log)                   # output files
    out.parent.mkdir(parents=True, exist_ok=True)                    # make sure the folders exist
    log_path.parent.mkdir(parents=True, exist_ok=True)               # same for the log
    faults = args.faults.split(",") if args.faults else list(MUST_FAULTS)  # all nine, or the ones asked for
    keep: list[dict] = []                                            # rows of an earlier run that this run does not repeat
    if args.append and out.exists():                                 # rerun of some faults: keep the other rows, replace the repeated ones
        redo = {(spec.fault_id, str(spec.seed)) for fault in faults for spec in pick_instances(fault, args)}  # (fault, seed) pairs about to run again
        with open(out, newline="") as old:                           # the earlier table
            keep = [row for row in csv.DictReader(old) if (row["fault_id"], row["seed"]) not in redo]  # everything else stays
    rows: list[dict] = []                                            # everything this run produced
    with open(out, "w", newline="") as f, open(log_path, "a") as log:  # results and details
        writer = csv.DictWriter(f, fieldnames=COLUMNS)               # one dict per row
        writer.writeheader()                                         # column names first
        writer.writerows(keep)                                       # then the rows that stay
        say(f"selftest on {args.session}: faults={faults} instances={args.instances} repeat={args.repeat} seed-start={args.seed_start}", log)  # banner
        for fault in faults:                                         # one fault after the other
            for spec in pick_instances(fault, args):                 # the incidents chosen for this fault
                settle = args.settle if args.settle is not None else SETTLE_S.get(spec.fault_id, DEFAULT_SETTLE_S)  # the window for this fault
                row = selftest_one(lab, spec, settle, log)           # the full cycle
                writer.writerow(row)                                 # save at once: the run may be long and can be interrupted
                f.flush()                                            # and make it visible to anyone polling the file
                rows.append(row)                                     # for the summary
                if not row["reset_ok"]:                              # the lab is not healthy: the next injection would be refused
                    say("lab still unhealthy: trying one more full sweep", log)  # last chance
                    if not reset_report(lab, None).ok:               # sweep without ground truth
                        say("STOP: the lab cannot be healed; fix it (or use fresh_session) before going on", log)  # give up
                        print(summary(rows, args.repeat))            # what we have
                        return 1                                     # failure
        say("\n" + summary(rows, args.repeat), log)                  # table on screen and in the log
    return 0 if all(r["inject_ok"] and r["persisted_30s"] and r["reset_ok"] for r in rows) else 1  # exit status: everything passed?


# ---- command line -------------------------------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:                       # the argparse tree
    """Sub-commands: plan, inject, reset, selftest."""
    parser = argparse.ArgumentParser(prog="python -m faults", description="Inject, undo and test the 9 Must faults.")  # root
    sub = parser.add_subparsers(dest="cmd", required=True)           # one word selects the action
    p = sub.add_parser("plan", help="print the E1 plan (no lab needed)")  # offline
    p.add_argument("--tuning", type=int, default=3, help="tuning instances per fault")  # plan size
    p.add_argument("--scoring", type=int, default=3, help="scoring instances per fault")  # plan size
    p.add_argument("--healthy", type=int, default=6, help="healthy instances")  # plan size
    p.set_defaults(func=cmd_plan)                                    # handler
    p = sub.add_parser("inject", help="break the lab with one incident and leave it broken")  # live
    p.add_argument("fault_id", choices=[*MUST_FAULTS, "healthy"])    # which fault
    p.add_argument("--seed", type=int, default=0, help="incident seed (tuning 0-999, scoring 1000+, healthy 2000+)")  # which incident
    p.add_argument("--session", required=True, help="NIKA session id")  # which lab
    p.set_defaults(func=cmd_inject)                                  # handler
    p = sub.add_parser("reset", help="undo whatever is broken and check the lab is healthy")  # live
    p.add_argument("--session", required=True, help="NIKA session id")  # which lab
    p.set_defaults(func=cmd_reset)                                   # handler
    p = sub.add_parser("selftest", help="inject, check, persist, reset every Must fault; writes the CSV")  # live
    p.add_argument("--session", required=True, help="NIKA session id")  # which lab
    p.add_argument("--repeat", type=int, default=3, help="runs per fault")  # repetitions
    p.add_argument("--instances", choices=["tuning", "scoring", "seeds"], default="tuning", help="which incidents: the plan's tuning or scoring instances, or the literal seeds seed-start, seed-start+1, ...")  # which incidents
    p.add_argument("--faults", default="", help="comma-separated subset of faults (default: all nine)")  # subset
    p.add_argument("--seed-start", type=int, default=0, help="first seed (with --instances seeds)")  # which incidents
    p.add_argument("--settle", type=float, default=None, help="seconds to wait before the persistence check (default 30; 90 for host_incorrect_gateway)")  # persistence window
    p.add_argument("--out", default=DEFAULT_OUT, help="result CSV")  # table
    p.add_argument("--log", default=DEFAULT_LOG, help="detailed log")  # details
    p.add_argument("--append", action="store_true", help="keep the rows of an existing CSV, replacing only the incidents run now")  # reruns of single faults
    p.set_defaults(func=cmd_selftest)                                # handler
    return parser                                                    # ready to parse


def main(argv=None) -> int:                                          # entry point
    """Parse the command line and run the chosen sub-command."""
    args = build_parser().parse_args(argv)                           # read the command line
    return args.func(args)                                           # run it


if __name__ == "__main__":                                           # `python -m faults ...`
    sys.exit(main())                                                 # exit status = result of the command
