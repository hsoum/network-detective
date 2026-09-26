"""Offline tests of the reset decisions and the self-test flow, against a stub lab that answers with lines captured live (docs/RECON.md)."""
from types import SimpleNamespace                                    # tiny records for the stub's answers
import faults.__main__ as cli                                        # the self-test flow under test
import faults.reset as reset_mod                                     # the reversals under test
from contracts import GroundTruth                                    # the record reset() receives
from faults.inject import InjectError                                # raised by a failed injection
from faults.sampler import make_instance                             # an incident to run through the flow

FQ_CODEL = "qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 "  # healthy eth0
NETEM = "qdisc netem 8001: root refcnt 2 limit 1000 delay 1s seed 14350721943812737366"  # dns_lookup_latency on dns_server
ROUTE_OK = "eth0             UP             10.1.1.10/24 \n---\ndefault via 10.1.1.1 dev eth0 "  # `ip -4 -br addr` and `ip route show default`, healthy
ROUTE_BAD = "eth0             UP             10.1.1.10/24 \n---\ndefault via 10.1.1.254 dev eth0 "  # after host_incorrect_gateway
NO_ADDRESS = "eth0             UP             \n---\n"               # the PC lost its DHCP lease (no address, no route)
ROUTE_OK_PC2 = ROUTE_OK.replace("10.1.1", "10.2.1")                  # the same real line on pc_2, whose subnet and gateway are 10.2.1.x


class StubLab:                                                       # just enough of lab.Lab for the reversals
    """Answers `exec` from a script and records every command, so a test can see what was (not) done."""

    session_id = "stub"                                              # a session id for the ground truth

    def __init__(self, answers: dict[tuple[str, str], str], proxies: list[str] | None = None):  # (host, start of command) -> output
        self.answers, self.calls, self._proxies = answers, [], proxies or []  # script, log of (host, command), cable proxies present

    def exec(self, host: str, command: str, timeout: float = 30):    # same call shape as Lab.exec
        self.calls.append((host, command))                           # remember it
        for (h, start), out in self.answers.items():                 # first matching scripted answer wins
            if h == host and command.startswith(start):              # same host, command begins as scripted
                return SimpleNamespace(output=out)                   # the only attribute the reversals read
        return SimpleNamespace(output="")                            # anything else prints nothing

    def proxies(self) -> list[str]:                                  # same call shape as Lab.proxies
        return self._proxies                                         # scripted

    def sent(self, host: str, word: str) -> bool:                    # was a command containing `word` sent to `host`?
        return any(h == host and word in c for h, c in self.calls)   # search the log


def test_default_qdisc_is_left_alone():                              # nothing to undo on a healthy host
    lab = StubLab({("dns_server", "tc qdisc show"): FQ_CODEL})       # fq_codel is the default
    assert reset_mod._clear_qdisc(lab, "dns_server") == []           # found nothing
    assert not lab.sent("dns_server", "qdisc del")                   # and deleted nothing


def test_netem_qdisc_is_deleted():                                   # the dns_lookup_latency fault
    lab = StubLab({("dns_server", "tc qdisc show"): NETEM})          # delay 1s present
    assert reset_mod._clear_qdisc(lab, "dns_server") == ["tc qdisc del on dns_server"]  # undone
    assert lab.sent("dns_server", "tc qdisc del dev eth0 root")      # with the right command


def test_gateway_is_restored_only_when_wrong():                      # host_incorrect_gateway
    lab = StubLab({("pc_1_1_1_1", "ip -4 -br addr"): ROUTE_BAD, ("pc_2_1_1_1", "ip -4 -br addr"): ROUTE_OK_PC2})  # pc_1 broken, pc_2 fine
    assert reset_mod._restore_gateway(lab) == ["restore default route on pc_1_1_1_1"]  # only pc_1
    assert lab.sent("pc_1_1_1_1", "ip route add default via 10.1.1.1")  # with the designed gateway
    assert not lab.sent("pc_2_1_1_1", "ip route add")                # pc_2 untouched


