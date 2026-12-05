"""Environments the agent talks to: ReplayEnv serves recorded measurements, LiveEnv drives the real lab (DESIGN 8 and 10)."""

from __future__ import annotations                               # type hints may name classes defined further down
import importlib                                                 # live modules are imported lazily, so offline code never needs docker
import logging                                                   # warnings when a live number has to be estimated
import time                                                      # wall clock of the live environment
import zlib                                                      # crc32: a stable hash (Python's hash() changes between processes)
from dataclasses import dataclass                                # plain record for the loaded replay data
from pathlib import Path                                         # file-system paths
from typing import Protocol                                      # structural interface shared by both environments
import numpy as np                                               # seeded shuffles
from contracts import RepairResult, ToolResult                   # records the environments return
from cost.bank_io import read_instances, read_matrix, read_runs  # bank and repair-matrix readers
from cost.model import load_json                                 # calibration file

log = logging.getLogger("agent.env")                        # module logger
REPAIR_PREFIX = "repair_"                                   # repair actions are named repair_<fault_id>
MEASURE_RETRY_PAUSE_S = 5.0                                 # live: wait this long before the one retry of a measurement that could not run


class Environment(Protocol):                                # what the agent may do to the network
    """What the agent may do to the network. Optional extras the runner uses when present: tools(), advance(s), last_repair_timing()."""

    def ticket_label(self) -> str: ...                      # label of the user's complaint (observation 0)

    def ticket_output(self) -> str: ...                     # raw text of that user check: what arms C and D read as the ticket

    def run_tool(self, tool: str) -> ToolResult: ...        # run one diagnostic test and return what it printed

    def repair(self, fault_id: str) -> RepairResult: ...    # apply the repair for fault_id, wait, verify

    def elapsed(self) -> float: ...                         # seconds since injection (live or replayed clock)

    def n_users(self) -> int: ...                           # PCs whose user check failed right after injection


@dataclass(frozen=True)                                     # immutable record: nothing may change the loaded data
class ReplayData:                                           # lookup tables built once per batch
    """Everything a replay needs, loaded once and shared by every incident of a batch."""
    instances: dict                                         # instance_id -> instances.jsonl row
    runs: dict                                              # (instance_id, tool) -> recorded runs, ordered by rep
    tools: dict                                             # instance_id -> tools that have at least one recorded run, in file order
    matrix: dict                                            # (true fault_id, repair action) -> typed repair-matrix rows


def load_replay_data(bank_dir: str | Path, matrix_csv: str | Path) -> ReplayData:  # bank folder and matrix file in, lookup tables out
    """Read the bank (E1) and the repair matrix (E2) into lookup tables."""
    instances = {i["instance_id"]: i for i in read_instances(bank_dir)}            # fault instances by id
    runs: dict = {}                                                                # (instance, tool) -> runs
    tools: dict = {}                                                               # instance -> tool names
    for r in read_runs(bank_dir):                                                  # every recorded tool run
        runs.setdefault((r["instance_id"], r["tool"]), []).append(r)               # group by instance and tool
        names = tools.setdefault(r["instance_id"], [])                             # tools seen on this instance
        if r["tool"] not in names:                                                 # first run of this tool on this instance
            names.append(r["tool"])                                                # remember it
    for rows in runs.values():                                                     # recorded order of repetitions
        rows.sort(key=lambda r: r["rep"])                                          # rep 0 first
    matrix: dict = {}                                                              # (fault, repair) -> rows
    for r in read_matrix(matrix_csv):                                              # every repair attempt of E2
        matrix.setdefault((r["fault_id"], r["repair"]), []).append(r)              # group by fault present and repair applied
    return ReplayData(instances, runs, tools, matrix)                              # ready for ReplayEnv


