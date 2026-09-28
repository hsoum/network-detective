"""E1 campaign: all 15 tools, K runs each, on every fault instance and on healthy (docs/DESIGN.md §8, docs/DATA.md)."""

from __future__ import annotations                                   # type hints may name classes defined below
import argparse                                                      # command-line options
import hashlib                                                       # a stable seed for the per-repetition tool order (hash() changes between runs)
import random                                                        # seeded shuffle of the tool order
import sys                                                           # exit codes and the progress stream
import time                                                          # Unix timestamps and instance durations
from dataclasses import dataclass                                    # plain record bundling the faults/ functions the campaign calls
from pathlib import Path                                             # file-system paths
from typing import Callable                                          # type of the injected functions

from lab import ExecFailure, Lab                                     # one running NIKA session, and its "command did not run" error
from tools import catalog, store                                     # the 15 tools, and the bank file formats
from tools.run import MeasurementError, run_tool                     # one measured tool run, and the error of a run that could not be measured

DEFAULT_OUT = "results/bank"                                         # where the campaign writes, relative to the repository root
LOG_NAME = "campaign.log"                                            # progress and session changes, next to the data files
RETRY_PAUSE_S = 5.0                                                  # wait before the one retry of a measurement that could not run (a killed command may still be running)
PERSIST_TRIES = 5                                                    # user checks (2 s apart) used to confirm the fault is still visible after the last tool; an intermittent fault needs several looks


@dataclass(frozen=True)                                              # frozen: the campaign cannot swap functions half-way
class FaultsApi:
    """The five functions of faults/ that the campaign calls; tests replace them with fakes."""
    inject: Callable                                                 # inject(lab, spec) -> GroundTruth
    ticket: Callable                                                 # ticket(lab, pc, tries=5, gap_s=2.0) -> UserCheck | None
    n_users: Callable                                                # n_users(lab, seen=None) -> int
    reset: Callable                                                  # reset(lab, gt) -> bool
    fresh_session: Callable                                          # fresh_session(old_session_id) -> new session id


def real_api() -> FaultsApi:                                         # the functions of Yuba's faults/ package, imported only when a campaign runs
    """The real functions of the faults/ package."""
    from faults import inject as fi, reset as fr                     # imported here so offline tests never need faults/ or docker
    return FaultsApi(fi.inject, fi.ticket, fi.n_users, fr.reset, fr.fresh_session)  # the five calls fixed in interfaces.md


def real_plan() -> list:                                             # the E1 order: 9 faults x (3 tuning + 3 scoring) then the healthy instances
    """The E1 plan, faults.sampler.bank_plan()."""
    from faults.sampler import bank_plan                             # imported here so offline tests never need faults/
    return bank_plan()                                               # list of InstanceSpec


def rep_order(instance_id: str, rep: int) -> list[str]:              # the 15 tools in a shuffled order that depends only on (instance, repetition)
    """The 15 tools in an order seeded by (instance_id, rep)."""
    digest = hashlib.sha256(f"{instance_id}|{rep}".encode()).digest()  # stable across Python runs and machines
    order = list(catalog.TOOL_NAMES)                                 # start from the frozen catalogue order
    random.Random(int.from_bytes(digest[:8], "big")).shuffle(order)  # seeded shuffle: a resumed or repeated campaign reproduces the same order
    return order                                                     # tools run in this order for this repetition


def select(plan: list, only: list[str], limit: int) -> list:         # keep the requested faults, at most `limit` instances of each (0 = all)
    """Keep the requested faults, at most `limit` instances of each."""
    wanted = {f for item in only for f in item.split(",") if f}      # --only accepts repeated flags and comma lists
    kept, seen = [], {}                                              # chosen specs, and how many of each fault are already chosen
    for spec in plan:                                                # plan order is the E1 order
        if wanted and spec.fault_id not in wanted:                   # not a requested fault
            continue                                                 # skip it
        if limit and seen.get(spec.fault_id, 0) >= limit:            # enough instances of this fault already
            continue                                                 # skip the rest
        seen[spec.fault_id] = seen.get(spec.fault_id, 0) + 1         # count this one
        kept.append(spec)                                            # keep it
    return kept                                                      # in plan order


def make_logger(bank_dir: Path) -> Callable[[str], None]:            # a function that prints a line and also appends it to campaign.log
    """A logger that prints each line and appends it to campaign.log."""
    def log(message: str) -> None:                                   # one timestamped line
        """Print and record one timestamped line."""
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}"     # local wall-clock time
        print(line, flush=True)                                      # progress for the person watching
        bank_dir.mkdir(parents=True, exist_ok=True)                  # the folder may not exist before the first write
        with open(bank_dir / LOG_NAME, "a", encoding="utf-8") as f:  # append: a resumed campaign continues the same log
            f.write(line + "\n")                                     # keep it for the report
    return log                                                       # the closure remembers bank_dir