def test_gateway_is_not_touched_without_an_address():                # a PC that lost its lease gets its route back from DHCP
    lab = StubLab({("pc_1_1_1_1", "ip -4 -br addr"): NO_ADDRESS, ("pc_2_1_1_1", "ip -4 -br addr"): ROUTE_OK_PC2})  # pc_1 has no address
    assert reset_mod._restore_gateway(lab) == []                     # nothing done
    assert not lab.sent("pc_1_1_1_1", "ip route add")                # in particular no route added to an interface without address


def test_a_stopped_dhclient_is_resumed_where_it_is_stopped():        # inject() freezes it for host_incorrect_gateway only
    lab = StubLab({("pc_1_1_1_1", "ps -o stat="): "T\n", ("pc_2_1_1_1", "ps -o stat="): "S\n"})  # pc_1 stopped, pc_2 sleeping as usual
    assert reset_mod.resume_dhclient(lab) == ["resume dhclient on pc_1_1_1_1"]  # only pc_1
    assert lab.sent("pc_1_1_1_1", "pkill -CONT dhclient")            # with the right signal
    assert not lab.sent("pc_2_1_1_1", "pkill")                       # pc_2 untouched


def test_gateway_reversal_resumes_dhclient_before_restoring_the_route():  # the order the coordinator asked for
    lab = StubLab({("pc_1_1_1_1", "ps -o stat="): "T\n", ("pc_2_1_1_1", "ps -o stat="): "S\n",  # pc_1's client is frozen
                   ("pc_1_1_1_1", "ip -4 -br addr"): ROUTE_BAD, ("pc_2_1_1_1", "ip -4 -br addr"): ROUTE_OK_PC2})  # and its route is wrong
    actions = reset_mod._reverse(lab, ground_truth("host_incorrect_gateway", "pc_1_1_1_1"))  # targeted reversal
    assert actions == ["resume dhclient on pc_1_1_1_1", "restore default route on pc_1_1_1_1"]  # in that order
    commands = [c for h, c in lab.calls if h == "pc_1_1_1_1"]        # what pc_1 was sent
    resume = next(i for i, c in enumerate(commands) if "pkill -CONT dhclient" in c)  # when the client was resumed
    route = next(i for i, c in enumerate(commands) if "ip route add default via 10.1.1.1" in c)  # when the route was restored
    assert resume < route                                            # resumed first


def test_the_sweep_resumes_a_stopped_dhclient():                     # gt=None: whenever one is found
    lab = StubLab({("pc_2_1_1_1", "ps -o stat="): "T\n", ("pc_1_1_1_1", "ps -o stat="): "S\n"})  # pc_2's client is stopped
    assert "resume dhclient on pc_2_1_1_1" in reset_mod._reverse(lab, None)  # found and resumed


def test_other_faults_leave_dhclient_alone():                        # a targeted reset of any other fault sends nothing about dhclient
    lab = StubLab({("dns_server", "pgrep -a named"): "30 /usr/sbin/named -f -u bind\n"})  # named running
    reset_mod._reverse(lab, ground_truth("dns_service_down", "dns_server"))  # reverse a DNS fault
    assert not any("dhclient" in c for _, c in lab.calls)            # no command mentions the DHCP client


def test_resolv_conf_is_restored_when_wrong_or_when_nika_left_a_backup():  # host_incorrect_dns, dns_lookup_latency
    lab = StubLab({("pc_1_1_1_1", "cat /etc/resolv.conf"): "nameserver 192.0.2.1\n",  # pc_1: the planted resolver
                   ("pc_2_1_1_1", "cat /etc/resolv.conf"): "nameserver 10.200.0.2\n/etc/resolv.conf.nika_bak\n"})  # pc_2: right content, NIKA's backup lying around
    assert reset_mod._restore_resolv(lab) == ["restore resolv.conf on pc_1_1_1_1", "restore resolv.conf on pc_2_1_1_1"]  # both fixed
    healthy = StubLab({("pc_1_1_1_1", "cat /etc/resolv.conf"): "nameserver 10.200.0.2\n", ("pc_2_1_1_1", "cat /etc/resolv.conf"): "nameserver 10.200.0.2\n"})  # both fine
    assert reset_mod._restore_resolv(healthy) == []                  # nothing to do


