"""Live mode of the demo: inject one fault into the running lab, let one arm solve it, stream its steps, always reset the lab."""

from __future__ import annotations                                       # type hints may name classes defined further down
import dataclasses                                                       # result rows and step records as dicts
import json                                                              # the record of a finished demo run
import threading                                                         # the incident runs beside the web server
import time                                                              # the live clock
from pathlib import Path                                                 # file-system paths
from agent.runner import csv_value, run_incident                         # the project's own incident runner
from demo import build                                                   # the page's compact row and step format

LIVE_ARMS = ("A", "B", "E")                                              # the arms that ran live in E5
RECORDS = build.DEMO / "live_runs"                                       # finished demo runs (not results: never read by the analysis)


class Busy(RuntimeError):                                                # a second start while a fault is in the lab
    """The lab holds one fault at a time."""


class Watched:                                                           # an environment that says what it is about to do
    """Wraps the environment of the incident: same answers, plus one event before every test and every repair."""

    def __init__(self, env, emit):                                       # the real environment, where events go
        self._env, self._emit = env, emit                                # kept

    def __getattr__(self, name):                                         # everything else
        return getattr(self._env, name)                                  # is the real environment's

    def n_users(self) -> int:                                            # users affected
        n = int(self._env.n_users())                                     # measured by the real environment
        self._emit({"type": "users", "n_users": n})                      # the page needs it for the outage term
        return n                                                         # unchanged

    def run_tool(self, tool: str):                                       # one diagnostic test
        self._emit({"type": "running", "kind": "test", "name": tool})    # said before the command returns
        return self._env.run_tool(tool)                                  # the real test

    def repair(self, fault_id: str):                                     # one repair
        self._emit({"type": "running", "kind": "repair", "name": "repair_" + fault_id})  # said before the repair and its settling wait
        return self._env.repair(fault_id)                                # the real repair


class WatchedArm:                                                        # an arm that says what it believes before it acts
    """Wraps the arm: same decisions, plus one event with the belief it is about to act on."""

    def __init__(self, arm, emit):                                       # the real arm, where events go
        self._arm, self._emit = arm, emit                                # kept

    def __getattr__(self, name):                                         # name, provider and everything else
        return getattr(self._arm, name)                                  # are the real arm's

    def stated_belief(self, *args, **kwargs):                            # the belief the runner acts on
        out = self._arm.stated_belief(*args, **kwargs)                   # the real decision input
        self._emit({"type": "belief", "belief": [round(float(b) * build.BELIEF_SCALE) for b in out[0]]})  # in the page's scale, before the next test or repair starts
        return out                                                       # unchanged


