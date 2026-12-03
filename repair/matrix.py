"""E2, the repair matrix: every repair applied to every fault, one CSV row per attempt (DESIGN section 8, DATA.md)."""

from __future__ import annotations                                                          # type hints may name classes defined below
import argparse                                                                             # command-line options
import csv                                                                                  # the results file
import sys                                                                                  # progress lines and error messages
import time                                                                                 # timestamps and the duration of the cleanup
from dataclasses import dataclass                                                           # plain records
from pathlib import Path                                                                    # the output file
from typing import Any, Callable                                                            # type hints for the collaborators

from contracts import MUST_FAULTS                                                           # the nine fault ids, in their fixed order
from lab import Lab                                                                         # one running NIKA session
from repair.catalog import REPAIR_NAMES, RepairRun, run_repair                              # the nine repairs and the extended repair call

COLUMNS = ("instance_id", "fault_id", "repair", "correct", "rep", "seconds", "changed", "settle_seconds", "service_up",  # docs/DATA.md,
           "new_failures", "verify_seconds", "rollback_seconds", "rollback_ok", "cleanup_seconds", "ts")  # same names, same order
CORRECT_REPS = 5                                                                            # the right repair is run this many times per fault (DESIGN section 8)
MAX_CONSECUTIVE_ERRORS = 3                                                                  # stop the campaign after this many failed attempts in a row
Row = dict[str, str]                                                                        # one CSV row: column name -> text


@dataclass(frozen=True)                                                                     # one planned attempt
class Job:                                                                                  # plain record: one planned attempt
    spec: Any                                                                               # faults.sampler.InstanceSpec: the fault instance to inject
    repair: str                                                                             # repair to apply, "repair_<fault_id>"
    rep: int                                                                                # repetition number: 0 .. 4 for the right repair, 0 or 1 for a wrong one

    @property                                                                               # read like a field: job.fault_id
    def fault_id(self) -> str:                                                              # the fault that is really present
        return self.spec.fault_id                                                           # taken from the instance

    @property                                                                               # read like a field: job.correct
    def correct(self) -> bool:                                                              # does the repair target the true fault?
        return self.repair == f"repair_{self.fault_id}"                                     # names are repair_<fault_id>

    @property                                                                               # read like a field: job.key
    def key(self) -> tuple[str, str, str]:                                                  # identity of an attempt in the CSV, used to resume
        return (self.spec.instance_id, self.repair, str(self.rep))                          # instance, repair, repetition (as the CSV stores them)


@dataclass(frozen=True)                                                                     # everything the campaign needs from the other packages
class Hooks:                                                                                # plain record: five callables
    inject: Callable[[Lab, Any], Any]                                                       # faults.inject.inject(lab, spec) -> GroundTruth
    reset: Callable[[Lab, Any], bool]                                                       # faults.reset.reset(lab, gt) -> healthy?
    fresh_session: Callable[[str | None], str]                                              # faults.reset.fresh_session(old_id) -> new id
    repair: Callable[[Lab, str, str], RepairRun]                                            # (lab, fault_id, ticket_pc) -> repair in measure mode
    make_lab: Callable[[str], Lab]                                                          # session id -> Lab


# ---- the plan --------------------------------------------------------------------------------------
def tuning_by_fault(plan: list, only: str | None = None) -> dict[str, list]:                # group the tuning instances of bank_plan() by fault
    """Tuning instances (never scoring or healthy) of each fault, in plan order; `only` keeps a single fault."""
    groups: dict[str, list] = {}                                                            # fault id -> its tuning instances
    for spec in plan:                                                                       # E1 order
        if spec.split == "tuning" and (only is None or spec.fault_id == only):              # tuning split, and the chosen fault if one was asked for
            groups.setdefault(spec.fault_id, []).append(spec)                               # keep it
    return groups                                                                           # dict order follows the plan, hence MUST_FAULTS


def jobs_for_fault(fault_id: str, instances: list) -> list[tuple[Job, Job | None]]:         # the attempts planned for one fault
    """(first run, optional second run): right repair x5 over the instances; each wrong repair once, plus a conditional repeat."""
    own = f"repair_{fault_id}"                                                              # the repair that targets this fault
    n = len(instances)                                                                      # tuning instances available (3 in bank_plan)
    plan = [(Job(instances[rep % n], own, rep), None) for rep in range(CORRECT_REPS)]       # right repair: instance 0, 1, 2, 0, 1
    wrong = [name for name in REPAIR_NAMES if name != own]                                  # the eight other repairs, in catalogue order
    for k, name in enumerate(wrong):                                                        # each wrong repair
        first = Job(instances[k % n], name, 0)                                              # first run on the next instance in turn
        second = Job(instances[(k + 1) % n], name, 1)                                       # the repeat, on another instance, only if needs_second says so
        plan.append((first, second))                                                        # planned together, the repeat is conditional
    return plan                                                                             # 5 + 8 first runs per fault


def needs_second(row: Row) -> bool:                                                         # DESIGN section 8: repeat a wrong pair that did something
    """True when the first run of a wrong pair changed something or caused a new failure."""
    return row["changed"] == "True" or row["new_failures"] != ""                            # CSV values are text


