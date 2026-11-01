"""Environments: ReplayEnv determinism, draws without replacement, clock; LiveEnv wiring against stub modules (no docker)."""

import importlib                                                                      # the real lab module, for its error class
import sys                                                                            # stub modules go into sys.modules
import time                                                                           # the live clock
import types                                                                          # build stub modules
from types import SimpleNamespace                                                     # light stand-ins for UserCheck
import pytest                                                                         # fixtures, raises
from agent.env import ReplayEnv, LiveEnv, draw_index, load_replay_data, settle_waits  # under test
from contracts import GroundTruth, MUST_FAULTS, RepairResult, ToolResult              # records
from agent_synth import TOOLS, build_world, make_model                                # synthetic bank, matrix and calibration


@pytest.fixture(scope="module")                             # built once for the whole module
def world(tmp_path_factory):                                # synthetic bank, matrix, tables and calibration
    """One synthetic world for the whole module."""
    return build_world(tmp_path_factory.mktemp("world"))    # bank, matrix, tables and calibration on disk


@pytest.fixture(scope="module")                              # built once for the whole module
def data(world):                                             # replay lookup tables
    """The replay lookup tables, loaded once."""
    return load_replay_data(world["bank"], world["matrix"])  # shared by all tests


@pytest.fixture(scope="module")                                                                         # built once for the whole module
def inst(world):                                                                                        # a scoring instance of the first fault
    """A scoring instance of the first fault."""
    return next(i for i in world["instances"] if i["split"] == "scoring" and i["fault_id"] == MUST_FAULTS[0])  # one instance


def env(world, data, inst, seed=5, **kw) -> ReplayEnv:                                                  # builds a fresh ReplayEnv
    """A fresh replay of one instance."""
    return ReplayEnv(None, None, world["calibration_dict"], inst["instance_id"], seed, data=data, **kw)  # preloaded data


def reps(e: ReplayEnv, tool: str, n: int) -> list[int]:                 # environment, tool, count -> repetition numbers served
    """The repetition numbers of n consecutive runs of a tool (the synthetic outputs start with 'tool rep label')."""
    return [int(e.run_tool(tool).output.split()[1]) for _ in range(n)]  # second word of the output


def test_draws_are_a_permutation_of_the_recorded_runs_then_reshuffled(world, data, inst):      # K draws are a permutation, and the next round is reshuffled
    e = env(world, data, inst)                                                                 # fresh replay
    first, second = reps(e, "ping_web", 5), reps(e, "ping_web", 5)                             # two rounds of K = 5
    assert sorted(first) == [0, 1, 2, 3, 4] and sorted(second) == [0, 1, 2, 3, 4]              # each run exactly once per round
    orders = {tuple(reps(env(world, data, inst, seed=s), "ping_web", 10)) for s in range(20)}  # many seeds
    assert len(orders) > 5                                                                     # the order depends on the seed
    differing = 0                                                                              # seeds whose second round differs from the first
    for s in range(20):                                                                        # many seeds
        r = reps(env(world, data, inst, seed=s), "ping_web", 10)                               # ten draws
        differing += r[:5] != r[5:]                                                            # compare the rounds
    assert differing > 0                                                                       # the second round is reshuffled, not a copy of the first


def test_same_seed_gives_the_same_replay(world, data, inst):                           # same seed, same replay
    a, b = env(world, data, inst, seed=9), env(world, data, inst, seed=9)              # twin replays
    for tool in ("ping_web", "dig_name", "ping_web", "tc_services"):                   # same requests
        ra, rb = a.run_tool(tool), b.run_tool(tool)                                    # same answers
        assert (ra.output, ra.seconds, ra.label) == (rb.output, rb.seconds, rb.label)  # identical
    assert a.elapsed() == b.elapsed()                                                  # and identical clocks


def test_each_tool_has_its_own_stream_independent_of_the_order_of_requests(world, data, inst):  # a tool's draws do not depend on the order of requests
    a, b = env(world, data, inst, seed=3), env(world, data, inst, seed=3)                       # same seed
    seq_a = {"dig_name": reps(a, "dig_name", 4)}                                                # a asks dig first
    seq_a["ping_web"] = reps(a, "ping_web", 4)                                                  # then ping
    seq_b = {"ping_web": reps(b, "ping_web", 4)}                                                # b asks ping first
    seq_b["dig_name"] = reps(b, "dig_name", 4)                                                  # then dig
    assert seq_a == seq_b                                                                       # the world the arms see does not depend on which test they chose first (paired design)


