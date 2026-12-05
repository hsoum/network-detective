"""E1 campaign loop, tested with a fake lab (real healthy outputs) and a fake faults/ API: files, resume, reset failure, bad injection."""
import gzip                                                          # read runs.jsonl.gz back
import json                                                          # read instances.jsonl back
from dataclasses import dataclass, field                             # fake specs and fake lab

import pytest                                                        # fixtures and exception checks

import lab as labmod                                                 # ExecResult and UserCheck records
from tools import bank, catalog, parsers, store                      # modules under test
from test_tools_parsers import HEALTHY                               # real healthy outputs of the 15 tools for pc_1 (tool -> sectioned output)

PC = "pc_1_1_1_1"                                                    # ticket PC of the fake specs


@dataclass(frozen=True)                                               # plain record, cannot change
class Spec:                                                          # the attributes of faults.sampler.InstanceSpec that the campaign reads
    fault_id: str                                                     # fault name, or healthy
    seed: int                                                         # seed of the incident
    split: str                                                        # tuning, scoring or healthy
    ticket_pc: str = PC                                               # ticket PC
    host: str = "dns_server"                                          # where the fault goes
    intf: str = ""                                                    # interface of a link fault
    params: dict = field(default_factory=dict)                        # injection parameters

    @property                                                         # read like a field
    def instance_id(self) -> str:                                    # same shape as docs/DATA.md
        return "healthy__%d" % self.seed if self.fault_id == "healthy" else f"{self.fault_id}__{self.ticket_pc}__{self.host}-{self.intf}__x{self.seed}"  # healthy__<n>, or fault__pc__host-intf__x<seed>


@dataclass(frozen=True)                                               # plain record, cannot change
class FakeGT:                                                        # the field of contracts.GroundTruth that the campaign reads
    injected_at: float = 1000.0                                       # Unix time the fault became effective


class FakeLab:                                                        # stand-in for lab.Lab
    """Answers every tool command with the real healthy output; counts calls; can report an unhealthy probe."""

    def __init__(self, session_id="S1", hardened=True):               # session id and whether harden() succeeds
        self.session_id, self.hardened = session_id, hardened         # remember both
        self.outputs = {}                                            # (host, command) -> text, built from the real healthy samples
        for tool in catalog.TOOL_NAMES:                               # every tool of the catalogue
            blocks = parsers.sections(HEALTHY[tool])                  # its real healthy output, split per host
            for host in catalog.vantage_hosts(tool, PC):              # every host the tool runs on
                self.outputs[(host, catalog.command_for(tool, PC))] = blocks[host] + "\n"  # answer its exact command with the real text
        self.tx, self.n_exec = 1000, 0                                # fake tx_bytes counter and exec call counter

    def exec(self, host, command, timeout=30):                        # same signature as Lab.exec
        self.n_exec += 1                                              # count the call
        return labmod.ExecResult(host, command, self.outputs[(host, command)], 0.01, 0, False)  # the record Lab.exec returns, 0.01 s per call

    def tx_bytes(self, host, iface="eth0"):                           # same signature as Lab.tx_bytes
        self.tx += 100                                                # the PC sends 100 bytes between two reads
        return self.tx                                                # new counter value

    def harden(self):                                                 # same name as Lab.harden
        return {PC: self.hardened, "pc_2_1_1_1": self.hardened}       # True on both PCs, or False on both

    def probe(self):                                                  # same name as Lab.probe
        return {"user:pc_1_1_1_1": True}                              # a healthy probe


def check(label="dns_fail", seconds=1.5):                            # a UserCheck as faults.inject.ticket returns it
    return labmod.UserCheck(PC, label, label == "ok", -1.0, "000", 0.0, 0.0, 0.0, seconds, "raw user check output")  # a UserCheck as faults.inject.ticket returns it


