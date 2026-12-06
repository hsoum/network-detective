"""Serve the demo page on this computer, with one endpoint that runs a real replay incident on demand (standard library only)."""

from __future__ import annotations                                       # type hints may name classes defined further down
import argparse                                                          # command-line options
import dataclasses                                                       # result rows and step records as dicts
import json                                                              # endpoint answers
import sys                                                               # exit code
import threading                                                         # one incident at a time
from http.server import BaseHTTPRequestHandler, HTTPServer               # the standard library web server
from pathlib import Path                                                 # file-system paths
from urllib.parse import parse_qs, urlsplit                              # read the query string
from agent.env import ReplayEnv, load_replay_data                        # replay of recorded measurements
from agent.runner import csv_value, run_incident                         # the project's own incident runner
from cost.model import CostModel                                         # the cost model
from demo import build                                                   # the page's compact row and step format
from experiments.e4_replay import ARM_NAMES, arm_factory                 # the arms exactly as E4 builds them

HOST = "127.0.0.1"                                                       # loopback only: never reachable from another machine
TAUS = ("0.7", "0.8", "0.9", "0.95", "schedule")                         # the thresholds of the registered run
MAX_SEED = 2 ** 31 - 1                                                   # largest seed accepted
PARAMS = ("instance", "arm", "tau", "seed")                              # the endpoint's query parameters, all required


class BadRequest(ValueError):                                            # a query parameter that is not one of the known values
    """Raised for a missing, unknown or malformed query parameter; the handler answers 400."""


class ReplayEngine:                                                      # runs replay incidents from the recorded bank
    """Loads the bank, the repair matrix and the cost model once; runs one replay incident per request. Reads results/, never writes."""

    def __init__(self, results: Path = build.ROOT / "results", constants: Path = build.ROOT / "cost" / "constants_v1.1.json"):  # results folder, frozen constants
        results = Path(results)                                          # the recorded results
        self.bank_dir = results / "bank"                                 # E1 bank
        self.model = CostModel(constants, results / "tables_v1.json", results / "calibration_v1.json")  # same model as E4 (reading R2)
        self.data = load_replay_data(self.bank_dir, results / "repair_matrix.csv")  # recorded tool runs and repairs
        self.meta = {i["instance_id"]: i for i in build.scoring_instances(results)}  # the replayed instances
        self.instances = list(self.meta)                                 # their ids, in the order of the page
        self.arms = tuple(ARM_NAMES)                                     # arms that need no model
        self.taus = TAUS                                                 # known thresholds
        self._factory = arm_factory(list(self.arms), self.model, self.bank_dir)  # builds the arms of one threshold
        self._arms: dict[str, dict] = {}                                 # threshold -> {arm name: arm}, built on first use
        self._lock = threading.Lock()                                    # arms keep state while an incident runs

    def validate(self, query: dict[str, list[str]]) -> tuple[str, str, str, int]:  # parsed query string -> (instance, arm, tau, seed)
        """Check every parameter against the known values; anything else is refused."""
        unknown = sorted(set(query) - set(PARAMS))                       # parameters the endpoint does not have
        if unknown:                                                      # refuse rather than ignore
            raise BadRequest(f"unknown parameter(s): {', '.join(unknown)}")  # name them
        values = {}                                                      # parameter -> its single value
        for name in PARAMS:                                              # all four are required
            if len(query.get(name, [])) != 1:                            # missing or given twice
                raise BadRequest(f"parameter {name} must be given exactly once")  # say which
            values[name] = query[name][0]                                # the value
        if values["instance"] not in self.meta:                          # only recorded scoring instances
            raise BadRequest("instance is not one of the recorded scoring instances")  # refused
        if values["arm"] not in self.arms:                               # only the arms that run without a model
            raise BadRequest(f"arm must be one of {', '.join(self.arms)}")  # refused
        if values["tau"] not in self.taus:                               # only the registered thresholds
            raise BadRequest(f"tau must be one of {', '.join(self.taus)}")  # refused
        seed = values["seed"]                                            # text
        if not (seed.isascii() and seed.isdigit() and len(seed) <= 10 and int(seed) <= MAX_SEED):  # a plain non-negative whole number
            raise BadRequest(f"seed must be a whole number between 0 and {MAX_SEED}")  # refused
        return values["instance"], values["arm"], values["tau"], int(seed)  # checked values

    def run(self, instance: str, arm: str, tau: str, seed: int) -> dict:  # checked values -> the incident in the page's format
        """Run one replay incident with the project's runner, exactly as experiments/e4_replay.py does."""
        meta = self.meta[instance]                                       # the recorded instance
        incident = {"instance_id": instance, "fault_id": meta["fault_id"], "ticket_pc": meta["ticket_pc"], "seed": seed, "mode": "replay"}  # its identity
        with self._lock:                                                 # one incident at a time
            if tau not in self._arms:                                    # first request at this threshold
                self._arms[tau] = {a.name: a for a in self._factory(tau)}  # arm B is trained for it, as in E4
            env = ReplayEnv(None, None, self.model.calibration, instance, seed, data=self.data)  # a fresh recorded world
            result, steps = run_incident(env, self._arms[tau][arm], tau, self.model, incident)  # the real decision code
        row = {k: csv_value(v) for k, v in dataclasses.asdict(result).items()}  # the row as the CSV would hold it
        trace = [dataclasses.asdict(s) for s in steps]                   # the step records
        return {"row_fields": list(build.ROW_FIELDS), "kinds": list(build.KINDS), "live": True,  # how to read the answer
                "run": {"id": result.incident_id, "source": "main", "arm": arm, "instance": self.instances.index(instance), "tau": tau, "seed": seed,  # identity
                        "row": build.encode_row(row), "steps": build.encode_steps(trace), "consistent": build.steps_match_row(trace, row)}}  # same format as the page