def test_clock_starts_at_the_ticket_check_and_advances_by_each_run(world, data, inst):           # the clock starts at the ticket check and advances by every run
    e = env(world, data, inst)                                                                   # fresh replay
    assert e.elapsed() == inst["ticket_seconds"]                                                 # the ticket check has run
    r1, r2 = e.run_tool("dig_name"), e.run_tool("ping_web")                                      # two tests
    assert e.elapsed() == pytest.approx(inst["ticket_seconds"] + r1.seconds + r2.seconds)        # their seconds were added
    e.advance(2.5)                                                                               # a model thinking
    assert e.elapsed() == pytest.approx(inst["ticket_seconds"] + r1.seconds + r2.seconds + 2.5)  # advance() moves the clock


def test_tool_result_carries_the_recorded_measurements(world, data, inst):           # the ToolResult carries the recorded measurements
    e = env(world, data, inst)                                                       # fresh replay
    r = e.run_tool("ping_web")                                                       # one run
    labels, base, lines, tokens, sent, hops = TOOLS["ping_web"]                      # what the synthetic bank recorded
    assert isinstance(r, ToolResult) and r.tool == "ping_web"                        # right record
    assert (r.lines, r.tokens, r.bytes_sent, r.hops) == (lines, tokens, sent, hops)  # sizes and traffic
    assert r.label in labels and r.abnormal == (r.label != "ok")                     # label and flag agree


def test_ticket_label_and_users_come_from_instances_jsonl(world, data, inst):           # ticket label and users come from instances.jsonl
    e = env(world, data, inst)                                                          # fresh replay
    assert e.ticket_label() == inst["ticket_label"] and e.n_users() == inst["n_users"]  # as recorded


def test_ticket_output_is_the_raw_user_check_text_of_instances_jsonl(world, data, inst):                # the ticket's raw text comes from instances.jsonl
    e = env(world, data, inst)                                                                          # fresh replay
    assert e.ticket_output() == inst["ticket_output"] and e.ticket_output().strip() and e.ticket_output() != e.ticket_label()  # as recorded: text, not the label


def test_tools_lists_the_recorded_tools(world, data, inst):  # the recorded tools, in file order
    assert env(world, data, inst).tools() == list(TOOLS)     # all six, in file order


def test_unknown_instance_tool_or_repair_fail_loudly(world, data, inst):  # unknown instance, tool or repair, and a negative seed, fail loudly
    with pytest.raises(KeyError, match="not in the bank"):                # no such instance
        ReplayEnv(None, None, None, "nope", 1, data=data)                 # bad id
    with pytest.raises(KeyError, match="no recorded runs"):               # no such tool
        env(world, data, inst).run_tool("traceroute_web")                 # not in this bank
    with pytest.raises(KeyError, match="repair matrix"):                  # no such repair
        env(world, data, inst).repair("not_a_fault")                      # not in the matrix
    with pytest.raises(ValueError, match="seed"):                         # numpy seeds cannot be negative
        env(world, data, inst, seed=-1)                                   # bad seed


def test_correct_repair_samples_a_matrix_row_and_advances_the_clock(world, data, inst):                 # a correct repair samples a matrix row and advances the clock
    e = env(world, data, inst)                                                                          # fresh replay
    start = e.elapsed()                                                                                 # clock before
    r = e.repair(inst["fault_id"])                                                                      # the right repair
    verify_s, cleanup_s = e.last_repair_timing()                                                        # realised values of the sampled row
    assert r.action == "repair_" + inst["fault_id"] and r.settle_seconds == world["calibration_dict"]["t_settle_s"][inst["fault_id"]]  # calibrated wait
    assert cleanup_s == 0.0 and r.new_failures == ()                                                    # a correct repair breaks nothing here
    assert e.elapsed() == pytest.approx(start + r.seconds + r.settle_seconds + verify_s)                # repair + wait + verification


def test_verification_passes_only_if_service_was_up_by_t_settle(world, data, inst):                  # verification passes only if service was up by T_settle
    f = inst["fault_id"]                                                                             # the true fault
    rows = [r for r in world["matrix_rows"] if r["fault_id"] == f and r["repair"] == "repair_" + f]  # 15 correct applications
    wait = world["calibration_dict"]["t_settle_s"][f]                                                # T_settle
    expected = sum(1 for r in rows if r["service_up"] and r["settle_seconds"] <= wait)               # those that pass at T_settle
    e = env(world, data, inst)                                                                       # fresh replay
    ups = [e.repair(f).service_up for _ in range(len(rows))]                                         # one full round of draws
    assert sum(ups) == expected and expected < len(rows)                                             # the slowest row fails: T_settle is the 95th percentile, not the maximum


