"""The nine repairs and their bookkeeping, offline: parsers on real outputs, the repair logic on a scripted lab."""
import subprocess                                                                           # the NIKA helper call can time out
from types import SimpleNamespace                                                           # a stand-in for subprocess.CompletedProcess
import pytest                                                                               # fixtures and expected exceptions
from contracts import MUST_FAULTS                                                           # the nine fault ids
from lab import ExecResult, UserCheck                                                       # records the real Lab returns
from repair import catalog                                                                  # module under test
from repair.catalog import (REPAIR_NAMES, default_gateways, has_fault_qdisc, last_int, nameservers, repair,  # the functions under test, part one
                            root_qdisc, run_repair)                                         # functions under test
from repair.verify import new_failures, verify                                              # the other half of the package

# Real outputs, captured on the live lab on 2026-10-14 (docs/RECON.md and this package's own runs).
FQ_CODEL = "qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 \n"  # healthy
NETEM_DELAY = "qdisc netem 8001: root refcnt 2 limit 1000 delay 1s seed 14350721943812737366\n"  # dns_lookup_latency 1000 ms
INCAST = ("qdisc netem 1: root refcnt 2 limit 1000 delay 300ms seed 15955785765949915492\n"  # incast: delay at the root ...
          "qdisc tbf 10: parent 1:1 rate 256Kbit burst 128Kb lat 0us \n")                   # ... and a token bucket below it
WRONG_ROUTE = "default via 10.1.1.254 dev eth0 \n"                                          # host_incorrect_gateway
GOOD_ROUTE = "default via 10.1.1.1 dev eth0 \n"                                             # healthy pc_1
HEALTHY_PROBE = {"user:pc_1_1_1_1": True, "user:pc_2_1_1_1": True, "ospf:router_dist_1_1": True, "named": True, "cables": True}  # shape of lab.probe()


class Clock:                                                                                # a clock that only moves when the code sleeps or a fake command "takes" time
    def __init__(self):                                                                     # starts at zero
        self.now = 0.0                                                                      # virtual seconds

    def perf_counter(self) -> float:                                                        # same name as time.perf_counter
        return self.now                                                                     # the virtual time

    def sleep(self, seconds: float) -> None:                                                # same name as time.sleep
        self.now += seconds                                                                 # time passes without waiting


class FakeLab:                                                                              # the parts of lab.Lab that catalog.py uses, scripted by the test
    session_id = "fake"                                                                     # never used for anything real

    def __init__(self, clock, exec_reply=None, checks=(), probes=(), nika=None):            # what the fake lab will answer
        self.clock = clock                                                                  # shared virtual clock
        self.exec_reply = exec_reply or (lambda host, command: "")                          # (host, command) -> output text, or (text, exit code)
        self.checks = list(checks)                                                          # successive user checks: True = ok
        self.probes = list(probes)                                                          # successive health probes
        self.nika = nika or (lambda *args: SimpleNamespace(returncode=0, stdout="none\n", stderr=""))  # helper reply
        self.calls: list[tuple[str, str]] = []                                              # every (host, command) that was run

    def exec(self, host, command, timeout=30):                                              # same shape as Lab.exec
        self.calls.append((host, command))                                                  # remember it
        reply = self.exec_reply(host, command)                                              # scripted answer
        out, code = reply if isinstance(reply, tuple) else (reply, 0)                       # plain text means exit code 0
        return ExecResult(host, command, out, 0.01, code, False)                            # the record the repairs read

    def user_check(self, pc):                                                               # same shape as Lab.user_check
        ok = self.checks.pop(0) if len(self.checks) > 1 else self.checks[0]                 # the last scripted value repeats
        self.clock.now += 0.5                                                               # a check takes half a second
        return UserCheck(pc, "ok" if ok else "dns_fail", ok, 3.0, "200" if ok else "000", 0.0, 0.0, 0.0, 0.5, "")  # the record

    def probe(self):                                                                        # same shape as Lab.probe
        return dict(self.probes.pop(0) if len(self.probes) > 1 else self.probes[0])         # the last scripted probe repeats

    def nika_python(self, script, *args, timeout=300):                                      # same shape as Lab.nika_python
        self.calls.append(("nika", " ".join(args)))                                         # remember the helper call
        return self.nika(*args)                                                             # scripted reply (may raise TimeoutExpired)