def make_handler(engine: ReplayEngine, page: Path, verbose: bool = False, live=None):  # engine, page file, optional live engine -> request handler class
    """The request handler: the page, a health probe and the replay endpoint; nothing else is served."""

    class Handler(BaseHTTPRequestHandler):                               # one instance per request
        server_version = "NetworkDetectiveDemo/1.0"                      # shown in the Server header

        def send(self, status: int, body: bytes, kind: str) -> None:     # status, body, content type -> writes the answer
            self.send_response(status)                                   # status line
            self.send_header("Content-Type", kind)                       # what the body is
            self.send_header("Content-Length", str(len(body)))           # its size
            self.send_header("Cache-Control", "no-store")                # always the current page and a fresh run
            self.end_headers()                                           # end of headers
            self.wfile.write(body)                                       # the body

        def send_json(self, status: int, payload: dict) -> None:         # status, dict -> JSON answer
            self.send(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")  # encoded

        def do_GET(self) -> None:                                        # the only method served
            url = urlsplit(self.path)                                    # path and query string
            if url.path in ("/", "/index.html"):                         # the page
                if not Path(page).is_file():                             # not built yet
                    self.send(404, b"demo/index.html is missing: run 'uv run python -m demo.build'", "text/plain; charset=utf-8")  # say what to do
                    return                                               # nothing to serve
                self.send(200, Path(page).read_bytes(), "text/html; charset=utf-8")  # read on every request, so a rebuild shows at once
            elif url.path == "/favicon.ico":                             # browsers ask for an icon by themselves
                self.send(204, b"", "image/x-icon")                      # no icon and no error in the browser console
            elif url.path == "/api/health":                              # the page asks this to know whether live replay is available
                self.send_json(200, {"ok": True, "arms": list(engine.arms), "taus": list(engine.taus), "instances": engine.instances, "max_seed": MAX_SEED})  # what is accepted
            elif url.path == "/api/live/status":                         # the page asks whether a lab is attached
                self.send_json(200, live.status() if live else {"available": False, "busy": False, "healthy": True})  # no lab: the button stays hidden
            elif url.path == "/api/live/events":                         # the page polls the running live incident
                since = parse_qs(url.query).get("since", ["0"])[0]       # events already seen
                self.send_json(200, live.events(int(since) if since.isdigit() else 0) if live else {"job": 0, "events": [], "done": True})  # the new ones
            elif url.path == "/api/live/start":                          # injecting a fault is never done by a link
                self.send_json(405, {"error": "use POST"})               # refused
            elif url.path == "/api/replay":                              # run one incident now
                try:                                                     # every parameter is checked first
                    args = engine.validate(parse_qs(url.query, keep_blank_values=True))  # known values only
                except BadRequest as err:                                # refused
                    self.send_json(400, {"error": str(err)})             # say why
                    return                                               # nothing was run
                self.send_json(200, engine.run(*args))                   # the incident, computed now
            else:                                                        # anything else
                self.send_json(404, {"error": "not found"})              # no file of this computer is served

        def do_POST(self) -> None:                                       # the one action that changes the lab
            url = urlsplit(self.path)                                    # path and query string
            if url.path != "/api/live/start":                            # nothing else is posted
                self.send_json(405, {"error": "method not allowed"})     # refused, as before the live mode existed
                return                                                   # nothing was started
            origin = self.headers.get("Origin")                          # set by browsers on a POST
            if origin and urlsplit(origin).hostname not in ("127.0.0.1", "localhost"):  # another site asked this browser to post here
                self.send_json(403, {"error": "live incidents start from this page only"})  # refused
                return                                                   # nothing was started
            q = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}  # single values
            try:                                                         # every parameter is checked first
                if live is None:                                         # no lab attached
                    raise BadRequest("live mode is off: start the server with --live-session <NIKA session id>")  # say how to turn it on
                job = live.start(q.get("fault", ""), q.get("arm", ""), q.get("tau", ""), q.get("seed", "1000"))  # inject now
            except ValueError as err:                                    # unknown value (BadRequest is a ValueError, also when this file runs as __main__)
                self.send_json(400, {"error": str(err)})                 # say why
                return                                                   # nothing was started
            except RuntimeError as err:                                  # busy
                self.send_json(409, {"error": str(err)})                 # one fault at a time
                return                                                   # nothing was started
            self.send_json(200, {"job": job})                            # started

        def log_message(self, fmt: str, *args) -> None:                  # request log
            if verbose:                                                  # quiet unless asked
                super().log_message(fmt, *args)                          # the standard log line on stderr

    return Handler                                                       # the class the server instantiates


