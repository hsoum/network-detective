"""Tests of demo/serve.py: a local page server whose one endpoint runs a real replay incident with the project's own code."""

from __future__ import annotations                                       # type hints may name classes defined further down
import csv                                                               # the recorded incident table
import json                                                              # endpoint answers
import threading                                                         # the server runs beside the test
import urllib.error                                                      # refused requests raise HTTPError
import urllib.parse                                                      # build query strings
import urllib.request                                                    # fetch from the server
from pathlib import Path                                                 # file-system paths
import pytest                                                            # test runner
from demo import serve                                                   # module under test

REPO = Path(__file__).resolve().parent.parent                            # repository root
RESULTS = REPO / "results"                                               # recorded results (bank, matrix and tables are in git)
DECISIONS = ["restored", "escalated", "n_tests", "n_repairs", "n_wrong_repairs", "n_failed_repairs", "new_failures",  # what the agent decided
             "first_repair_fault", "escalation_reason", "n_users"]       # and what happened
TERMS = ["cost_tests_s", "cost_repairs_s", "cost_damage_s", "cost_escalation_s", "cost_outage_s"]  # cost terms that do not depend on CPU time


def recorded_rows() -> list[dict]:                                       # -> rows of results/incidents_replay.csv
    """The recorded replay incidents."""
    csv.field_size_limit(10 ** 9)                                        # repair logs can be long
    with open(RESULTS / "incidents_replay.csv", newline="", encoding="utf-8") as fh:  # the table
        return list(csv.DictReader(fh))                                  # every row


@pytest.fixture(scope="module")                                          # the bank is loaded once for all tests
def engine():                                                            # -> the replay engine on the real bank
    return serve.ReplayEngine(RESULTS)                                   # reads the bank, never writes


@pytest.fixture(scope="module")                                          # one server for all tests
def base(engine, tmp_path_factory):                                      # -> base URL of a running server
    page = tmp_path_factory.mktemp("demo") / "index.html"                # a stand-in page
    page.write_text("<!doctype html><title>stand-in page</title>", encoding="utf-8")  # small
    httpd = serve.make_server(engine, page, port=0)                      # port 0: the system picks a free one
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)   # serve beside the tests
    thread.start()                                                       # running
    yield f"http://127.0.0.1:{httpd.server_address[1]}"                  # where it listens
    httpd.shutdown()                                                     # stop serving
    httpd.server_close()                                                 # free the port


def get(url: str):                                                       # URL -> (status, parsed JSON or text)
    """Fetch a URL; a refusal is returned, not raised."""
    try:                                                                 # the request may be refused
        with urllib.request.urlopen(url, timeout=30) as resp:            # ask the server
            body, status, kind = resp.read().decode("utf-8"), resp.status, resp.headers.get("Content-Type", "")  # what came back
    except urllib.error.HTTPError as err:                                # 4xx and 5xx
        body, status, kind = err.read().decode("utf-8"), err.code, err.headers.get("Content-Type", "")  # the error body
    return status, (json.loads(body) if "json" in kind else body)        # parsed when it is JSON


def replay_url(base: str, **params) -> str:                              # base URL, query parameters -> endpoint URL
    return base + "/api/replay?" + urllib.parse.urlencode(params)        # encoded query string


def test_server_binds_to_loopback_only(engine, tmp_path):                # never reachable from another machine
    httpd = serve.make_server(engine, tmp_path / "x.html", port=0)       # a second server
    try:                                                                 # close it whatever happens
        assert httpd.server_address[0] == "127.0.0.1"                    # loopback
    finally:                                                             # always
        httpd.server_close()                                             # free the port


def test_page_and_health_answer(base):                                   # the page and the probe the page uses
    status, body = get(base + "/")                                       # the page
    assert status == 200 and "stand-in page" in body                     # served as is
    status, health = get(base + "/api/health")                           # the probe
    assert status == 200 and health["ok"] is True                        # alive
    assert "E" in health["arms"] and "0.9" in health["taus"] and len(health["instances"]) > 0  # what it accepts


def test_unknown_values_are_refused_with_400(base, engine):              # every parameter is checked against the known values
    good = {"instance": engine.instances[0], "arm": "E", "tau": "0.9", "seed": "100000"}  # a valid request
    assert get(replay_url(base, **good))[0] == 200                       # accepted
    for key, bad in (("instance", "no_such_instance"), ("instance", "../../etc/passwd"), ("arm", "Z"), ("arm", "C"),  # unknown instance, path, arms
                     ("tau", "0.5"), ("tau", "abc"), ("seed", "-1"), ("seed", "1.5"), ("seed", "x"), ("seed", "9" * 30)):  # unknown thresholds and seeds
        status, body = get(replay_url(base, **{**good, key: bad}))       # one bad value
        assert status == 400, (key, bad)                                 # refused
        assert key in body["error"]                                      # and the answer names the parameter
    for key in good:                                                     # a missing parameter
        assert get(replay_url(base, **{k: v for k, v in good.items() if k != key}))[0] == 400  # refused
    assert get(replay_url(base, **good, extra="1"))[0] == 400            # an unknown parameter is refused too