# ---- the results file ------------------------------------------------------------------------------
def load_rows(path: Path) -> dict[tuple[str, str, str], Row]:                               # rows already written, by attempt key
    """Read the CSV if it exists; the key of a row is (instance_id, repair, rep)."""
    if not path.exists() or path.stat().st_size == 0:                                       # nothing written yet
        return {}                                                                           # start from scratch
    with path.open(newline="") as f:                                                        # the file written by an earlier run
        return {(r["instance_id"], r["repair"], r["rep"]): r for r in csv.DictReader(f)}    # index by attempt


def append_row(path: Path, row: Row) -> None:                                               # add one row, writing the header first on a new file
    """Append one row and flush it, so a crash loses at most the attempt in progress."""
    path.parent.mkdir(parents=True, exist_ok=True)                                          # results/ may not exist yet
    new = not path.exists() or path.stat().st_size == 0                                     # header needed?
    with path.open("a", newline="") as f:                                                   # append mode: earlier rows stay
        writer = csv.DictWriter(f, fieldnames=COLUMNS)                                      # columns exactly as DATA.md
        if new:                                                                             # first row of a new file
            writer.writeheader()                                                            # column names
        writer.writerow(row)                                                                # the attempt


def format_row(job: Job, run: RepairRun, cleanup_s: float, ts: float) -> Row:               # one attempt as CSV text
    """The DATA.md row. rollback_* stay 0 / empty: DESIGN section 5 has no rollback, a failed repair is cleaned up by the reset."""
    r = run.result                                                                          # what the repair reported
    return {                                                                                # same names as COLUMNS
        "instance_id": job.spec.instance_id, "fault_id": job.fault_id,                      # the fault actually present
        "repair": job.repair, "correct": str(job.correct), "rep": str(job.rep),             # which repair, right or wrong, which repetition
        "seconds": f"{r.seconds:.3f}", "changed": str(r.changed),                           # repair time; the repair found something to change
        "settle_seconds": f"{r.settle_seconds:.3f}", "service_up": str(r.service_up),       # wait before verification; verification passed
        "new_failures": ";".join(r.new_failures),                                           # probe items broken by the repair
        "verify_seconds": f"{run.verify_seconds:.3f}",                                      # duration of the final user check
        "rollback_seconds": "0.0", "rollback_ok": "",                                       # no rollback exists: not applicable
        "cleanup_seconds": f"{cleanup_s:.3f}", "ts": f"{ts:.3f}"}                           # reset time when new failures appeared; start of the attempt


# ---- the campaign ----------------------------------------------------------------------------------
def new_lab(lab: Lab, hooks: Hooks, log: Callable[[str], None]) -> Lab:                     # last resort when a reset cannot heal the lab
    """Close this session, start a fresh campus_lan, log its id (the orchestrator must know it changed), return a Lab for it."""
    new_id = hooks.fresh_session(lab.session_id)                                            # faults.reset.fresh_session closes the old lab and starts a new one
    log(f"reset failed; continuing in the NEW session {new_id}")                            # visible in the log of the campaign
    return hooks.make_lab(new_id)                                                           # bind to it


def heal(lab: Lab, gt: Any, hooks: Hooks, log: Callable[[str], None]) -> Lab:               # get back to a healthy lab, or to a fresh one
    """Reset after `gt` (None: sweep whatever is found). When the reset fails, move to a fresh session."""
    return lab if hooks.reset(lab, gt) else new_lab(lab, hooks, log)                        # same session when the health probe passed


def attempt(lab: Lab, job: Job, hooks: Hooks, log: Callable[[str], None]) -> tuple[Row, Lab]:  # inject, repair, record, reset
    """One attempt: inject the instance, apply the repair in measure mode, reset (timed as cleanup when something broke)."""
    gt = hooks.inject(lab, job.spec)                                                        # break the network and learn the ticket PC
    ts = time.time()                                                                        # the attempt starts here
    run = hooks.repair(lab, job.repair.removeprefix("repair_"), gt.ticket_pc)               # the repair, with probes before and after
    start = time.perf_counter()                                                             # the cleanup clock
    healthy = hooks.reset(lab, gt)                                                          # reverse the fault, restart relays, probe until healthy
    reset_s = time.perf_counter() - start                                                   # how long that took
    cleanup_s = reset_s if run.result.new_failures else 0.0                                 # charged as cleanup only when the repair broke something
    if not healthy:                                                                         # the reset could not heal this lab
        lab = new_lab(lab, hooks, log)                                                      # continue in a fresh session
    return format_row(job, run, cleanup_s, ts), lab                                         # the row and the Lab to use next


def describe(job: Job, row: Row) -> str:                                                    # one progress line
    return (f"{job.spec.instance_id} x {job.repair} rep{job.rep}: changed={row['changed']} up={row['service_up']} "  # what happened
            f"new={row['new_failures'] or '-'} repair={row['seconds']}s settle={row['settle_seconds']}s cleanup={row['cleanup_seconds']}s")  # and how long