def test_frr_is_restored_only_on_routers_with_commented_network_lines():  # ospf_neighbor_missing
    lab = StubLab({("router_core_1", "grep -c"): "3\n", ("router_core_2", "grep -c"): "0\n"})  # core_1 has the fault
    assert reset_mod._restore_frr(lab, ("router_core_1", "router_core_2")) == ["restore frr.conf and restart frr on router_core_1"]  # only core_1
    assert lab.sent("router_core_1", "cp /etc/frr/frr.conf.bak /etc/frr/frr.conf && service frr restart")  # DESIGN section 5
    assert not lab.sent("router_core_2", "service frr restart")      # core_2 untouched


def ground_truth(fault_id: str, host: str, intf: str = "") -> GroundTruth:  # a ground truth for the dispatch tests
    return GroundTruth(fault_id, host, intf, {}, "pc_1_1_1_1", "x", 0, "stub", 0.0)  # only fault, host and interface matter here


def test_ground_truth_reversal_touches_only_what_its_fault_needs():  # the targeted reset, not the sweep
    lab = StubLab({("dns_server", "pgrep -a named"): "30 /usr/sbin/named -f -u bind\n"})  # named is running
    actions = reset_mod._reverse(lab, ground_truth("dns_service_down", "dns_server"))  # reverse a DNS-down fault
    assert actions == []                                             # named was running: nothing to undo
    assert {h for h, _ in lab.calls} == {"dns_server"}               # and no other host was even looked at


def test_sweep_looks_everywhere():                                   # gt=None: every reversal that finds something
    lab = StubLab({("pc_1_1_1_1", "ip -4 -br addr"): ROUTE_BAD, ("pc_2_1_1_1", "ip -4 -br addr"): ROUTE_OK_PC2,  # a wrong gateway on pc_1
                   ("dns_server", "tc qdisc show"): NETEM,           # and a delay on the DNS server
                   ("dns_server", "pgrep -a named"): "30 /usr/sbin/named -f -u bind\n"})  # named running
    actions = reset_mod._reverse(lab, None)                          # sweep
    assert "restore default route on pc_1_1_1_1" in actions and "tc qdisc del on dns_server" in actions  # found both
    assert {h for h, _ in lab.calls} >= {"dns_server", "load_balancer", "pc_1_1_1_1", "router_core_1"}  # looked at servers, PCs and routers


def test_a_reversal_that_crashes_does_not_stop_the_others(monkeypatch):  # the health probe judges, not the exception
    def boom(lab, *args):                                            # a reversal that fails
        raise TimeoutError("docker is slow")                         # as a docker call could
    boom.__name__ = "_restore_resolv"                                # shown in the report
    monkeypatch.setattr(reset_mod, "_restore_resolv", boom)          # swap it in
    lab = StubLab({("pc_1_1_1_1", "ip -4 -br addr"): ROUTE_BAD, ("pc_2_1_1_1", "ip -4 -br addr"): ROUTE_OK_PC2})  # a wrong gateway to fix
    actions = reset_mod._reverse(lab, None)                          # sweep
    assert any("_restore_resolv raised" in a for a in actions)       # the crash is reported
    assert "restore default route on pc_1_1_1_1" in actions          # and the later reversals still ran


# ---- the self-test flow, with every collaborator replaced -------------------------------------------------------------
def patch_flow(monkeypatch, *, inject_error: str | None = None, visible: bool = True, artifact: bool = True, healthy: bool = True):  # fake the lab-facing calls
    """Replace inject/ticket/n_users/artifact_present/reset_report in the CLI module and record what was reset."""
    seen = {"reset_with": "not called"}                              # filled by the fake reset

    def fake_inject(lab, spec):                                      # pretend to inject
        if inject_error:                                             # or to fail
            raise InjectError(inject_error)                          # the way inject() fails
        return ground_truth(spec.fault_id, spec.host, spec.intf)     # a ground truth for the spec

    def fake_reset(lab, gt):                                         # pretend to reset
        seen["reset_with"] = gt                                      # remember what it was given
        return reset_mod.ResetReport(healthy, 1.5, ("did something",), {"named": healthy})  # a report

    monkeypatch.setattr(cli, "inject", fake_inject)                  # injection
    monkeypatch.setattr(cli, "ticket", lambda lab, pc, **kw: SimpleNamespace(label="dns_fail", ok=False, pc=pc) if visible else None)  # the user's complaint
    monkeypatch.setattr(cli, "n_users", lambda lab, seen=None: 2)    # users hurt
    monkeypatch.setattr(cli, "artifact_present", lambda lab, spec: artifact)  # persistence
    monkeypatch.setattr(cli, "proxy_qdisc", lambda lab, spec: "qdisc netem 800d: root refcnt 2 limit 1000 loss 20% seed 6150546770638538912")  # the evidence line of cable faults
    monkeypatch.setattr(cli, "reset_report", fake_reset)             # reversal
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)           # do not wait 30 s in a unit test
    return seen                                                      # to inspect