class FakeApi:                                                        # stand-in for the faults/ package
    """Stands in for faults/: records calls, hands out scripted answers."""

    def __init__(self, visible=True, resets=(True,), inject_error=None, heals=False):  # scripted answers
        self.visible, self.resets, self.inject_error, self.heals = visible, list(resets), inject_error, heals  # remember the script
        self.calls, self.fresh = [], []                               # log of calls and of fresh sessions

    def inject(self, lab, spec):                                      # same signature as faults.inject.inject
        self.calls.append(("inject", spec.instance_id))               # record the call
        if self.inject_error and spec.seed in self.inject_error:      # scripted failure for some seeds
            raise RuntimeError("injection did not take effect")       # what Yuba's inject raises when the fault does not take hold
        return FakeGT()                                               # the ground truth

    def ticket(self, lab, pc, tries=5, gap_s=2.0):                    # same signature as faults.inject.ticket
        self.calls.append(("ticket", pc, tries))                      # record the call and the number of tries
        if self.heals and sum(1 for c in self.calls if c[0] == "ticket") > 1:  # the fault is gone by the second look
            return None                                               # the fault is gone by the second look
        return check() if self.visible else None                      # the user's complaint, or nothing

    def n_users(self, lab, seen=None):                                # same signature as faults.inject.n_users
        self.calls.append(("n_users", seen))                          # record the ticket that was passed along
        return 2                                                      # two users affected

    def reset(self, lab, gt):                                         # same signature as faults.reset.reset
        self.calls.append(("reset", gt is not None))                  # record whether a ground truth was passed
        return self.resets.pop(0) if self.resets else True            # scripted answer, True when the script is exhausted

    def fresh_session(self, old):                                     # same signature as faults.reset.fresh_session
        self.fresh.append(old)                                        # remember which session was closed
        return "FRESH-1"                                              # the new session id

    def api(self):                                                    # bundle the five fakes the way bank.real_api does
        return bank.FaultsApi(self.inject, self.ticket, self.n_users, self.reset, self.fresh_session)  # the FaultsApi record


def run(tmp_path, plan, api, k=2, lab=None):                         # one campaign over `plan`
    logs = []                                                         # log lines written by the campaign
    n = bank.run_campaign(lab or FakeLab(), plan, api.api(), tmp_path, k, logs.append, make_lab=lambda sid: FakeLab(sid))  # run the campaign on the fake lab with a fake lab factory
    return n, logs                                                    # instances measured, and the log


def read_runs(path):                                                 # runs.jsonl.gz as a list of dicts
    with gzip.open(path / "runs.jsonl.gz", "rt") as f:                # read the gzip members back as one stream
        return [json.loads(line) for line in f]                       # one dict per run


def read_instances(path):                                            # instances.jsonl as a list of dicts
    return [json.loads(line) for line in (path / "instances.jsonl").read_text().splitlines()]  # one dict per instance


FAULT, HEALTHY_SPEC = Spec("dns_service_down", 5, "tuning"), Spec("healthy", 2000, "healthy", host="")  # one fault instance and one healthy instance