def recover(lab: Lab, api: FaultsApi, gt, log, make_lab) -> tuple[Lab, bool]:  # reset to healthy; if that fails start a fresh session
    """Reset the lab; if that fails, start a fresh session and return a Lab bound to it."""
    try:                                                             # the reset itself may raise
        ok = bool(api.reset(lab, gt))                                # reversal + relays + health probe
    except Exception as e:                                           # treat an error like a failed reset
        log(f"reset raised {e!r}")                                   # keep the reason for the report
        ok = False                                                   # and go on to the fresh session
    if ok:                                                           # the network is healthy again
        return lab, True                                             # same lab, reset worked
    old = lab.session_id                                             # remembered for the log
    new = api.fresh_session(old)                                     # close the old session, start and harden a new one
    log(f"RESET FAILED on session {old}; continuing on fresh session {new}")  # the campaign continues on the new id
    return make_lab(new), False                                      # reset_ok is False for the instance that caused it


def measure(lab: Lab, spec, k: int, log=None) -> list[dict]:         # K repetitions of all 15 tools; returns one row per run (DATA.md runs.jsonl.gz)
    """Run K repetitions of all 15 tools on the ticket PC and return one row per run.

    A run that could not be measured is retried once and logged; a second failure raises MeasurementError, so nothing of the instance is written."""
    rows = []                                                        # collected runs
    for rep in range(k):                                             # repetition 0 ... K-1
        for tool in rep_order(spec.instance_id, rep):                # shuffled order for this repetition
            started = time.time()                                    # Unix time the run starts
            try:                                                     # a command that did not run is not a measurement
                res = run_tool(lab, tool, spec.ticket_pc)            # execute, time, parse
            except MeasurementError as exc:                          # docker or the shell failed, not the network
                if log is not None:                                  # the campaign log keeps every retry
                    log(f"MEASUREMENT RETRY {spec.instance_id} {tool} rep {rep}: {exc.reason}")  # which run, and why
                time.sleep(RETRY_PAUSE_S)                            # let a killed command finish in the host
                started = time.time()                                # the recorded run starts now
                res = run_tool(lab, tool, spec.ticket_pc)            # the one retry; a second failure ends the instance
            rows.append({"instance_id": spec.instance_id, "fault_id": spec.fault_id, "split": spec.split,  # identity, copied so the file stands alone
                         "tool": tool, "rep": rep, "label": res.label, "seconds": res.seconds,           # what ran and what it looked like
                         "lines": res.lines, "tokens": res.tokens, "bytes_sent": res.bytes_sent,        # size and traffic
                         "hops": res.hops, "output": res.output, "ts": started})                         # hops, raw text, start time
    return rows                                                      # all K x 15 runs of the instance


def run_instance(lab: Lab, spec, api: FaultsApi, k: int, log, make_lab) -> tuple[Lab, dict | None, list[dict]]:  # one instance, start to finish
    """Inject, take the ticket, measure, check persistence and reset one instance."""
    gt, healthy = None, spec.fault_id == "healthy"                   # a healthy spec injects nothing
    try:                                                             # a failed injection must not stop the campaign
        gt = None if healthy else api.inject(lab, spec)              # break the network and wait until the fault is effective
        injected_at = time.time() if gt is None else gt.injected_at  # Unix time of the injection
        uc = api.ticket(lab, spec.ticket_pc)                         # first abnormal user check, None when no user would call
        users = api.n_users(lab, uc)                                # PCs whose user check fails right now; the ticket PC counts as hurt
        rows = measure(lab, spec, k, log)                            # the K x 15 tool runs
        persisted = False                                            # an invisible fault, or a healthy network, has nothing to persist
        if uc is not None:                                           # the fault was visible at the start
            persisted = api.ticket(lab, spec.ticket_pc, tries=PERSIST_TRIES) is not None  # still visible after the last tool: no self-healing
    except KeyboardInterrupt:                                        # the person stopped the campaign
        log(f"interrupted during {spec.instance_id}; resetting before exit")  # say what happens next
        recover(lab, api, gt, log, make_lab)                         # leave the lab clean
        raise                                                        # and stop
    except Exception as e:                                           # anything else: give up on this instance, keep the campaign alive
        log(f"INSTANCE FAILED {spec.instance_id}: {e!r}")            # injection error or lab error, with its text
        lab, _ = recover(lab, api, gt, log, make_lab)                # clean up whatever was injected
        return lab, None, []                                         # no instance line is written, so a rerun measures it again
    lab, reset_ok = recover(lab, api, gt, log, make_lab)             # undo the fault; fresh session if that fails
    record = {"instance_id": spec.instance_id, "fault_id": spec.fault_id, "split": spec.split, "seed": spec.seed,  # identity
              "ticket_pc": spec.ticket_pc, "host": spec.host, "intf": spec.intf, "params": dict(spec.params),     # where the fault went
              "n_users": users, "visible": uc is not None,           # outage term and visibility (DESIGN §3.5)
              "ticket_label": uc.label if uc else "ok",              # what the user reported, "ok" when invisible
              "ticket_output": uc.output if uc else "",              # raw user-check output
              "ticket_seconds": uc.seconds if uc else 0.0,           # time of that user check
              "injected_at": injected_at, "persisted": persisted, "reset_ok": reset_ok}  # timing and bookkeeping
    return lab, record, rows                                         # the caller writes the files