@pytest.fixture                                                                             # makes `clock` a pytest fixture
def clock(monkeypatch):                                                                     # replaces time inside catalog.py by the virtual clock
    c = Clock()                                                                             # new clock for each test
    monkeypatch.setattr(catalog, "time", c)                                                 # perf_counter and sleep now use virtual time
    return c                                                                                # tests may read the elapsed virtual time


def broken(**changes):                                                                      # a probe dict with some items broken
    return {**HEALTHY_PROBE, **changes}                                                     # same keys as the healthy probe


# ---- names, parsers ------------------------------------------------------------------------------
def test_repair_names_follow_must_faults():                                                 # same order, repair_ prefix
    assert REPAIR_NAMES == tuple(f"repair_{f}" for f in MUST_FAULTS)                        # exactly the contract
    assert tuple(catalog.REPAIRS) == MUST_FAULTS                                            # one function per fault, same order


def test_root_qdisc_and_fault_detection_on_real_outputs():                                  # netem and tbf are faults, fq_codel is the design
    assert root_qdisc(FQ_CODEL) == "fq_codel" and not has_fault_qdisc(FQ_CODEL)             # healthy interface
    assert root_qdisc(NETEM_DELAY) == "netem" and has_fault_qdisc(NETEM_DELAY)              # DNS delay fault
    assert root_qdisc(INCAST) == "netem" and has_fault_qdisc(INCAST)                        # the tbf child must not hide the netem root
    assert root_qdisc("") == "" and not has_fault_qdisc("")                                 # nothing printed: nothing to remove
    assert not has_fault_qdisc("qdisc noqueue 0: root refcnt 2 \n")                         # noqueue is a kernel default too


def test_default_gateways_and_nameservers_on_real_outputs():                                # what the PC has now versus the design
    assert default_gateways(WRONG_ROUTE) == ["10.1.1.254"]                                  # the fault's route
    assert default_gateways(GOOD_ROUTE) == ["10.1.1.1"]                                     # the designed route
    assert default_gateways(WRONG_ROUTE + GOOD_ROUTE) == ["10.1.1.254", "10.1.1.1"]         # two default routes
    assert default_gateways("") == []                                                       # none at all
    assert nameservers("nameserver 192.0.2.1\n") == ["192.0.2.1"]                           # NIKA's fake resolver
    assert nameservers("nameserver 10.200.0.2\n") == ["10.200.0.2"]                         # the designed resolver
    assert nameservers("search local\nnameserver 10.200.0.2\nnameserver 8.8.8.8\n") == ["10.200.0.2", "8.8.8.8"]  # other lines ignored


def test_last_int_reads_grep_counts():                                                      # grep -c output, with or without noise
    assert last_int("3\n") == 3 and last_int("0\n") == 0                                    # plain counts
    assert last_int("grep: /etc/frr/frr.conf: No such file or directory\n0\n") == 0         # error text before the count
    assert last_int("") == 0 and last_int("not a number") == 0                              # nothing usable counts as zero


# ---- verification and new failures -----------------------------------------------------------------
def test_new_failures_lists_items_healthy_before_and_broken_after():                        # DESIGN section 5
    before = broken(named=False, **{"user:pc_1_1_1_1": False})                              # two items already broken
    after = broken(named=False, cables=False, **{"user:pc_1_1_1_1": True})                  # one fixed, one newly broken
    assert new_failures(before, after) == ("cables",)                                       # only healthy-then-broken counts
    assert new_failures(HEALTHY_PROBE, HEALTHY_PROBE) == ()                                 # nothing changed
    assert new_failures(broken(named=False), HEALTHY_PROBE) == ()                           # repairs only fixed things
    assert new_failures(HEALTHY_PROBE, broken(named=False, cables=False)) == ("named", "cables")  # probe order is kept
    assert new_failures(HEALTHY_PROBE, {"named": False}) == ("named",)                      # an item missing after is not counted