def test_files_follow_data_md(tmp_path):                             # field names and counts of instances.jsonl and runs.jsonl.gz
    api = FakeApi()                                                   # a fake faults API with defaults
    n, _ = run(tmp_path, [FAULT, HEALTHY_SPEC], api, k=2)             # run both instances with 2 repetitions
    assert n == 2                                                     # both were measured
    insts, rows = read_instances(tmp_path), read_runs(tmp_path)       # read the files back
    assert [i["instance_id"] for i in insts] == [FAULT.instance_id, HEALTHY_SPEC.instance_id]  # instances are written in plan order
    assert set(insts[0]) == {"instance_id", "fault_id", "split", "seed", "ticket_pc", "host", "intf", "params", "n_users",  # exactly the DATA.md fields, nothing more
                             "visible", "ticket_label", "ticket_output", "ticket_seconds", "injected_at", "persisted", "reset_ok"}  # DATA.md, nothing more
    assert insts[0]["visible"] is True and insts[0]["ticket_label"] == "dns_fail" and insts[0]["n_users"] == 2  # the ticket and n_users come from the fake faults API
    assert insts[0]["ticket_output"] == "raw user check output" and insts[0]["ticket_seconds"] == 1.5  # ticket output and seconds are copied from the user check
    assert insts[0]["injected_at"] == 1000.0 and insts[0]["persisted"] is True and insts[0]["reset_ok"] is True  # injection time, persistence and reset outcome
    assert len(rows) == 2 * 2 * 15                                   # 2 instances x K=2 x 15 tools
    assert set(rows[0]) == {"instance_id", "fault_id", "split", "tool", "rep", "label", "seconds", "lines", "tokens",  # exactly the DATA.md run fields
                            "bytes_sent", "hops", "output", "ts"}    # DATA.md
    assert {r["label"] for r in rows} == {"ok"}                      # the fake lab is healthy everywhere
    for inst in insts:                                               # K x 15 runs per instance, every tool K times
        mine = [r for r in rows if r["instance_id"] == inst["instance_id"]]  # the runs of one instance
        assert sorted({r["tool"] for r in mine}) == sorted(catalog.TOOL_NAMES)  # all 15 tools ran
        assert all(sum(1 for r in mine if r["tool"] == t) == 2 for t in catalog.TOOL_NAMES)  # each K=2 times


def test_healthy_instance_is_not_injected(tmp_path):                 # healthy: no injection, no ticket, reset still checks the network
    api = FakeApi(visible=False)                                      # a healthy network shows no complaint
    run(tmp_path, [HEALTHY_SPEC], api, k=1)                           # run the healthy instance once
    assert ("inject", HEALTHY_SPEC.instance_id) not in api.calls      # nothing was injected
    inst = read_instances(tmp_path)[0]                                # its instance line
    assert inst["visible"] is False and inst["ticket_label"] == "ok" and inst["persisted"] is False  # invisible, ticket ok, nothing to persist
    assert ("reset", False) in api.calls                             # reset(lab, None)


def test_persisted_uses_a_second_ticket(tmp_path):                   # after the last tool the fault must still be visible
    api = FakeApi()                                                   # a fake API that sees the fault both times
    run(tmp_path, [FAULT], api, k=1)                                  # run one fault instance once
    tickets = [c for c in api.calls if c[0] == "ticket"]              # the two user-check calls of the instance
    assert len(tickets) == 2 and tickets[1][2] == bank.PERSIST_TRIES  # first check at injection, second after the tools


def test_a_fault_that_heals_is_flagged(tmp_path):                    # persisted False on a visible fault, and a warning in the log
    n, logs = run(tmp_path, [FAULT], FakeApi(heals=True), k=1)        # the fault is gone at the second look
    inst = read_instances(tmp_path)[0]                                # its instance line
    assert inst["visible"] is True and inst["persisted"] is False     # visible at the start, not persisted
    assert any("WARNING" in line and "healed" in line for line in logs)  # the person running E1 is warned


def test_order_of_runs_follows_rep_order(tmp_path):                  # the shuffled order is applied and recorded
    run(tmp_path, [FAULT], FakeApi(), k=2)                            # two repetitions
    rows = read_runs(tmp_path)                                        # the recorded runs
    for rep in (0, 1):                                                # each repetition
        assert [r["tool"] for r in rows if r["rep"] == rep] == bank.rep_order(FAULT.instance_id, rep)  # the recorded order is the seeded order


def test_rep_order_is_deterministic_and_varies():                    # seeded by (instance, repetition)
    a, b = bank.rep_order("x", 0), bank.rep_order("x", 0)             # same arguments twice
    assert a == b and sorted(a) == sorted(catalog.TOOL_NAMES)         # same order, and a permutation of the catalogue
    assert bank.rep_order("x", 1) != a                               # another repetition, another order
    assert bank.rep_order("y", 0) != a                               # another instance, another order