def test_selftest_row_of_a_clean_run(monkeypatch):                   # inject ok, visible, persists, resets
    seen = patch_flow(monkeypatch)                                   # everything works
    row = cli.selftest_one(object(), make_instance("dns_service_down", 0), 30.0, None)  # one cycle
    assert [row[c] for c in ("inject_ok", "visible", "persisted_30s", "reset_ok")] == [True, True, True, True]  # all pass
    assert row["ticket_label"] == "dns_fail" and row["n_users"] == 2  # what the user saw
    assert isinstance(seen["reset_with"], GroundTruth)               # reset got the ground truth


def test_selftest_row_columns_follow_the_contract():                 # results/faults_selftest.csv header
    assert cli.COLUMNS == ["fault_id", "seed", "instance_id", "inject_ok", "effective_s", "ticket_label", "visible",  # the order given in the brief
                           "n_users", "persisted_30s", "reset_ok", "reset_s"]  # and nothing else


def test_selftest_row_when_the_fault_heals_itself(monkeypatch):      # persistence fails
    patch_flow(monkeypatch, artifact=False)                          # the artifact is gone after 30 s
    row = cli.selftest_one(object(), make_instance("host_incorrect_dns", 0), 30.0, None)  # one cycle
    assert row["inject_ok"] is True and row["persisted_30s"] is False  # injected, but did not persist


def test_selftest_row_of_an_invisible_fault(monkeypatch):            # no user would call
    patch_flow(monkeypatch, visible=False)                           # every user check is fine
    row = cli.selftest_one(object(), make_instance("netem_random_loss", 0), 30.0, None)  # one cycle
    assert row["visible"] is False and row["ticket_label"] == "ok"   # DATA.md: "ok" when invisible
    assert row["persisted_30s"] is True                              # the artifact is still there, which is all persistence means for an invisible fault


def test_selftest_row_of_a_failed_injection_still_resets_everything(monkeypatch):  # inject raises
    seen = patch_flow(monkeypatch, inject_error="NIKA said no")      # injection fails
    row = cli.selftest_one(object(), make_instance("dns_lookup_latency", 0), 30.0, None)  # one cycle
    assert row["inject_ok"] is False and row["reset_ok"] is True     # failed to inject, lab healthy afterwards
    assert seen["reset_with"] is None                                # no ground truth: reset ran the full sweep


def test_selftest_records_a_failed_reset(monkeypatch):               # the lab stays unhealthy
    patch_flow(monkeypatch, healthy=False)                           # the probe never passes
    row = cli.selftest_one(object(), make_instance("dns_service_down", 0), 30.0, None)  # one cycle
    assert row["reset_ok"] is False and row["reset_s"] == 1.5        # reported as failed, with the time it took


def test_default_selftest_instances_are_the_plan_tuning_instances():  # balanced coverage of severities and places
    args = SimpleNamespace(instances="tuning", repeat=3, seed_start=0)  # command-line defaults
    picked = cli.pick_instances("link_capacity_bottleneck", args)    # three instances
    assert len(picked) == 3 and {s.split for s in picked} == {"tuning"}  # tuning only
    assert len({s.severity_token for s in picked}) == 3              # every severity once
    literal = cli.pick_instances("link_capacity_bottleneck", SimpleNamespace(instances="seeds", repeat=3, seed_start=0))  # literal seeds
    assert [s.seed for s in literal] == [0, 1, 2]                    # 0, 1, 2


def test_the_gateway_fault_is_checked_for_persistence_over_90_s():   # its DHCP client is frozen; a lease would undo the fault in 42-55 s
    assert cli.SETTLE_S == {"host_incorrect_gateway": 90.0} and cli.DEFAULT_SETTLE_S == 30.0  # 90 s for it, 30 s for the others