def run_campaign(lab: Lab, plan: list, api: FaultsApi, bank_dir: Path, k: int, log, make_lab=Lab) -> int:  # the whole E1 loop; returns instances measured
    """The whole E1 loop over a plan; returns how many instances were measured."""
    done = store.done_instance_ids(bank_dir)                         # instances finished in an earlier run (resumable)
    todo = [s for s in plan if s.instance_id not in done]            # the rest, in plan order
    log(f"campaign start: {len(plan)} in plan, {len(plan) - len(todo)} already complete, {len(todo)} to run, K={k}, session {lab.session_id}")  # what will happen
    if not todo:                                                     # nothing to do
        return 0                                                     # everything was measured before
    hardened = lab.harden()                                          # stop DHCP renewals undoing DNS faults (DESIGN §3.2)
    if not all(hardened.values()):                                   # the lab contract: refuse to run on an unhardened testbed
        raise SystemExit(f"hardening failed: {hardened}")           # stop before any injection
    try:                                                             # a look that cannot run is not a healthy look
        sick = [name for name, healthy in lab.probe().items() if not healthy]  # health before the first injection
    except ExecFailure as exc:                                       # docker could not run a health command
        sick = [f"lab_exec: {exc.reason} on {exc.host}"]             # treated like an unhealthy network
    if sick:                                                         # start only from a healthy network
        log(f"network not healthy at start: {sick}; trying a reset")  # name the broken probe items
        lab, ok = recover(lab, api, None, log, make_lab)             # reset, or a fresh session when that fails
        log(f"start-up reset {'worked' if ok else 'failed; continuing on session ' + lab.session_id}")  # outcome of the clean-up
    measured = 0                                                     # instances written in this run
    for i, spec in enumerate(todo, 1):                               # one instance at a time
        t0 = time.time()                                             # for the duration in the progress line
        lab, record, rows = run_instance(lab, spec, api, k, log, make_lab)  # inject, measure, reset
        if record is None:                                           # the instance failed; already logged
            continue                                                 # no files written for it
        store.append_runs(bank_dir, rows)                            # all runs of the instance first ...
        store.append_instance(bank_dir, record)                      # ... then the line that marks it complete
        measured += 1                                                # one more instance in the bank
        facts = (f"visible={record['visible']} ticket={record['ticket_label']} users={record['n_users']} runs={len(rows)} "
                 f"persisted={record['persisted']} reset_ok={record['reset_ok']}")  # the figures a person wants to see per instance
        log(f"[{i}/{len(todo)}] {spec.instance_id} {spec.split} {facts} {time.time() - t0:.0f}s")  # one progress line per instance
        if record["visible"] and not record["persisted"]:            # the user stopped seeing the fault before the last tool ran
            log(f"WARNING {spec.instance_id}: the fault healed itself during the measurement; its later runs look healthy")  # tell the person running E1
    log(f"campaign end: {measured} instances written to {bank_dir}")  # summary
    return measured                                                  # for the caller and the tests


def main(argv: list[str] | None = None) -> int:                      # command line: uv run python -m tools.bank --session S [--k 5] [--only FAULT] [--out DIR]
    """Command-line entry point of the campaign."""
    ap = argparse.ArgumentParser(description="E1 observation bank: every tool, K runs, on every fault instance and on healthy")  # -h text
    ap.add_argument("--session", required=True, help="NIKA session id to run the campaign on")  # never hard-coded
    ap.add_argument("--k", type=int, default=5, help="repetitions of all 15 tools per instance (default 5)")  # DESIGN §8: K = 5
    ap.add_argument("--only", action="append", default=[], help="fault id to run (repeat the flag or use commas; 'healthy' selects the healthy instances)")  # subset
    ap.add_argument("--limit", type=int, default=0, help="at most this many instances of each selected fault (0 = all)")  # mini campaigns
    ap.add_argument("--out", default=DEFAULT_OUT, help="bank folder (default results/bank)")  # instances.jsonl and runs.jsonl.gz go here
    ap.add_argument("--list", action="store_true", help="print the selected plan with done/todo marks and exit (does not touch the lab)")  # dry run
    args = ap.parse_args(argv)                                       # read the command line
    bank_dir = Path(args.out)                                        # output folder
    plan = select(real_plan(), args.only, args.limit)                # E1 plan, narrowed by --only and --limit
    if args.list:                                                    # dry run
        done = store.done_instance_ids(bank_dir)                     # what is already measured
        for spec in plan:                                            # one line per planned instance
            print(("done" if spec.instance_id in done else "todo"), spec.instance_id, spec.split)  # mark each planned instance
        return 0                                                     # no lab was touched
    run_campaign(Lab(args.session), plan, real_api(), bank_dir, args.k, make_logger(bank_dir))  # the campaign itself
    return 0                                                         # success


if __name__ == "__main__":                                           # `python -m tools.bank`
    sys.exit(main())                                                 # exit status from main