def test_resume_skips_complete_instances(tmp_path):                  # a second run over the same plan changes nothing
    run(tmp_path, [FAULT, HEALTHY_SPEC], FakeApi(), k=1)              # first run measures both instances
    before = ((tmp_path / "instances.jsonl").read_bytes(), (tmp_path / "runs.jsonl.gz").read_bytes())  # bytes of both files
    api2 = FakeApi()                                                  # a second fake API, to see what it is asked
    n, logs = run(tmp_path, [FAULT, HEALTHY_SPEC], api2, k=1)         # second run over the same plan
    assert n == 0 and api2.calls == []                               # nothing injected, nothing run
    assert before == ((tmp_path / "instances.jsonl").read_bytes(), (tmp_path / "runs.jsonl.gz").read_bytes())  # files untouched
    assert any("2 already complete" in line for line in logs)         # the log says what was skipped


def test_partial_resume_runs_only_the_missing_instance(tmp_path):    # the campaign was stopped after the first instance
    run(tmp_path, [FAULT], FakeApi(), k=1)                            # first run measures one instance
    api2 = FakeApi()                                                  # a second fake API
    n, _ = run(tmp_path, [FAULT, HEALTHY_SPEC], api2, k=1)            # second run over a longer plan
    assert n == 1 and ("inject", FAULT.instance_id) not in api2.calls  # only the new instance is measured, and the old one is not injected again
    assert len(read_instances(tmp_path)) == 2 and len(read_runs(tmp_path)) == 2 * 15  # two instance lines and 2 x 15 runs


def test_reset_failure_starts_a_fresh_session(tmp_path):             # DESIGN 5: close the sick session, continue on a new one
    second = Spec("dns_service_down", 6, "tuning")                    # a second fault instance
    api = FakeApi(resets=[False, True])                               # the first reset fails, the second works
    n, logs = run(tmp_path, [FAULT, second], api, k=1)                # run both instances
    assert n == 2 and api.fresh == ["S1"]                            # fresh_session got the old id
    insts = read_instances(tmp_path)                                  # the instance lines
    assert insts[0]["reset_ok"] is False and insts[1]["reset_ok"] is True  # the instance whose reset failed says so
    assert any("FRESH-1" in line for line in logs)                   # the new id is logged


def test_failed_injection_is_not_recorded_and_campaign_continues(tmp_path):  # a retry on the next run, no instance line now
    bad, good = Spec("dns_service_down", 7, "tuning"), Spec("dns_service_down", 8, "tuning")  # one instance that cannot be injected, and one that can
    api = FakeApi(inject_error={7})                                   # the first seed fails to inject
    n, logs = run(tmp_path, [bad, good], api, k=1)                    # run both
    assert n == 1 and [i["seed"] for i in read_instances(tmp_path)] == [8]  # only the good one is recorded
    assert any("INSTANCE FAILED" in line for line in logs)            # the failure is logged
    assert ("reset", False) in api.calls                             # cleaned up after the failure
    n2, _ = run(tmp_path, [bad, good], FakeApi(), k=1)               # next invocation measures the missing one
    assert n2 == 1 and sorted(i["seed"] for i in read_instances(tmp_path)) == [7, 8]  # the missing instance is measured at the next run


def test_invisible_instance_is_kept_with_its_runs(tmp_path):         # the likelihood builder excludes it, the bank keeps it
    run(tmp_path, [FAULT], FakeApi(visible=False), k=1)               # the user never saw a problem
    inst = read_instances(tmp_path)[0]                                # its instance line
    assert inst["visible"] is False and inst["ticket_label"] == "ok" and inst["ticket_output"] == "" and inst["persisted"] is False  # invisible, ticket ok, no output, nothing to persist
    assert len(read_runs(tmp_path)) == 15                             # its 15 runs are still kept