class LiveEngine:                                                        # runs live incidents on one lab session, one at a time
    """Inject, ticket, run the arm, reset: the order of experiments/e5_live.py, for one incident asked by the page."""

    def __init__(self, session_id: str | None, replay, *, api=None, make_lab=None, make_env=None, make_spec=None, record_dir: Path | None = RECORDS):  # lab session, replay engine (model and arms), stand-ins for tests
        self.session_id, self.replay = session_id, replay                # the lab and the loaded model
        self._api, self._make_lab, self._make_env, self._make_spec = api, make_lab, make_env, make_spec  # real ones are imported at the first start
        self.record_dir = record_dir                                     # None: keep nothing on disk
        self._lock = threading.Lock()                                    # protects the fields below
        self._job, self._events, self._done, self._thread = 0, [], True, None  # job number, its events, finished flag, its thread
        self._healthy = True                                             # False after a reset that did not heal the lab

    def status(self) -> dict:                                            # -> what the page needs to show or hide the button
        from contracts import MUST_FAULTS                                # the nine faults
        with self._lock:                                                 # a consistent view
            return {"available": bool(self.session_id), "session": self.session_id or "", "busy": not self._done, "healthy": self._healthy,  # can it start now
                    "faults": list(MUST_FAULTS), "arms": list(LIVE_ARMS), "taus": list(self.replay.taus), "job": self._job}  # accepted values

    def validate(self, fault: str, arm: str, tau: str, seed) -> int:     # raw values -> checked seed
        from contracts import MUST_FAULTS                                # the nine faults
        from demo.serve import BadRequest, MAX_SEED                      # the server's refusal and seed limit
        if not self.session_id:                                          # started without --live-session
            raise BadRequest("live mode is off: start the server with --live-session <NIKA session id>")  # say how to turn it on
        if fault not in MUST_FAULTS or arm not in LIVE_ARMS or str(tau) not in self.replay.taus:  # known values only
            raise BadRequest(f"fault must be one of {list(MUST_FAULTS)}, arm one of {list(LIVE_ARMS)}, tau one of {list(self.replay.taus)}")  # refused
        text = str(seed)                                                 # the seed as sent
        if not (text.isascii() and text.isdigit() and len(text) <= 10 and int(text) <= MAX_SEED):  # a plain non-negative whole number
            raise BadRequest(f"seed must be a whole number between 0 and {MAX_SEED}")  # refused
        return int(text)                                                 # checked

    def start(self, fault: str, arm: str, tau: str, seed) -> int:        # checked by validate -> job number
        """Start one live incident in the background; Busy when one is still running."""
        seed = self.validate(fault, arm, str(tau), seed)                 # refuse unknown values before touching the lab
        with self._lock:                                                 # one start at a time
            if not self._done:                                           # a fault is still in the lab
                raise Busy("a live incident is still running")           # refused
            self._job, self._events, self._done = self._job + 1, [], False  # a new job
            job = self._job                                              # its number
        self._thread = threading.Thread(target=self._work, args=(job, fault, arm, str(tau), seed), daemon=True)  # beside the web server
        self._thread.start()                                             # running
        return job                                                       # for the page

    def events(self, since: int) -> dict:                                # number of events already seen -> the new ones
        with self._lock:                                                 # a consistent view
            return {"job": self._job, "events": self._events[max(0, int(since)):], "done": self._done}  # what happened since

    def _emit(self, event: dict, t0: float | None = None) -> None:       # one event, optional injection time -> appended
        event = dict(event, wall=time.time())                            # when it happened
        if t0 is not None:                                               # the fault is in
            event["t"] = round(event["wall"] - t0, 3)                    # seconds since the injection
        with self._lock:                                                 # the page may be polling
            self._events.append(event)                                   # in order

    def _real(self) -> None:                                             # import the lab side on first use, so the page server needs no docker to start
        if self._api is None:                                            # no stand-in given
            from tools.bank import real_api                              # the five faults/ calls
            self._api = real_api()                                       # inject, ticket, n_users, reset, fresh_session
        if self._make_lab is None:                                       # no stand-in given
            from lab import Lab                                          # bound to a NIKA session
            self._make_lab = Lab                                         # session id -> lab
        if self._make_env is None:                                       # no stand-in given
            from agent.env import LiveEnv, settle_waits                  # the real environment
            waits, calibration = settle_waits(self.replay.model), self.replay.model.calibration  # settling wait per repair
            self._make_env = lambda lab, gt, ticket: LiveEnv(lab, gt, waits, calibration, ticket)  # one environment per incident
        if self._make_spec is None:                                      # no stand-in given
            from faults.sampler import make_instance                     # the sampler of the experiments
            self._make_spec = make_instance                              # (fault, seed) -> where and how severe

    def _work(self, job: int, fault: str, arm: str, tau: str, seed: int) -> None:  # the whole incident, in the background
        lab = gt = None                                                  # nothing injected yet
        t0 = None                                                        # injection time
        record = {"job": job, "fault": fault, "arm": arm, "tau": tau, "seed": seed, "session": self.session_id}  # what is kept on disk
        try:                                                             # whatever happens, the fault is reset below
            self._real()                                                 # the lab side
            spec = self._make_spec(fault, seed)                          # where the fault goes
            lab = self._make_lab(self.session_id)                        # the running lab
            self._emit({"type": "phase", "name": "inject", "text": f"injecting {fault} on {spec.host}" + (f" {spec.intf}" if spec.intf else "")})  # said first
            gt = self._api.inject(lab, spec)                             # break the network (returns once the fault is effective)
            t0 = float(gt.injected_at)                                   # the clock of the incident starts here
            instance = {"id": spec.instance_id, "fault": fault, "ticket_pc": spec.ticket_pc, "n_users": None, "host": spec.host, "intf": spec.intf,  # the page's instance format
                        "params": dict(spec.params), "ticket_label": "", "ticket_output": ""}  # ticket not known yet
            known = set(json.loads(build.TOPOLOGY.read_text(encoding="utf-8"))["hosts"])  # the drawn hosts
            self._emit({"type": "injected", "instance": instance, "truth": build.injected_site({"host": spec.host, "intf": spec.intf, "ticket_pc": spec.ticket_pc}, known)}, t0)  # where it is on the map
            self._emit({"type": "phase", "name": "ticket", "text": f"waiting for the user on {spec.ticket_pc} to notice"}, t0)  # the user check
            ticket = self._api.ticket(lab, spec.ticket_pc)               # first abnormal user check, None when nobody would call
            if ticket is None:                                           # invisible fault
                self._emit({"type": "invisible", "text": "the user check stayed normal: nobody would open a ticket, the agent is not called"}, t0)  # an honest ending
            else:                                                        # visible: run the arm
                env = Watched(self._make_env(lab, gt, ticket), lambda e: self._emit(e, t0))  # the live environment, watched
                self._emit({"type": "ticket", "label": env.ticket_label(), "output": env.ticket_output() if hasattr(env, "ticket_output") else "", "omega": float(self.replay.model.omega)}, t0)  # the complaint
                with self.replay._lock:                                  # the arms are shared with the replay endpoint
                    if tau not in self.replay._arms:                     # first request at this threshold
                        self.replay._arms[tau] = {a.name: a for a in self.replay._factory(tau)}  # built as in E4
                    arm_obj = self.replay._arms[tau][arm]                # the arm
                self._emit({"type": "phase", "name": "agent", "text": f"arm {arm} takes the ticket"}, t0)  # the agent starts
                meta = {"instance_id": spec.instance_id, "fault_id": fault, "ticket_pc": spec.ticket_pc, "seed": seed, "mode": "live", "incident_id": f"demo-live-{job}-{arm}-{tau}-{spec.instance_id}"}  # identity
                result, steps = run_incident(env, WatchedArm(arm_obj, lambda e: self._emit(e, t0)), tau, self.replay.model, meta,  # the real decision code on the real network
                                             on_step=lambda s: self._emit({"type": "step", "step": build.encode_steps([dataclasses.asdict(s)])[0]}, t0))  # every step goes to the page as it is recorded
                row = {k: csv_value(v) for k, v in dataclasses.asdict(result).items()}  # the row as the CSV would hold it
                trace = [dataclasses.asdict(s) for s in steps]           # the step records
                self._emit({"type": "row", "row": build.encode_row(row), "consistent": build.steps_match_row(trace, row), "id": result.incident_id}, t0)  # the final numbers
                record.update(row=row, steps=trace)                      # kept
        except Exception as err:                                         # the lab or the arm failed: say so, never invent a result
            self._emit({"type": "error", "text": f"{type(err).__name__}: {err}"}, t0)  # shown on the page
            record["error"] = repr(err)                                  # kept
        finally:                                                         # always undo the fault
            ok = False                                                   # until the reset says otherwise
            if lab is not None:                                          # there is a lab to heal
                self._emit({"type": "phase", "name": "reset", "text": "resetting the lab"}, t0)  # said before the wait
                try:                                                     # the reset itself may raise
                    ok = bool(self._api.reset(lab, gt))                  # reverse the fault, wait for the health probe
                except Exception as err:                                 # treated as a failed reset
                    self._emit({"type": "error", "text": f"reset raised {type(err).__name__}: {err}"}, t0)  # shown
            self._emit({"type": "reset", "ok": ok, "text": "the lab is healthy again" if ok else "THE LAB IS NOT HEALTHY: run 'uv run python -m faults.reset' checks before another live incident"}, t0)  # the ending
            record.update(reset_ok=ok, events=list(self._events))        # kept
            self._save(record)                                           # one file per demo run
            with self._lock:                                             # the page may be polling
                self._healthy, self._done = ok or lab is None, True      # ready for the next one (or not)

    def _save(self, record: dict) -> None:                               # one finished demo run -> a JSON file
        if self.record_dir is None:                                      # tests keep nothing
            return                                                       # nothing written
        try:                                                             # a full disk must not break the demo
            Path(self.record_dir).mkdir(parents=True, exist_ok=True)     # the folder
            name = time.strftime("%Y%m%d-%H%M%S") + f"-job{record['job']}-{record['arm']}-{record['fault']}.json"  # sortable name
            (Path(self.record_dir) / name).write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")  # everything that happened
        except OSError:                                                  # could not write
            pass                                                         # the page already showed the run
