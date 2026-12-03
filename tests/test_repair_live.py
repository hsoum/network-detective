"""Live checks of the nine repairs on a running campus_lan session: pytest -m live --session <id> tests/test_repair_live.py -s"""
import time                                                                                 # pauses while the lab settles
import pytest                                                                               # live marker and parametrisation
from lab import PATH_LINKS, PCS                                                             # intended design
from repair.catalog import HELPER, run_repair                                               # code under test

pytestmark = pytest.mark.live                                                               # skipped unless -m live and a session id are given

CASES = [("dns_service_down", "pc_1_1_1_1"), ("host_incorrect_dns", "pc_1_1_1_1"), ("dns_lookup_latency", "pc_1_1_1_1"),  # (fault, ticket PC) pairs: one incident per fault
         ("netem_random_loss", "pc_1_1_1_1"), ("link_packet_corruption", "pc_2_1_1_1"), ("ospf_neighbor_missing", "pc_2_1_1_1"),  # both user PCs appear
         ("host_incorrect_gateway", "pc_2_1_1_1"), ("link_capacity_bottleneck", "pc_1_1_1_1"),  # link faults go on the PC's own path
         ("incast_traffic_network_limitation", "pc_1_1_1_1")]                               # one incident per fault; both PCs are used


def inject_fault(lab, fault: str, pc: str) -> None:                                         # recipes from docs/RECON.md, severities from DESIGN section 3.3
    host, intf = PATH_LINKS[pc][1]                                                          # the link nearer the server that is not a distribution uplink
    if fault == "dns_service_down":                                                         # NIKA kills named
        lab.inject(fault, host_name="dns_server")                                           # pkill -9 named
    elif fault == "host_incorrect_dns":                                                     # NIKA plants a wrong resolver on the PC
        lab.inject(fault, host_name=pc)                                                     # needs lab.harden() so DHCP does not undo it
    elif fault == "dns_lookup_latency":                                                     # NIKA adds a netem delay on the DNS server
        lab.inject(fault, host_name="dns_server", delay_ms="1000")                          # 1 s on every reply
    elif fault == "netem_random_loss":                                                      # our own fault: lossy cable proxy
        lab.nika_python(HELPER, "loss", host, intf, "20")                                   # 20 % of the frames toward the PC are dropped
    elif fault == "link_packet_corruption":                                                 # NIKA's cable proxy with netem corrupt
        lab.inject(fault, host_name=host, intf_name=intf, corruption_percentage="20")       # 20 % corrupted
    elif fault == "ospf_neighbor_missing":                                                  # NIKA comments out the OSPF network lines
        lab.inject(fault, host_name=PCS[pc]["dist"])                                        # on the PC's gateway router
    elif fault == "host_incorrect_gateway":                                                 # NIKA points the default route at .254
        lab.inject(fault, host_name=pc)                                                     # on the ticket PC
    elif fault == "link_capacity_bottleneck":                                               # NIKA's cable proxy with a token bucket
        lab.inject(fault, host_name=host, intf_name=intf, rate="200kbit")                   # 200 kbit/s
    elif fault == "incast_traffic_network_limitation":                                      # NIKA adds delay and a rate cap on the load balancer
        lab.inject(fault, host_name="load_balancer", delay_ms="300")                        # 300 ms and 256 kbit/s


def wait_visible(lab, pc: str, seconds: float = 120.0) -> str:                              # until the user check is abnormal; returns its label
    end = time.monotonic() + seconds                                                        # give up here
    while time.monotonic() < end:                                                           # poll
        check = lab.user_check(pc)                                                          # what the user sees
        if not check.ok:                                                                    # the fault is visible
            return check.label                                                              # e.g. "dns_fail"
        time.sleep(2)                                                                       # look again shortly
    return "ok"                                                                             # never became visible


def wait_healthy(lab, seconds: float = 180.0) -> dict:                                      # until every probe item is True; returns the last probe
    end = time.monotonic() + seconds                                                        # give up here
    while True:                                                                             # at least one probe
        probe = lab.probe()                                                                 # users, OSPF, named, nginx, cables
        if all(probe.values()) or time.monotonic() > end:                                   # healthy, or out of time
            return probe                                                                    # the caller asserts
        time.sleep(3)                                                                       # look again shortly


@pytest.fixture(autouse=True)                                                               # runs around every live test
def healthy_lab(lab):                                                                       # the lab must be healthy before and after
    assert lab.harden() == {pc: True for pc in PCS}                                         # the DHCP hook that keeps resolver faults in place
    assert all(wait_healthy(lab).values()), "lab is not healthy before the test"            # never start from a broken lab
    yield                                                                                   # the test runs here
    probe = wait_healthy(lab)                                                               # whatever the test left behind
    assert all(probe.values()), f"lab left unhealthy: {[k for k, v in probe.items() if not v]}"  # make the failure loud