def test_wrong_repair_fails_waits_t_settle_and_pays_cleanup_when_it_broke_something(world, data, inst):  # a wrong repair fails, waits T_settle, and pays clean-up if it broke something
    f, g = inst["fault_id"], MUST_FAULTS[3]                                                             # true fault, a different repair
    rows = [r for r in world["matrix_rows"] if r["fault_id"] == f and r["repair"] == "repair_" + g]     # its recorded applications
    e = env(world, data, inst)                                                                          # fresh replay
    for _ in rows:                                                                                      # one full round
        start = e.elapsed()                                                                             # clock before
        r = e.repair(g)                                                                                 # apply the wrong repair
        verify_s, cleanup_s = e.last_repair_timing()                                                    # realised values
        assert not r.service_up and r.settle_seconds == world["calibration_dict"]["t_settle_s"][g]      # fails; waits T_settle, not the 60 s poll cap
        assert (cleanup_s > 0.0) == bool(r.new_failures)                                                # clean-up time only when something broke
        assert e.elapsed() == pytest.approx(start + r.seconds + r.settle_seconds + verify_s + cleanup_s)  # no rollback is added


def test_repairs_are_drawn_without_replacement_too(world, data, inst):                               # repairs are drawn without replacement too
    f, g = inst["fault_id"], MUST_FAULTS[3]                                                          # true fault, a different repair
    rows = [r for r in world["matrix_rows"] if r["fault_id"] == f and r["repair"] == "repair_" + g]  # three recorded applications
    e = env(world, data, inst)                                                                       # fresh replay
    seen = {round(e.repair(g).seconds, 9) for _ in rows}                                             # one full round
    assert seen == {round(r["seconds"], 9) for r in rows} and len(seen) == len(rows)                 # each row once


def test_without_a_calibration_the_rows_own_wait_is_used(world, data, inst):  # without a calibration the row's own wait is used
    e = ReplayEnv(None, None, None, inst["instance_id"], 4, data=data)        # no calibration
    r = e.repair(inst["fault_id"])                                            # a correct repair
    assert r.service_up and 4.0 <= r.settle_seconds <= 12.0                   # the recorded time to stable service, and verification passes


def test_loading_from_paths_equals_preloaded_data(world, data, inst):                                   # paths and preloaded data give the same replay
    a = ReplayEnv(world["bank"], world["matrix"], str(world["calibration"]), inst["instance_id"], 6)    # from files, calibration as a path
    b = env(world, data, inst, seed=6)                                                                  # from preloaded data
    assert [a.run_tool("dig_name").output for _ in range(6)] == [b.run_tool("dig_name").output for _ in range(6)]  # same draws


def test_draw_index_is_a_stable_permutation_per_round():                     # a stable permutation per round
    for key in ("tool:a", "repair:b"):                                       # different streams
        for seed in (0, 1, 123456):                                          # different seeds
            first = [draw_index(seed, key, c, 5) for c in range(5)]          # round 0
            assert sorted(first) == [0, 1, 2, 3, 4]                          # a permutation
            assert first == [draw_index(seed, key, c, 5) for c in range(5)]  # and stable across calls