def test_unknown_paths_and_methods_are_refused(base):                    # nothing else is served
    assert get(base + "/api/other")[0] == 404                            # no such endpoint
    assert get(base + "/../pyproject.toml")[0] == 404                    # no file serving outside the page
    req = urllib.request.Request(base + "/api/replay", data=b"{}", method="POST")  # a write attempt
    with pytest.raises(urllib.error.HTTPError) as err:                   # refused
        urllib.request.urlopen(req, timeout=30)                          # try it
    assert err.value.code in (405, 501)                                  # method not allowed


def test_browser_icon_request_gets_an_empty_answer(base):                # browsers ask for /favicon.ico by themselves
    with urllib.request.urlopen(base + "/favicon.ico", timeout=30) as resp:  # must not be an error in the browser console
        assert resp.status == 204 and resp.read() == b""                 # no content, no file served


def test_endpoint_matches_the_recorded_rows(base):                       # the code decides again exactly as recorded
    rows = recorded_rows()                                               # the recorded table
    picked = {}                                                          # (arm, tau, fault) -> first recorded row
    for row in rows:                                                     # in file order
        picked.setdefault((row["arm"], row["tau"], row["fault_id"]), row)  # one incident per arm, threshold and fault
    sample = [r for (arm, tau, _), r in picked.items() if tau in ("0.9", "schedule")]  # two thresholds, every arm and fault
    sample += [r for r in rows if r["escalated"] == "True"][:5] + [r for r in rows if r["n_wrong_repairs"] != "0"][:5]  # and some hard cases
    assert len(sample) > 50                                              # a real sample
    for row in sample:                                                   # each recorded incident
        status, got = get(replay_url(base, instance=row["instance_id"], arm=row["arm"], tau=row["tau"], seed=row["seed"]))  # run it again
        assert status == 200, got                                        # answered
        new = dict(zip(got["row_fields"], got["run"]["row"]))            # the new row by field name
        for key in DECISIONS:                                            # the decisions
            assert str(new[key] if new[key] is not None else "") == row[key], (row["incident_id"], key)  # identical
        for term in TERMS:                                               # the cost terms measured on the recorded world
            assert new[term] == pytest.approx(float(row[term]), abs=1e-9), (row["incident_id"], term)  # identical
        assert new["cost_agent_s"] == pytest.approx(float(row["cost_agent_s"]), abs=0.5)  # CPU time of the decision: close, not equal
        assert new["cost_total_s"] == pytest.approx(float(row["cost_total_s"]), abs=0.5)  # so the total is close too
        assert got["run"]["id"] == row["incident_id"] and got["live"] is True  # same incident, computed now
        assert len(got["run"]["steps"]) == 1 + int(row["n_tests"]) + 2 * int(row["n_repairs"]) + int(row["new_failures"]) + (row["escalated"] == "True")  # every step is there


def test_other_seeds_run_too(base, engine):                              # the audience may pick any seed
    status, got = get(replay_url(base, instance=engine.instances[3], arm="A", tau="0.95", seed="424242"))  # a seed that was never recorded
    assert status == 200 and got["run"]["seed"] == 424242                # ran
    again = get(replay_url(base, instance=engine.instances[3], arm="A", tau="0.95", seed="424242"))[1]  # the same request again
    assert [s[:3] for s in again["run"]["steps"]] == [s[:3] for s in got["run"]["steps"]]  # same seed, same decisions


def test_serving_writes_nothing_into_results(base, engine):              # recorded data are evidence
    before = {p: p.stat().st_mtime_ns for p in (RESULTS / "bank").iterdir()} | {p: p.stat().st_mtime_ns for p in RESULTS.glob("*.csv")}  # time stamps
    names = {p.name for p in RESULTS.iterdir()}                          # entries of results/
    get(replay_url(base, instance=engine.instances[0], arm="B", tau="0.7", seed="7"))  # one request
    assert {p.name for p in RESULTS.iterdir()} == names                  # no new file
    assert all(p.stat().st_mtime_ns == stamp for p, stamp in before.items())  # no file touched


# ---------- the live mode: a fault injected into the running lab, the agent's steps streamed while it works ----------
import time                                                              # wait for the background incident
import types                                                             # small stand-in records
from agent.env import ReplayEnv                                          # stands in for the live environment: same interface, no docker
from agent.runner import run_incident                                    # the runner, for its step hook
from demo import live                                                    # module under test


