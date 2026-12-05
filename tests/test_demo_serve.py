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