@pytest.mark.parametrize("fault,pc", CASES)                                                 # one test per fault
def test_correct_repair_clears_its_fault(lab, fault, pc):                                   # DESIGN section 5: every repair restores its own fault
    inject_fault(lab, fault, pc)                                                            # break the lab
    seen = wait_visible(lab, pc)                                                            # the user would notice
    assert seen != "ok", f"{fault} never became visible on {pc}"                            # otherwise the test proves nothing
    run = run_repair(lab, fault, pc)                                                        # measure mode: poll the user check up to 60 s
    r = run.result                                                                          # the record
    print(f"\nLIVE {fault:34s} {pc} seen={seen:11s} repair={r.seconds:6.2f}s settle={r.settle_seconds:5.2f}s "  # one line of numbers per fault, for the README
          f"changed={r.changed} cmd_ok={r.command_ok} up={r.service_up} new_failures={r.new_failures} host={r.host}")  # the numbers for the README
    assert r.action == f"repair_{fault}" and r.command_ok and r.changed                     # it did something and the commands worked
    assert r.service_up, f"service still down after {r.action}"                             # the user check passes
    assert r.new_failures == (), f"{r.action} broke {r.new_failures}"                       # and nothing else broke
    assert all(wait_healthy(lab).values())                                                  # the lab is back to its design


def test_wrong_repair_reports_its_side_effects(lab):                                        # OSPF restart while the real fault is DNS
    inject_fault(lab, "dns_service_down", "pc_1_1_1_1")                                     # the real problem
    assert wait_visible(lab, "pc_1_1_1_1") != "ok"                                          # visible
    run = run_repair(lab, "ospf_neighbor_missing", "pc_1_1_1_1")                            # a wrong diagnosis: nothing is wrong with OSPF
    r = run.result                                                                          # the record
    print(f"\nLIVE wrong repair_ospf_neighbor_missing on dns_service_down: repair={r.seconds:.2f}s settle={r.settle_seconds:.2f}s "  # one line of numbers for the wrong repair
          f"changed={r.changed} up={r.service_up} new_failures={r.new_failures} host={r.host}")  # the numbers for the README
    assert r.changed is True and r.host == PCS["pc_1_1_1_1"]["dist"]                        # the fallback restart always acts, on the PC's gateway router
    assert r.service_up is False and r.settle_seconds == 60.0                               # DNS is still dead: measure mode waited the full cap
    assert isinstance(r.new_failures, tuple)                                                # side effects are reported as a tuple (possibly empty)
    fix = run_repair(lab, "dns_service_down", "pc_1_1_1_1", settle_s=0.0)                   # the right repair, fixed mode: no waiting
    assert fix.result.changed and fix.result.settle_seconds == 0.0                          # fixed settle_s is echoed back
    assert all(wait_healthy(lab).values())                                                  # healthy again


def test_wrong_repairs_that_find_nothing_change_nothing(lab):                               # no-ops on a healthy lab (the "changed False" cases)
    for fault in ("host_incorrect_dns", "dns_lookup_latency", "netem_random_loss", "link_packet_corruption",  # every repair except the two restarts
                  "host_incorrect_gateway", "link_capacity_bottleneck", "incast_traffic_network_limitation"):  # all but the two restarts
        r = run_repair(lab, fault, "pc_1_1_1_1", settle_s=0.0).result                       # nothing is wrong, so nothing should change
        assert r.changed is False and r.host == "" and r.command_ok, f"{r.action}: {r}"     # a pure no-op
        assert r.service_up and r.new_failures == ()                                        # and harmless


def test_restart_type_repairs_always_act(lab):                                              # DESIGN section 5: a needless restart still counts as a change
    for fault, host in (("dns_service_down", "dns_server"), ("ospf_neighbor_missing", PCS["pc_1_1_1_1"]["dist"])):  # the two restarts
        run = run_repair(lab, fault, "pc_1_1_1_1")                                          # on a healthy lab, measure mode
        r = run.result                                                                      # the record
        print(f"\nLIVE needless {r.action}: repair={r.seconds:.2f}s settle={r.settle_seconds:.2f}s up={r.service_up} new_failures={r.new_failures}")  # numbers
        assert r.changed is True and r.host == host and r.command_ok                        # it acted
        assert r.service_up                                                                 # and the service came back