class FakeLabApi:                                                        # the five faults/ calls, without a lab
    def __init__(self, visible=True, reset_ok=True):                     # is there a ticket, does the reset heal
        self.visible, self.reset_ok, self.calls = visible, reset_ok, []  # behaviour and a journal of calls

    def inject(self, lab, spec):                                         # break the network
        self.calls.append("inject")                                      # journal
        return types.SimpleNamespace(fault_id=spec.fault_id, host=spec.host, intf=spec.intf, params={}, ticket_pc=spec.ticket_pc,  # ground truth
                                     instance_id=spec.instance_id, seed=spec.seed, session_id="fake", injected_at=time.time())  # injected now

    def ticket(self, lab, pc):                                           # the user's complaint
        self.calls.append("ticket")                                      # journal
        return types.SimpleNamespace(pc=pc, ok=False) if self.visible else None  # None: nobody would call

    def reset(self, lab, gt):                                            # undo the fault
        self.calls.append("reset")                                       # journal
        return self.reset_ok                                             # healthy again or not


def live_engine(engine, api, env_error=None):                            # replay engine, fake api, optional failure -> LiveEngine on stand-ins
    instance = next(i for i in engine.instances if i.startswith("dns_service_down"))  # a recorded instance stands in for the lab
    meta = engine.meta[instance]                                         # its record
    spec = types.SimpleNamespace(fault_id=meta["fault_id"], seed=1234, ticket_pc=meta["ticket_pc"], host=meta.get("host", ""), intf=meta.get("intf", ""), params={}, instance_id=instance)  # what the sampler would draw

    def make_env(lab, gt, ticket):                                       # the "live" environment
        if env_error:                                                    # a lab that fails
            raise env_error                                              # as docker would
        return ReplayEnv(None, None, engine.model.calibration, instance, 1234, data=engine.data)  # recorded measurements

    return live.LiveEngine("fake-session", engine, api=api, make_lab=lambda s: object(), make_env=make_env, make_spec=lambda fault, seed: spec, record_dir=None)  # no file is written


def wait_done(eng, timeout=60):                                          # engine -> every event of the finished job
    end = time.time() + timeout                                          # give up after this
    while time.time() < end:                                             # poll like the page does
        got = eng.events(0)                                              # everything so far
        if got["done"]:                                                  # finished
            return got["events"]                                         # all events
        time.sleep(0.05)                                                 # not yet
    raise AssertionError("live job did not finish")                      # too slow


def test_runner_reports_every_step_as_it_is_recorded(engine):            # the hook the live view listens to
    instance = next(i for i in engine.instances if i.startswith("dns_service_down"))  # a recorded instance
    meta, seen = engine.meta[instance], []                               # its record, steps reported by the hook
    arm = {a.name: a for a in engine._factory("0.9")}["E"]               # arm E as E4 builds it
    env = ReplayEnv(None, None, engine.model.calibration, instance, 7, data=engine.data)  # a fresh recorded world
    _row, steps = run_incident(env, arm, "0.9", engine.model, {"instance_id": instance, "fault_id": meta["fault_id"], "ticket_pc": meta["ticket_pc"], "seed": 7, "mode": "replay"}, on_step=seen.append)  # run with the hook
    assert seen == steps and len(steps) >= 3                             # same records, same order, nothing missed


def test_live_job_streams_injection_ticket_steps_row_and_reset(engine):  # the whole life of one live incident
    api = FakeLabApi()                                                   # a lab that behaves
    eng = live_engine(engine, api)                                       # engine on stand-ins
    assert eng.status()["available"] and eng.status()["arms"] == ["A", "B", "E"]  # only the arms that ran live
    job = eng.start("dns_service_down", "E", "0.9", 1234)                # inject now
    events = wait_done(eng)                                              # until the reset is over
    kinds = [e["type"] for e in events]                                  # what happened, in order
    assert kinds[0] == "phase" and events[0]["name"] == "inject"         # it says what it is doing first
    assert kinds.index("injected") < kinds.index("ticket") < kinds.index("step") < kinds.index("row") < kinds.index("reset")  # the order of a real incident
    injected = next(e for e in events if e["type"] == "injected")        # where the fault is
    assert injected["instance"]["fault"] == "dns_service_down" and injected["truth"]["nodes"] == ["dns_server"]  # drawn on the right host
    steps = [e["step"] for e in events if e["type"] == "step"]           # the agent's steps in the page's format
    assert steps[0][0] == 0 and all(len(s) == 10 for s in steps)         # a ticket first, ten fields each
    assert any(e["type"] == "running" and e["kind"] == "test" for e in events)  # the page is told what is running before the result is in
    beliefs = [e["belief"] for e in events if e["type"] == "belief"]    # what the arm believed at each decision, sent before it acts
    assert beliefs and beliefs[-1] == steps[-1][3] and kinds.index("belief") < kinds.index("running")  # the same numbers the step records carry, known before the repair ends
    row = next(e for e in events if e["type"] == "row")                  # the final row
    assert len(row["row"]) == len(serve.build.ROW_FIELDS) and row["consistent"] is True  # in the page's format, steps add up
    assert next(e for e in events if e["type"] == "reset")["ok"] is True and api.calls == ["inject", "ticket", "reset"]  # the lab was healed, once
    assert eng.events(len(events))["events"] == [] and eng.events(0)["job"] == job  # polling from the end returns nothing new