def draw_index(seed: int, key: str, count: int, n: int) -> int:                       # seed, stream name, draws so far, items available -> index to serve next
    """Index of the count-th draw (from 0) out of n recorded items: a seeded shuffle per round, reshuffled every n draws."""
    rng = np.random.default_rng([seed, zlib.crc32(key.encode("utf-8")), count // n])  # one stream per (seed, key, round)
    return int(rng.permutation(n)[count % n])                                         # without replacement inside a round


class ReplayEnv:                                            # one replayed incident
    """Serves one incident from recorded measurements: tool runs from the bank, repairs from the repair matrix."""

    def __init__(self, bank_dir, matrix_csv, calibration, instance_id: str, seed: int, *, data: ReplayData | None = None):  # which instance to replay, with which draw order
        if seed < 0:                                                                                    # numpy seed sequences need non-negative integers
            raise ValueError(f"seed must be >= 0, got {seed}")                                          # fail loudly
        self._data = data if data is not None else load_replay_data(bank_dir, matrix_csv)               # reuse loaded data when given
        self._cal = load_json(calibration) if isinstance(calibration, (str, Path)) else calibration     # dict or None
        self.instance = self._data.instances.get(instance_id)                                           # the recorded fault instance
        if self.instance is None:                                                                       # not in the bank
            raise KeyError(f"instance {instance_id!r} is not in the bank")                              # fail loudly
        self.seed = int(seed)                                                                           # draw order of this replay
        self._t = float(self.instance.get("ticket_seconds") or 0.0)                                     # the clock starts once the ticket check has run
        self._draws: dict[str, int] = {}                                                                # key -> draws served so far
        self._last = (0.0, 0.0)                                                                         # (verify seconds, clean-up seconds) of the latest repair

    def _next(self, rows: list, key: str):                         # rows to draw from, name of the stream -> the next row
        """Next recorded row for this key: without replacement within a round, reshuffled after every len(rows) draws."""
        count = self._draws.get(key, 0)                            # draws served so far for this key
        self._draws[key] = count + 1                               # this draw is served now
        return rows[draw_index(self.seed, key, count, len(rows))]  # the row at the drawn position

    def tools(self) -> list[str]:                                            # tools that can run on this instance
        """Tools with at least one recorded run on this instance."""
        return list(self._data.tools.get(self.instance["instance_id"], []))  # in file order

    def ticket_label(self) -> str:                          # the complaint's label
        """Label of the first abnormal user check recorded for this instance."""
        return str(self.instance["ticket_label"])           # from instances.jsonl

    def ticket_output(self) -> str:                           # the complaint's raw text
        """Raw output of that user check (what arms C and D read as the ticket), as recorded."""
        return str(self.instance.get("ticket_output") or "")  # ticket_output in instances.jsonl (docs/DATA.md)

    def n_users(self) -> int:                               # users affected
        """PCs whose user check failed right after injection, as recorded."""
        return int(self.instance["n_users"])                # from instances.jsonl

    def elapsed(self) -> float:                             # replayed seconds since injection
        """Replayed seconds since injection."""
        return self._t                                      # advanced by every served run, repair and advance()

    def advance(self, seconds: float) -> None:              # seconds to let pass
        """Let time pass (for example while a language model thinks)."""
        self._t += float(seconds)                           # the replayed clock moves on

    def run_tool(self, tool: str) -> ToolResult:                                                        # tool name -> one recorded run
        """One recorded run of the tool on this instance; the clock advances by that run's seconds."""
        rows = self._data.runs.get((self.instance["instance_id"], tool))                                # recorded runs of (instance, tool)
        if not rows:                                                                                    # the bank has none
            raise KeyError(f"no recorded runs of tool {tool!r} for instance {self.instance['instance_id']!r}")  # fail loudly
        r = self._next(rows, "tool:" + tool)                                                            # draw one
        self._t += float(r["seconds"])                                                                  # the test took this long
        return ToolResult(tool=tool, host="", output=r["output"], seconds=float(r["seconds"]), lines=int(r["lines"]),  # what it printed
                          tokens=int(r["tokens"]), bytes_sent=int(r["bytes_sent"]), hops=int(r["hops"]),  # its size and traffic
                          label=r["label"], abnormal=r["label"] != "ok")                                # outcome label; the bank does not store the vantage host

    def repair(self, fault_id: str) -> RepairResult:                                                    # fault id -> one recorded repair attempt
        """One recorded application of the repair for fault_id on this instance's true fault."""
        action = REPAIR_PREFIX + fault_id                                                               # the matrix names repairs repair_<fault_id>
        rows = self._data.matrix.get((self.instance["fault_id"], action))                               # rows for (true fault, repair)
        if not rows:                                                                                    # E2 did not measure this pair
            raise KeyError(f"repair matrix has no rows for fault {self.instance['fault_id']!r} with {action!r}")  # fail loudly
        r = self._next(rows, "repair:" + action)                                                        # draw one
        cut = (self._cal or {}).get("t_settle_s", {}).get(fault_id)                                     # the wait the live agent would use
        wait = float(cut) if cut is not None else float(r["settle_seconds"])                            # without calibration, the row's own wait
        up = bool(r["service_up"] and r["settle_seconds"] <= wait)                                      # the check at that wait passes only if service was up by then
        cleanup = float(r["cleanup_seconds"]) if r["new_failures"] else 0.0                             # clear-up time only when something broke
        self._last = (float(r["verify_seconds"]), cleanup)                                              # reported through last_repair_timing()
        self._t += float(r["seconds"]) + wait + float(r["verify_seconds"]) + cleanup                    # no rollback: the agent never undoes a repair
        return RepairResult(action=action, host="", seconds=float(r["seconds"]), command_ok=True, changed=bool(r["changed"]),  # what was done
                            settle_seconds=wait, service_up=up, new_failures=tuple(r["new_failures"]), undo=())  # what it caused

    def last_repair_timing(self) -> tuple[float, float]:    # no arguments -> (verify seconds, clean-up seconds)
        """(verification seconds, clean-up seconds) of the latest repair: the two costs RepairResult does not carry."""
        return self._last                                   # realised values of the sampled matrix row


def settle_waits(model) -> dict[str, float]:                         # cost model with a calibration -> settling wait of every repair
    """Settling wait T_settle of each repair, from the model's calibration: the settle_s_by_repair that LiveEnv needs."""
    return {fault: model.t_settle(fault) for fault in model.faults}  # seconds to wait before the single verification


class LiveEnv:                                              # one real incident in a running lab
    """Drives the real lab: tests and repairs run on the NIKA session, time is the wall clock since injection. UNVERIFIED live."""

    def __init__(self, lab, gt, settle_s_by_repair: dict[str, float], calibration: dict | None = None, ticket=None, retry_pause_s: float = MEASURE_RETRY_PAUSE_S):  # lab session, ground truth, settling waits, optional calibration and ticket, pause before a measurement retry
        self.lab, self.gt = lab, gt                                                                     # the session and the fault we really injected
        self.settle_s = settle_s_by_repair                                                              # repair fault id -> seconds to wait before verifying (T_settle)
        self._cal = calibration                                                                         # calibration dict for verify and clean-up estimates, or None
        self._ticket = ticket                                                                           # UserCheck of the complaint, fetched on first use when not given
        self._n_users: int | None = None                                                                # measured once, before any repair
        self._last = (0.0, 0.0)                                                                         # (verify seconds, clean-up seconds) of the latest repair
        self._retry_pause_s = float(retry_pause_s)                                                      # seconds to wait before the one retry of a failed measurement
        self.measurement_retries: list[dict] = []                                                       # failed measurements of this incident: tool and reason, in order

    def tools(self) -> list[str]:                                         # tool names of the frozen catalogue
        """Every tool of the frozen catalogue."""
        return list(importlib.import_module("tools.catalog").TOOL_NAMES)  # imported lazily

    def _ticket_check(self):                                                                            # the user check that became the ticket
        """The UserCheck of the complaint; fetched on first use, an error if the instance is invisible."""
        if self._ticket is None:                                                                        # not supplied: look for it now
            self._ticket = importlib.import_module("faults.inject").ticket(self.lab, self.gt.ticket_pc)  # up to 5 checks
        if self._ticket is None:                                                                        # no check was abnormal
            raise RuntimeError(f"instance {self.gt.instance_id} is invisible: no abnormal user check, so there is no ticket")  # say so
        return self._ticket                                                                             # label, output, timings

    def ticket_label(self) -> str:                          # label of the user's complaint
        """Label of the first abnormal user check on the ticket PC."""
        return self._ticket_check().label                   # e.g. dns_fail

    def ticket_output(self) -> str:                         # raw text of the user's complaint
        """Raw output of that user check (UserCheck.output): what arms C and D read as the ticket."""
        return self._ticket_check().output                  # the dig and curl text, exactly as printed

    def n_users(self) -> int:                                                                # users affected
        """PCs whose user check is not ok right now (call before the first repair)."""
        if self._n_users is None:                                                            # measure once
            self._n_users = int(importlib.import_module("faults.inject").n_users(self.lab, self._ticket_check()))  # live checks; the ticket PC counts as hurt
        return self._n_users                                                                 # cached

    def elapsed(self) -> float:                             # seconds since injection
        """Wall-clock seconds since the fault was injected."""
        return time.time() - self.gt.injected_at            # real time

    def run_tool(self, tool: str) -> ToolResult:             # tool name -> measured result
        """Run one diagnostic test on the lab; a measurement that could not run is retried once, then raised (lab.ExecFailure)."""
        run = importlib.import_module("tools.run").run_tool  # imported lazily
        failure = importlib.import_module("lab").ExecFailure  # what run_tool raises when the command did not run (tools.run.MeasurementError is one)
        try:                                                 # a failed measurement is not an observation of the network
            return run(self.lab, tool, self.gt.ticket_pc)    # timed, parsed, counted
        except failure as exc:                               # docker or the shell failed, not the network
            self.measurement_retries.append({"tool": tool, "reason": str(getattr(exc, "reason", exc))})  # keep it for the experiment's report
            log.warning("WARNING: measurement of %s failed (%s); retrying once", tool, exc)  # say so
            time.sleep(self._retry_pause_s)                  # a command killed at its budget may still be running in the host
        return run(self.lab, tool, self.gt.ticket_pc)        # the one retry; a second failure is raised and ends the incident

    def repair(self, fault_id: str) -> RepairResult:                                                    # fault id -> repair result
        """Apply the repair for fault_id, waiting its calibrated settling time before the single verification."""
        if fault_id not in self.settle_s:                                                               # no calibrated wait for this repair
            raise KeyError(f"no settling time for the repair of {fault_id!r}; run cost.calibrate")      # fail loudly
        apply = importlib.import_module("repair.catalog").repair                                        # imported lazily
        start = time.time()                                                                             # wall clock around the whole call
        result = apply(self.lab, fault_id, self.gt.ticket_pc, settle_s=self.settle_s[fault_id])         # repair, wait, verify, probe
        residual = max(time.time() - start - result.seconds - result.settle_seconds, 0.0)               # verification plus health probes
        median = (self._cal or {}).get("verify_seconds_median")                                         # what one verification costs in the repair matrix
        verify_s = float(median) if median is not None else residual                                    # prefer the measured median, else the residual
        cleanup = 0.0                                                                                   # clean-up time of new failures
        if result.new_failures:                                                                         # the repair broke something
            known = (self._cal or {}).get("c_dmg_s", {}).get(fault_id)                                  # measured mean clean-up for this repair
            if known is None:                                                                           # no evidence
                log.warning("WARNING: repair of %s caused new failures but the calibration has no clean-up time; charging 0", fault_id)  # say so
            cleanup = float(known or 0.0)                                                               # seconds
        self._last = (verify_s, cleanup)                                                                # reported through last_repair_timing(); the clean-up is an estimate, no clean-up is run here
        return result                                                                                   # as the repair package returned it

    def last_repair_timing(self) -> tuple[float, float]:    # no arguments -> (verify seconds, clean-up seconds)
        """(verification seconds, clean-up seconds) of the latest repair."""
        return self._last                                   # estimated from the calibration, see repair()