# ---- LiveEnv against stub modules -------------------------------------------------------------------------
def install_stubs(monkeypatch, calls: list):                                                            # monkeypatch, call log -> replaces the other packages by stubs
    """Replace tools.run, tools.catalog, repair.catalog and faults.inject by stubs that log their arguments."""
    def run_tool(lab, tool, pc):                                                                        # tools.run.run_tool
        calls.append(("run_tool", lab, tool, pc))                                                       # log
        return ToolResult(tool, pc, "out", 1.0, 2, 3, 0, 0, "ok", False)                                # a result
    def repair(lab, fault_id, pc, settle_s=None):                                                       # repair.catalog.repair
        calls.append(("repair", lab, fault_id, pc, settle_s))                                           # log
        return RepairResult("repair_" + fault_id, pc, 3.0, True, True, settle_s, True, ("ospf:r1",) if fault_id == "dns_service_down" else (), ())  # a result
    def ticket(lab, pc, tries=5, gap_s=2.0):                                                            # faults.inject.ticket
        calls.append(("ticket", lab, pc))                                                               # log
        return SimpleNamespace(label="dns_fail", output="inet_ok\n;; connection refused\n---\ncode=000")  # a UserCheck-like object
    def n_users(lab, seen=None):                                                                        # faults.inject.n_users(lab, seen)
        calls.append(("n_users", lab))                                                                  # log
        return 2                                                                                        # two PCs affected
    for name, attrs in (("tools.run", {"run_tool": run_tool}), ("tools.catalog", {"TOOL_NAMES": ("dig_name", "ping_web")}),  # stub modules
                        ("repair.catalog", {"repair": repair}), ("faults.inject", {"ticket": ticket, "n_users": n_users})):  # and their contents
        mod = types.ModuleType(name)                                                                    # empty module
        mod.__dict__.update(attrs)                                                                      # fill it
        monkeypatch.setitem(sys.modules, name, mod)                                                     # visible to importlib.import_module


GT = GroundTruth("dns_service_down", "dns_server", "", {}, "pc_1_1_1_1", "iid", 1000, "sess", 100.0)  # a ground truth injected at t = 100


def test_live_env_calls_the_other_packages_with_the_session_and_the_ticket_pc(monkeypatch):             # LiveEnv passes the session and the ticket PC to the other packages
    calls = []                                                                                          # what the stubs saw
    install_stubs(monkeypatch, calls)                                                                   # replace the packages
    live = LiveEnv("LAB", GT, {"dns_service_down": 12.0}, calibration={"verify_seconds_median": 1.5, "c_dmg_s": {"dns_service_down": 30.0}})  # build
    assert live.tools() == ["dig_name", "ping_web"]                                                     # catalogue
    assert live.ticket_label() == "dns_fail" and live.ticket_label() == "dns_fail"                      # asked once, cached
    assert live.ticket_output() == "inet_ok\n;; connection refused\n---\ncode=000"                      # the UserCheck's raw output, from the same single check
    assert live.n_users() == 2 and live.n_users() == 2                                                  # measured once, cached
    assert live.run_tool("dig_name").tool == "dig_name"                                                 # delegated
    result = live.repair("dns_service_down")                                                            # delegated with the calibrated wait
    assert calls.count(("ticket", "LAB", "pc_1_1_1_1")) == 1 and calls.count(("n_users", "LAB")) == 1   # cached calls
    assert ("run_tool", "LAB", "dig_name", "pc_1_1_1_1") in calls                                       # arguments passed through
    assert ("repair", "LAB", "dns_service_down", "pc_1_1_1_1", 12.0) in calls                           # settle_s from settle_s_by_repair
    assert result.settle_seconds == 12.0 and result.new_failures == ("ospf:r1",)                        # returned as the repair package gave it
    assert live.last_repair_timing() == (1.5, 30.0)                                                     # verification median and the measured clean-up of this repair


def test_live_env_elapsed_is_wall_clock_since_injection(monkeypatch):  # elapsed is wall-clock time since injection
    monkeypatch.setattr(time, "time", lambda: 160.0)                   # now = 160, injected at 100
    assert LiveEnv("LAB", GT, {}).elapsed() == 60.0                    # seconds since injection


def test_live_env_estimates_verification_from_the_residual_without_a_calibration(monkeypatch):  # without a calibration the verification time is the residual of the wall clock
    install_stubs(monkeypatch, [])                                                              # replace the packages
    clock = iter([1000.0, 1020.0])                                                              # repair() starts at 1000 and ends at 1020
    monkeypatch.setattr(time, "time", lambda: next(clock))                                      # scripted wall clock
    live = LiveEnv("LAB", GT, {"host_incorrect_dns": 10.0})                                     # no calibration
    live.repair("host_incorrect_dns")                                                           # stub reports 3 s repair + 10 s wait, so 7 s remain for verification and probes
    assert live.last_repair_timing() == pytest.approx((7.0, 0.0))                               # residual, and no clean-up (nothing broke)


def test_live_env_refuses_a_repair_without_a_calibrated_wait(monkeypatch):  # a repair needs a calibrated settling wait
    install_stubs(monkeypatch, [])                                          # replace the packages
    with pytest.raises(KeyError, match="settling time"):                    # T_settle must come from the calibration
        LiveEnv("LAB", GT, {}).repair("dns_service_down")                   # no entry