def test_live_job_refuses_a_second_start_and_unknown_values(engine):     # one incident at a time, known values only
    api, gate = FakeLabApi(), threading.Event()                          # stand-in lab, and a gate that keeps the first job running
    inject = api.inject                                                  # the stand-in's own inject
    api.inject = lambda lab, spec: (gate.wait(30), inject(lab, spec))[1]  # the first job waits here until the second start was refused
    eng = live_engine(engine, api)                                       # engine on stand-ins
    for bad in (("no_such_fault", "E", "0.9", 1), ("dns_service_down", "Ex2", "0.9", 1), ("dns_service_down", "E", "0.33", 1)):  # fault, arm, threshold
        with pytest.raises(serve.BadRequest):                            # refused before anything touches the lab
            eng.start(*bad)                                              # nothing starts
    eng.start("dns_service_down", "E", "0.9", 1234)                      # a real start
    try:                                                                 # the gate opens whatever the check says
        with pytest.raises(live.Busy):                                   # the lab holds one fault at a time
            eng.start("dns_service_down", "A", "0.9", 1234)              # refused
    finally:                                                             # never leave the first job blocked
        gate.set()                                                       # the first job goes on
    wait_done(eng)                                                       # let it finish


def test_live_job_resets_the_lab_when_the_agent_side_fails(engine):      # whatever happens, the fault is undone
    api = FakeLabApi()                                                   # a lab that behaves
    eng = live_engine(engine, api, env_error=RuntimeError("docker went away"))  # but the environment fails
    eng.start("dns_service_down", "E", "0.9", 1234)                      # inject now
    events = wait_done(eng)                                              # until the reset is over
    assert any(e["type"] == "error" and "docker went away" in e["text"] for e in events)  # the failure is shown, not hidden
    assert api.calls[-1] == "reset" and not any(e["type"] == "row" for e in events)  # reset ran, and no result row was made up


def test_live_job_reports_an_invisible_fault_and_a_failed_reset(engine):  # two honest endings
    eng = live_engine(engine, FakeLabApi(visible=False, reset_ok=False))  # no ticket, and a reset that does not heal
    eng.start("dns_service_down", "E", "0.9", 1234)                      # inject now
    events = wait_done(eng)                                              # until the end
    assert any(e["type"] == "invisible" for e in events) and not any(e["type"] == "step" for e in events)  # no ticket, so no agent
    assert next(e for e in events if e["type"] == "reset")["ok"] is False and eng.status()["healthy"] is False  # the page is told the lab is not healthy


def test_live_endpoints_are_off_without_a_session_and_on_with_one(engine, base, tmp_path):  # the server side of the button
    status, body = get(base + "/api/live/status")                        # the test server has no lab
    assert status == 200 and body["available"] is False                  # the page hides the button
    page = tmp_path / "p.html"; page.write_text("x", encoding="utf-8")    # a stand-in page
    httpd = serve.make_server(engine, page, port=0, live=live_engine(engine, FakeLabApi()))  # a server with a (fake) lab
    threading.Thread(target=httpd.serve_forever, daemon=True).start()    # serve beside the test
    url = f"http://127.0.0.1:{httpd.server_address[1]}"                  # where it listens
    try:                                                                 # always stop the server
        assert get(url + "/api/live/status")[1]["available"] is True     # the page shows the button
        assert get(url + "/api/live/start?fault=dns_service_down&arm=E&tau=0.9")[0] == 405  # a link cannot inject a fault: POST only
        req = urllib.request.Request(url + "/api/live/start?fault=dns_service_down&arm=E&tau=0.9&seed=1234", method="POST")  # the button
        with urllib.request.urlopen(req, timeout=30) as resp:            # press it
            assert json.loads(resp.read())["job"] >= 1                   # a job started
        for _ in range(600):                                             # poll like the page
            got = get(url + "/api/live/events?since=0")[1]               # everything so far
            if got["done"]:                                              # finished
                break                                                    # stop polling
            time.sleep(0.05)                                             # not yet
        assert got["done"] and any(e["type"] == "row" for e in got["events"])  # the incident came through the endpoint
    finally:                                                             # stop the second server
        httpd.shutdown(); httpd.server_close()                           # free the port