def test_verify_is_the_user_check(clock):                                                   # lab.user_check(pc).ok
    assert verify(FakeLab(clock, checks=[True]), "pc_1_1_1_1") is True                      # service works
    assert verify(FakeLab(clock, checks=[False]), "pc_1_1_1_1") is False                    # service does not


# ---- run_repair: settling, probes, result record -----------------------------------------------------
def test_measure_mode_polls_until_ok(clock):                                                # settle_seconds = wait before the check that passed
    lab = FakeLab(clock, checks=[False, False, True], probes=[broken(**{"user:pc_1_1_1_1": False}), HEALTHY_PROBE])  # two failures, then ok
    run = run_repair(lab, "dns_service_down", "pc_1_1_1_1")                                 # measure mode (settle_s None)
    r = run.result                                                                          # the record
    assert r.service_up is True and r.new_failures == ()                                    # fixed, nothing broken
    assert r.settle_seconds == pytest.approx(5.0)                                           # (0.5 check + 2 pause) x 2 before the passing check starts
    assert run.verify_seconds == 0.5                                                        # duration of the final check
    assert r.action == "repair_dns_service_down" and r.host == "dns_server"                 # named after the repair; the host it restarted
    assert r.changed is True and r.command_ok is True and r.undo == ()                      # restart always acts; no rollback exists


def test_measure_mode_gives_up_at_the_cap(clock):                                           # service never comes back
    lab = FakeLab(clock, checks=[False], probes=[broken(**{"user:pc_1_1_1_1": False})])     # always failing
    r = repair(lab, "dns_service_down", "pc_1_1_1_1")                                       # measure mode
    assert r.service_up is False                                                            # still down
    assert r.settle_seconds == 60.0                                                         # the cap
    assert clock.now < 60.0 + 3.0 + 2.5                                                     # the loop stops right after the cap, no endless polling


def test_fixed_mode_sleeps_then_checks_once(clock):                                         # settle_s = x
    lab = FakeLab(clock, checks=[True], probes=[HEALTHY_PROBE])                             # one check, ok
    r = repair(lab, "dns_service_down", "pc_1_1_1_1", settle_s=7.0)                         # fixed settling time
    assert r.settle_seconds == 7.0 and r.service_up is True                                 # the wait asked for, verified once
    assert clock.now == pytest.approx(7.5)                                                  # slept 7 s, then one check of 0.5 s


def test_new_failures_come_from_the_two_probes(clock):                                      # healthy before, broken after
    lab = FakeLab(clock, checks=[True], probes=[HEALTHY_PROBE, broken(named=False)])        # the repair "broke" named
    assert repair(lab, "dns_service_down", "pc_1_1_1_1").new_failures == ("named",)         # reported


def test_unknown_fault_or_pc_is_refused(clock):                                             # fail loudly
    lab = FakeLab(clock, checks=[True], probes=[HEALTHY_PROBE])                             # never reached
    with pytest.raises(ValueError):                                                         # no repair for this name
        repair(lab, "not_a_fault", "pc_1_1_1_1")                                            # bad fault id
    with pytest.raises(ValueError):                                                         # not a user PC
        repair(lab, "dns_service_down", "dns_server")                                       # bad ticket PC
    assert lab.calls == []                                                                  # nothing was run on the lab


# ---- each repair's localisation and "changed" ---------------------------------------------------------
def run_with(clock, fault, replies, pc="pc_1_1_1_1", nika=None):                            # run one repair on a scripted lab, return (result, commands)
    lab = FakeLab(clock, exec_reply=replies, checks=[True], probes=[HEALTHY_PROBE], nika=nika)  # healthy afterwards
    return repair(lab, fault, pc), lab.calls                                                # result and the commands that were issued


def test_dns_service_down_always_acts_even_on_a_healthy_resolver(clock):                    # restart-type repair
    r, calls = run_with(clock, "dns_service_down", lambda h, c: "active\n")                 # named "answers" fine
    assert r.changed is True and r.host == "dns_server"                                     # still counts as a change
    assert calls == [("dns_server", "systemctl restart named && systemctl is-active named")]  # one command