def test_live_env_invisible_instance_has_no_ticket(monkeypatch):      # an invisible instance has no ticket
    install_stubs(monkeypatch, [])                                    # replace the packages
    sys.modules["faults.inject"].ticket = lambda lab, pc, **kw: None  # no abnormal check
    with pytest.raises(RuntimeError, match="invisible"):              # nothing to diagnose
        LiveEnv("LAB", GT, {}).ticket_label()                         # asks for the ticket


def test_settle_waits_come_from_the_calibration(world):                                                 # settle_waits come from the calibration
    model = make_model(world)                                                                           # cost model with the world's calibration
    waits = settle_waits(model)                                                                         # what LiveEnv needs
    assert set(waits) == set(MUST_FAULTS) and all(waits[f] == world["calibration_dict"]["t_settle_s"][f] > 0.0 for f in MUST_FAULTS)  # one wait per repair


def test_live_n_users_passes_the_ticket_so_a_visible_intermittent_incident_is_not_zero(monkeypatch):    # the ticket check counts without a second check
    calls = []                                                                                          # what the stubs saw
    install_stubs(monkeypatch, calls)                                                                   # replace the packages
    seen = []                                                                                           # second arguments the stub received
    def n_users(lab, seen_check=None):                                                                  # faults.inject.n_users(lab, seen)
        seen.append(seen_check)                                                                         # log it
        return 1 if seen_check is not None else 0                                                       # without the ticket an intermittent fault may look healthy
    sys.modules["faults.inject"].n_users = n_users                                                      # swap the stub
    live = LiveEnv("LAB", GT, {"dns_service_down": 12.0})                                               # no ticket given: it is fetched
    assert live.n_users() == 1 and seen[0] is not None and seen[0].label == "dns_fail"                  # the ticket was passed


def failed_exec(tool="dig_name"):                                                                   # a failed docker exec, as tools.run.run_tool raises it
    """The error of a measurement that could not run (tools.run.MeasurementError is a lab.ExecFailure)."""
    lab = importlib.import_module("lab")                                                            # the real module: only records and the error class are used
    return lab.ExecFailure(lab.ExecResult("pc_1_1_1_1", "dig web99.local", "", 15.0, -1, True), f"{tool}: docker exec timed out")# killed at its budget


def test_live_run_tool_retries_a_failed_measurement_once_and_records_it(monkeypatch):               # one failed exec is not an observation and not the end
    calls = []                                                                                      # what the stubs saw
    install_stubs(monkeypatch, calls)                                                               # replace the packages
    good, left = sys.modules["tools.run"].run_tool, [failed_exec()]                                 # the working stub, and one failure to serve first
    def flaky(lab, tool, pc):                                                                       # tools.run.run_tool that fails once
        if left:                                                                                    # the first call
            calls.append(("failed", tool))                                                          # log it
            raise left.pop()                                                                        # the measurement could not run
        return good(lab, tool, pc)                                                                  # the second call measures
    sys.modules["tools.run"].run_tool = flaky                                                       # swap the stub
    live = LiveEnv("LAB", GT, {}, retry_pause_s=0.0)                                                # no pause in the test
    assert live.run_tool("dig_name").label == "ok"                                                  # the second measurement is the answer
    assert [c[0] for c in calls] == ["failed", "run_tool"]                                          # exactly one retry
    assert len(live.measurement_retries) == 1 and live.measurement_retries[0]["tool"] == "dig_name" # recorded on the environment
    assert "timed out" in live.measurement_retries[0]["reason"]                                     # with the reason


def test_live_run_tool_raises_when_the_retry_fails_too(monkeypatch):                                # two failures: the incident cannot be measured
    calls = []                                                                                      # what the stubs saw
    install_stubs(monkeypatch, calls)                                                               # replace the packages
    def dead(lab, tool, pc):                                                                        # tools.run.run_tool that never works
        calls.append(("failed", tool))                                                              # log it
        raise failed_exec(tool)                                                                     # the measurement could not run
    sys.modules["tools.run"].run_tool = dead                                                        # swap the stub
    live = LiveEnv("LAB", GT, {}, retry_pause_s=0.0)                                                # no pause in the test
    with pytest.raises(importlib.import_module("lab").ExecFailure):                                 # no ToolResult is made up
        live.run_tool("ping_web")                                                                   # ask
    assert len(calls) == 2                                                                          # one try and one retry, no more