def test_unhardened_testbed_refuses_to_start(tmp_path):              # lab.harden() must have installed the DHCP hook on both PCs
    with pytest.raises(SystemExit):                                   # the campaign must stop before injecting anything
        run(tmp_path, [FAULT], FakeApi(), lab=FakeLab(hardened=False))  # run on a lab whose hardening fails
    assert not (tmp_path / "instances.jsonl").exists()                # nothing was written


def test_select_only_and_limit():                                    # --only and --limit narrow the plan
    plan = [Spec("dns_service_down", i, "tuning") for i in range(3)] + [Spec("host_incorrect_dns", 9, "tuning"), HEALTHY_SPEC]  # three of one fault, one of another, one healthy
    assert [s.seed for s in bank.select(plan, [], 0)] == [0, 1, 2, 9, 2000]  # no filter: everything, in plan order
    assert [s.seed for s in bank.select(plan, ["dns_service_down"], 0)] == [0, 1, 2]  # one fault
    assert [s.seed for s in bank.select(plan, ["dns_service_down,healthy"], 2)] == [0, 1, 2000]  # comma list, 2 of each
    assert [s.seed for s in bank.select(plan, ["healthy"], 1)] == [2000]  # only healthy, at most one


def test_store_appends_gzip_members_and_survives_truncation(tmp_path):  # runs.jsonl.gz is append-safe
    row = lambda n: {"instance_id": "i", "tool": "dig_name", "rep": n, "label": "ok"}  # a tiny run record
    store.append_runs(tmp_path, [row(0), row(1)])                    # first member
    store.append_runs(tmp_path, [row(2)])                            # second member
    assert [r["rep"] for r in store.load_runs(tmp_path)] == [0, 1, 2]  # two members are read as one stream
    path = tmp_path / "runs.jsonl.gz"                                 # the file the campaign appends to
    path.write_bytes(path.read_bytes()[:-30])                        # a crash cut the last member short
    assert {0, 1} <= {r["rep"] for r in store.load_runs(tmp_path)}   # the intact first member is still readable, no exception
    store.append_runs(tmp_path / "other", [row(1), row(1)])          # a repeated (instance, tool, rep) keeps one copy
    assert [r["rep"] for r in store.load_runs(tmp_path / "other")] == [1]  # a repeated key is stored once


def test_cli_list_prints_the_real_plan_without_touching_the_lab(tmp_path, capsys):  # `--list` needs no session: a bogus id must not matter
    assert bank.main(["--session", "NO-SUCH-SESSION", "--list", "--only", "healthy", "--out", str(tmp_path)]) == 0  # the plan is printed, the lab is never opened
    lines = capsys.readouterr().out.splitlines()                      # one line per planned instance
    assert len(lines) == 6 and all(line.startswith("todo healthy__") and line.endswith(" healthy") for line in lines)  # bank_plan() has 6 healthy instances
    store.append_instance(tmp_path, {"instance_id": lines[0].split()[1]})  # mark the first one as measured
    bank.main(["--session", "NO-SUCH-SESSION", "--list", "--only", "healthy", "--out", str(tmp_path)])  # print the plan again
    marks = [line.split()[0] for line in capsys.readouterr().out.splitlines()]  # first word of each line
    assert marks == ["done"] + ["todo"] * 5                           # one done, five todo


def test_n_users_gets_the_ticket_so_the_ticket_pc_counts(tmp_path):  # the ticket user check is handed to n_users
    api = FakeApi()                                                   # a fake faults API that records what n_users receives
    run(tmp_path, [FAULT], api, k=1)                                  # one visible instance
    seen = [c[1] for c in api.calls if c[0] == "n_users"]             # the ticket argument of each n_users call
    assert len(seen) == 1 and seen[0] is not None and seen[0].label == "dns_fail"  # the first abnormal user check was passed through