def test_host_incorrect_dns_changes_only_a_wrong_resolver(clock):                           # rewrite only when needed
    r, calls = run_with(clock, "host_incorrect_dns", lambda h, c: "nameserver 192.0.2.1\n")  # wrong resolver
    assert r.changed is True and r.host == "pc_1_1_1_1"                                     # fixed on the ticket PC
    assert any("printf 'nameserver 10.200.0.2" in c for _, c in calls)                      # the rewrite was issued
    r, calls = run_with(clock, "host_incorrect_dns", lambda h, c: "nameserver 10.200.0.2\n")  # already right
    assert r.changed is False and r.host == "" and r.command_ok is True                     # a no-op
    assert not any("printf" in c for _, c in calls)                                         # nothing was written


def test_dns_lookup_latency_removes_only_a_fault_queue(clock):                              # non-default root qdisc on dns_server
    r, calls = run_with(clock, "dns_lookup_latency", lambda h, c: NETEM_DELAY)              # netem present
    assert r.changed is True and r.host == "dns_server"                                     # removed
    assert ("dns_server", "tc qdisc del dev eth0 root") in calls                            # the command
    r, calls = run_with(clock, "dns_lookup_latency", lambda h, c: FQ_CODEL)                 # default queue
    assert r.changed is False and not any("del" in c for _, c in calls)                     # left alone


def test_gateway_is_restored_only_when_wrong(clock):                                        # the design gateway of the ticket PC
    r, calls = run_with(clock, "host_incorrect_gateway", lambda h, c: WRONG_ROUTE)          # route via .254
    assert r.changed is True and any("ip route add default via 10.1.1.1 dev eth0" in c for _, c in calls)  # pc_1's gateway
    r, calls = run_with(clock, "host_incorrect_gateway", lambda h, c: "default via 10.2.1.1 dev eth0 \n", pc="pc_2_1_1_1")  # pc_2 is right
    assert r.changed is False and len(calls) == 1                                           # only the look


def test_incast_stops_senders_and_clears_the_queue(clock):                                  # killing is by process name, never by command line
    def reply(host, command):                                                               # iperf3 runs on the load balancer only
        if "pgrep -x iperf3" in command:                                                    # the kill command
            return "2\n" if host == "load_balancer" else "0\n"                              # two servers on the target
        return INCAST                                                                       # tc qdisc show
    r, calls = run_with(clock, "incast_traffic_network_limitation", reply)                  # both parts act
    assert r.changed is True and r.host == "load_balancer"                                  # one host, listed once
    assert all("pkill -f" not in c for _, c in calls)                                       # -f would match the shell that runs the command
    r, calls = run_with(clock, "incast_traffic_network_limitation", lambda h, c: FQ_CODEL if "tc " in c else "0\n")  # nothing to do
    assert r.changed is False and r.host == ""                                              # a no-op


def test_ospf_restores_a_router_that_lost_its_network_lines(clock):                         # first rule: commented lines
    def reply(host, command):                                                               # core_3 lost two lines, the others none
        if "grep -c '^[[:space:]]*# network'" in command:                                   # the look at frr.conf
            return "2\n" if host == "router_core_3" else "0\n"                              # count
        return ""                                                                           # the restore command prints nothing
    r, calls = run_with(clock, "ospf_neighbor_missing", reply)                              # path of pc_1: dist_1_1, core_1, core_3, sar
    assert r.changed is True and r.host == "router_core_3"                                  # the router that lost them
    assert ("router_core_3", catalog.RESTORE_FRR) in calls                                  # restore + restart
    assert not any("vtysh" in c for _, c in calls)                                          # the neighbour count was not needed


def test_ospf_restarts_the_router_most_behind_its_design(clock):                            # second rule: fewest Full neighbours against the design
    counts = {"router_dist_1_1": 1, "router_core_1": 2, "router_core_3": 3, "server_access_router": 0}  # core_1 at 2/3, sar at 0/1
    def reply(host, command):                                                               # no commented lines anywhere
        return "0\n" if "# network" in command else f"{counts[host]}\n"                     # grep for comments, or the Full count
    r, calls = run_with(clock, "ospf_neighbor_missing", reply)                              # sar has the lowest share (0)
    assert r.host == "server_access_router" and r.changed is True                           # restarted there
    assert ("server_access_router", "service frr restart") in calls                         # plain restart