def run_campaign(lab: Lab, groups: dict[str, list], out: Path, hooks: Hooks,                # lab, tuning instances per fault, results file, collaborators, log function
                 log: Callable[[str], None] = print) -> tuple[int, Lab]:                    # E2 for the given faults; returns (rows written now, the Lab in use at the end)
    """Run the planned attempts fault by fault, skipping rows already in `out`; stop after repeated errors."""
    done = load_rows(out)                                                                   # attempts finished in an earlier run
    written, errors = 0, 0                                                                  # rows added now; failed attempts in a row

    def go(job: Job) -> Row | None:                                                         # run one attempt unless it is already recorded
        nonlocal lab, written, errors                                                       # the campaign state this helper updates
        if job.key in done:                                                                 # an earlier run did it
            return done[job.key]                                                            # reuse its row (needed to decide on the repeat)
        try:                                                                                # an injection or repair can fail; the campaign goes on
            row, lab = attempt(lab, job, hooks, log)                                        # inject, repair, reset
        except Exception as exc:                                                            # report, heal, skip this attempt (it is redone on resume)
            errors += 1                                                                     # one more failure in a row
            log(f"ERROR {job.spec.instance_id} x {job.repair}: {exc!r}")                    # what went wrong
            if errors >= MAX_CONSECUTIVE_ERRORS:                                            # something systematic: do not burn hours
                raise RuntimeError(f"{errors} attempts failed in a row, last: {exc!r}") from exc  # stop with a clear message
            lab = heal(lab, None, hooks, log)                                               # sweep whatever the failed attempt left
            return None                                                                     # no row for this attempt
        errors = 0                                                                          # a success resets the counter
        append_row(out, row)                                                                # persist at once: the run is resumable
        done[job.key] = row                                                                 # remember it
        written += 1                                                                        # count it
        log(describe(job, row))                                                             # progress
        return row                                                                          # the finished attempt

    lab = heal(lab, None, hooks, log)                                                       # start from a healthy lab (sweep): inject() refuses anything else
    for fault_id, instances in groups.items():                                              # one fault at a time
        for first, second in jobs_for_fault(fault_id, instances):                           # its planned attempts
            row = go(first)                                                                 # the first run
            if row is not None and second is not None and needs_second(row):                # a wrong pair that did something: once more on another instance
                go(second)                                                                  # the repeat
    return written, lab                                                                     # for the final message; the Lab differs from the argument after a fresh session


def live_hooks() -> Hooks:                                                                  # the real collaborators
    """Imported here so that importing this module (and the offline tests) never needs docker or the faults package."""
    from faults.inject import inject                                                        # injects an instance and waits until it is effective
    from faults.reset import fresh_session, reset                                           # reversal + health probe; a new session as last resort
    return Hooks(inject, reset, fresh_session, run_repair, Lab)                             # repair in measure mode (settle_s=None)


def main(argv: list[str] | None = None) -> int:                                             # uv run python -m repair.matrix --session S [--only FAULT] [--out FILE]
    parser = argparse.ArgumentParser(prog="python -m repair.matrix", description="E2: apply every repair to every fault on the tuning instances and write results/repair_matrix.csv")  # help text
    parser.add_argument("--session", help="NIKA session id of the lab to use (required unless --dry-run)")  # which lab
    parser.add_argument("--only", choices=MUST_FAULTS, help="run a single fault (all 9 repairs on it)")  # restrict the campaign
    parser.add_argument("--out", default="results/repair_matrix.csv", help="CSV to append to; rows already in it are skipped")  # results file
    parser.add_argument("--dry-run", action="store_true", help="print the planned attempts and exit without touching the lab")  # no side effects
    args = parser.parse_args(argv)                                                          # read the command line
    from faults.sampler import bank_plan                                                    # the E1 instance plan (pure Python, no lab needed)
    groups = tuning_by_fault(bank_plan(), args.only)                                        # tuning instances per fault
    out = Path(args.out)                                                                    # results file
    if args.dry_run:                                                                        # show the plan only
        done = load_rows(out)                                                               # what is already there
        for fault_id, instances in groups.items():                                          # fault by fault
            for first, second in jobs_for_fault(fault_id, instances):                       # planned attempts
                state = "done" if first.key in done else "todo"                             # resumable
                print(f"{state:4s} {first.spec.instance_id} x {first.repair} rep{first.rep}" + (" (+conditional repeat)" if second else ""))  # one line each
        return 0                                                                            # nothing run
    if not args.session:                                                                    # a live run needs a lab
        parser.error("--session is required unless --dry-run")                              # exit with usage
    lab = Lab(args.session)                                                                 # bind to the lab
    written, lab = run_campaign(lab, groups, out, live_hooks())                             # the campaign; lab may be a fresh session by now
    print(f"{written} new rows in {out}; session in use at the end: {lab.session_id}", file=sys.stderr)  # summary
    return 0                                                                                # success


if __name__ == "__main__":                                                                  # run as a module: python -m repair.matrix
    sys.exit(main())                                                                        # exit status of main