def test_intermittent_fault_still_hurts_one_user(tmp_path):          # a visible ticket never ends with zero users
    class Api(FakeApi):                                               # like the real n_users: the ticket PC counts without a second look
        def n_users(self, lab, seen=None):                            # the other PCs look fine on this second look
            return 1 if seen is not None else 0                       # only the ticket PC is hurt
    run(tmp_path, [FAULT], Api(), k=1)                                # one visible instance
    inst = read_instances(tmp_path)[0]                                # the written line
    assert inst["visible"] is True and inst["n_users"] == 1           # visible implies at least the ticket user


class FlakyLab(FakeLab):                                                                            # a lab where docker fails to run one command a given number of times
    """Like FakeLab, but the first `fails` executions of ping_web answer with docker's own error."""

    def __init__(self, fails=1, probe_fails=0, **kw):                                               # failed executions of the ping, failed health probes
        super().__init__(**kw)                                                                      # the healthy answers
        self.fails, self.probe_fails = fails, probe_fails                                           # what is left to fail

    def exec(self, host, command, timeout=30):                                                      # same signature as Lab.exec
        if command == catalog.command_for("ping_web", PC) and self.fails > 0:                       # the scripted failure
            self.fails -= 1                                                                         # one less to go
            return labmod.ExecResult(host, command, "Error response from daemon: container is not running\n", 0.01, 1, False)# docker could not run it
        return super().exec(host, command, timeout)                                                 # the healthy answer

    def probe(self):                                                                                # same name as Lab.probe
        if self.probe_fails > 0:                                                                    # the scripted failure
            self.probe_fails -= 1                                                                   # one less to go
            raise labmod.ExecFailure(labmod.ExecResult(PC, "probe", "", 25.0, -1, True), "docker exec timed out")# the look could not run
        return super().probe()                                                                      # a healthy probe


def test_a_failed_measurement_is_retried_once_and_logged(tmp_path, monkeypatch):                    # one failed exec does not lose the instance
    monkeypatch.setattr(bank, "RETRY_PAUSE_S", 0.0)                                                 # no pause in the test
    n, logs = run(tmp_path, [FAULT], FakeApi(), k=2, lab=FlakyLab(fails=1))                         # the first ping fails once
    rows = read_runs(tmp_path)                                                                      # what was written
    assert n == 1 and len(rows) == 2 * len(catalog.TOOL_NAMES)                                      # every run is there, once
    assert all(r["label"] == "ok" for r in rows if r["tool"] == "ping_web")                         # the retried run carries a measured label
    assert sum("MEASUREMENT RETRY" in line and "ping_web" in line for line in logs) == 1            # the retry is in the campaign log


def test_a_measurement_that_fails_twice_drops_the_instance(tmp_path, monkeypatch):                  # nothing is written from a failed measurement
    monkeypatch.setattr(bank, "RETRY_PAUSE_S", 0.0)                                                 # no pause in the test
    api = FakeApi()                                                                                 # records the reset
    n, logs = run(tmp_path, [FAULT], api, k=1, lab=FlakyLab(fails=2))                               # the ping fails on the retry too
    assert n == 0 and not (tmp_path / "instances.jsonl").exists() and not (tmp_path / "runs.jsonl.gz").exists()# no line, so a rerun measures it again
    assert any("INSTANCE FAILED" in line and "MeasurementError" in line for line in logs)           # logged as a failed measurement
    assert ("reset", True) in api.calls                                                             # the fault was undone


def test_a_start_up_probe_that_cannot_run_goes_to_recovery(tmp_path):                               # could not look is not healthy
    api = FakeApi()                                                                                 # records the reset
    n, logs = run(tmp_path, [FAULT], api, k=1, lab=FlakyLab(fails=0, probe_fails=1))                # the first health probe cannot run
    assert n == 1 and api.calls[0] == ("reset", False)                                              # a reset came first, then the campaign went on
    assert any("network not healthy at start" in line and "lab_exec" in line for line in logs)      # and the log says why