def test_ospf_tie_goes_to_the_router_nearer_the_pc(clock):                                  # path order breaks ties
    counts = {"router_dist_1_1": 1, "router_core_1": 3, "router_core_3": 0, "server_access_router": 0}  # core_3 and sar both at 0
    r, _ = run_with(clock, "ospf_neighbor_missing", lambda h, c: "0\n" if "# network" in c else f"{counts[h]}\n")  # same rule
    assert r.host == "router_core_3"                                                        # earlier in path_routers(pc)


def test_ospf_falls_back_to_the_ticket_pcs_distribution_router(clock):                      # third rule: everything looks fine, restart anyway
    counts = {"router_dist_2_1": 1, "router_core_2": 3, "router_core_3": 3, "server_access_router": 1}  # healthy numbers for pc_2
    r, _ = run_with(clock, "ospf_neighbor_missing", lambda h, c: "0\n" if "# network" in c else f"{counts[h]}\n", pc="pc_2_1_1_1")  # pc_2's path
    assert r.host == "router_dist_2_1" and r.changed is True                                # the PC's own gateway router, always acts


def test_cable_repair_inspects_the_path_links_in_order_and_waits_for_ospf(clock):           # one helper call, three links
    full = iter(["1\n", "2\n", "3\n"])                                                      # core_3 counts rise to its design value of 3
    def reply(host, command):                                                               # the wait asks both routers for Full neighbours
        return next(full) if host == "router_core_3" else "3\n"                             # core_1 is already at 3
    seen = {}                                                                               # the helper's arguments
    def nika(*args):                                                                        # helper found the proxy on the second link
        seen["args"] = args                                                                 # remember what it was asked
        return SimpleNamespace(returncode=0, stdout="removed router_core_3:eth0 router_core_3 router_core_1\n", stderr="")  # stdout of the helper when it found a proxy
    r, calls = run_with(clock, "link_packet_corruption", reply, nika=nika)                  # the correct repair for corruption
    assert seen["args"] == ("remove_first", "router_core_1:eth2", "router_core_3:eth0", "server_access_router:eth7")  # PATH_LINKS order
    assert r.changed is True and r.host == "router_core_3,router_core_1"                    # both ends of the replaced cable
    assert sum(1 for h, c in calls if h == "router_core_3") == 3                            # polled until the design count of 3 was back
    assert clock.now >= 4.0                                                                 # two pauses of 2 s while OSPF re-formed


def test_the_three_cable_repairs_are_one_procedure():                                       # DEVIATIONS 10
    funcs = {catalog.REPAIRS[f] for f in ("netem_random_loss", "link_packet_corruption", "link_capacity_bottleneck")}  # the function object behind each of the three faults
    assert len(funcs) == 1                                                                  # same function object


def test_cable_repair_with_no_proxy_is_a_no_op(clock):                                      # every link is a plain cable
    r, calls = run_with(clock, "netem_random_loss", lambda h, c: "", nika=lambda *a: SimpleNamespace(returncode=0, stdout="none\n", stderr=""))  # scripted helper that finds no proxy
    assert r.changed is False and r.host == "" and r.command_ok is True                     # nothing found, nothing changed
    assert calls == [("nika", "remove_first router_core_1:eth2 router_core_3:eth0 server_access_router:eth7")]  # no OSPF wait


def test_cable_repair_reports_a_failed_helper(clock):                                       # nonzero exit, empty output, timeout
    bad = lambda *a: SimpleNamespace(returncode=1, stdout="", stderr="Traceback")           # helper crashed
    r, _ = run_with(clock, "netem_random_loss", lambda h, c: "", nika=bad)                  # run
    assert r.command_ok is False and r.changed is False                                     # unknown, reported as not ok
    def hang(*a):                                                                           # helper never answers
        raise subprocess.TimeoutExpired("helper", 300)                                      # what subprocess.run raises
    r, _ = run_with(clock, "netem_random_loss", lambda h, c: "", nika=hang)                 # run
    assert r.command_ok is False and r.changed is False                                     # same