def make_server(engine: ReplayEngine, page: Path = build.DEMO / "index.html", port: int = 8765, verbose: bool = False, live=None) -> HTTPServer:  # engine, page, port, optional live engine -> server (not started)
    """A server bound to 127.0.0.1; port 0 lets the system pick a free port."""
    return HTTPServer((HOST, port), make_handler(engine, page, verbose, live))  # loopback only


def main(argv: list[str] | None = None) -> int:                          # optional argument list -> exit code
    """Command line: uv run python -m demo.serve"""
    ap = argparse.ArgumentParser(description=__doc__)                    # option parser
    ap.add_argument("--port", type=int, default=8765, help="port on 127.0.0.1 (0: any free port)")  # where to listen
    ap.add_argument("--results", default=str(build.ROOT / "results"), help="recorded results folder (read only)")  # input
    ap.add_argument("--page", default=str(build.DEMO / "index.html"), help="page to serve")  # input
    ap.add_argument("--verbose", action="store_true", help="print one line per request")  # request log
    ap.add_argument("--live-session", default="", help="NIKA session id of a running lab: turns on the live mode (faults are injected into that lab)")  # off unless asked
    args = ap.parse_args(argv)                                           # parse the command line
    engine = ReplayEngine(args.results)                                  # load the bank once
    try:                                                                 # the port may be taken
        from demo.live import LiveEngine                                 # imported here: demo.live imports this module's names lazily
        live = LiveEngine(args.live_session, engine) if args.live_session else None  # only when a session was named
        httpd = make_server(engine, Path(args.page), args.port, args.verbose, live)  # bind
    except OSError as err:                                               # for example a second copy already running
        print(f"cannot listen on {HOST}:{args.port} ({err}); try --port 0", file=sys.stderr)  # say what to do
        return 1                                                         # failure
    print(f"Network Detective demo: http://{HOST}:{httpd.server_address[1]}/  (Ctrl+C to stop)" + (f"  live mode on session {args.live_session}" if args.live_session else ""), flush=True)  # where to open it
    try:                                                                 # until interrupted
        httpd.serve_forever()                                            # serve
    except KeyboardInterrupt:                                            # Ctrl+C
        pass                                                             # a normal way to stop
    finally:                                                             # always
        httpd.server_close()                                             # free the port
    return 0                                                             # success


if __name__ == "__main__":                                               # run as: uv run python -m demo.serve
    sys.exit(main())                                                     # exit code
