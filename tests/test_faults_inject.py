"""Offline tests of inject(), ticket() and n_users() against a stub lab; the lines it answers with were captured live (docs/RECON.md)."""
from types import SimpleNamespace                                    # tiny records for the stub's answers
import pytest                                                        # raises()
import faults.inject as inj                                          # the module under test
from lab import UserCheck                                            # the record ticket() returns
from faults.sampler import InstanceSpec, make_instance               # the incident to inject

WRONG_ROUTE = "default via 10.1.1.254 dev eth0 \n"                   # `ip route show default` on pc_1 after host_incorrect_gateway (p2_host_incorrect_gateway.log)
GOOD_ROUTE = "default via 10.1.1.1 dev eth0 \n"                      # the same command on a healthy pc_1
HEALTHY_PROBE = {"user:pc_1_1_1_1": True, "user:pc_2_1_1_1": True, "ospf:router_core_1": True, "named": True, "nginx": True, "cables": True}  # every item True


class StubLab:                                                       # just enough of lab.Lab for inject()
    """Scripted lab: the route answer, the health probe and NIKA's exit status are set by the test."""

    session_id = "stub"                                              # copied into the ground truth

    def __init__(self, route=WRONG_ROUTE, probe=None, hardened=None, nika_rc=0, first_probe=None):  # what the stub will answer
        self.route, self.probe_items = route, dict(probe or HEALTHY_PROBE)  # route text and health items
        self.probe_items_first, self.probes = first_probe, 0         # a different answer for the first look, and a counter of looks
        self.commands, self.dhclient_state = [], "T\n"               # every (host, command) sent; ps shows T (stopped) once the client was frozen
        self.hardened, self.nika_rc, self.injected = hardened or {"pc_1_1_1_1": True, "pc_2_1_1_1": True}, nika_rc, []  # hook result, exit status, injections seen

    def harden(self):                                                # same call shape as Lab.harden
        return self.hardened                                         # scripted

    def probe(self):                                                 # same call shape as Lab.probe
        self.probes += 1                                             # count the looks
        if self.probe_items_first is not None and self.probes == 1:  # a transient problem on the first look only
            return self.probe_items_first                            # scripted
        return self.probe_items                                      # scripted

    def exec(self, host, command, timeout=30):                       # same call shape as Lab.exec
        self.commands.append((host, command))                        # remember every command
        if "ip route show default" in command:                       # the artifact check of host_incorrect_gateway
            out = self.route                                         # scripted
        elif "ps -o stat=" in command:                               # the state of the DHCP client after the freeze
            out = self.dhclient_state                                # scripted
        elif "pgrep -a named" in command:                            # the artifact check of dns_service_down
            out = "NONE\n"                                           # named is gone
        else:                                                        # nothing else is ever asked here
            out = ""                                                 # prints nothing
        return SimpleNamespace(output=out)                           # the only attribute inject() reads

    def inject(self, fault_id, **params):                            # same call shape as Lab.inject
        self.injected.append((fault_id, params))                     # remember what NIKA was asked
        return SimpleNamespace(returncode=self.nika_rc, stdout="", stderr="boom" if self.nika_rc else "")  # a finished process

    def user_check(self, pc):                                        # scripted below by tests that need it
        raise NotImplementedError                                    # not used by inject()


def gateway_spec() -> InstanceSpec:                                  # an incident whose artifact check needs only the route
    return make_instance("host_incorrect_gateway", 0)                # pc_1 (seed 0)


def test_inject_returns_the_ground_truth(monkeypatch):               # the happy path
    monkeypatch.setattr(inj.time, "sleep", lambda s: None)           # never wait in a unit test
    lab, spec = StubLab(), gateway_spec()                            # a lab where the route is wrong after NIKA ran
    gt = inj.inject(lab, spec)                                       # inject
    assert lab.injected == [("host_incorrect_gateway", {"host_name": "pc_1_1_1_1"})]  # NIKA got the right --set values
    assert (gt.fault_id, gt.host, gt.intf, gt.params) == ("host_incorrect_gateway", "pc_1_1_1_1", "", {"host_name": "pc_1_1_1_1", "dhclient": "stopped"})  # what we broke
    assert (gt.ticket_pc, gt.instance_id, gt.seed, gt.session_id) == ("pc_1_1_1_1", spec.instance_id, 0, "stub")  # and for whom
    assert gt.injected_at > 1.7e9                                    # a Unix time


def test_the_gateway_fault_freezes_dhclient_on_the_ticket_pc_only(monkeypatch):  # DHCP would otherwise undo it within a minute
    monkeypatch.setattr(inj.time, "sleep", lambda s: None)           # never wait in a unit test
    lab = StubLab()                                                  # a lab where the route is wrong and ps shows the client stopped
    gt = inj.inject(lab, gateway_spec())                             # inject
    frozen = [(h, c) for h, c in lab.commands if "pkill -STOP dhclient" in c]  # freeze commands sent
    assert frozen == [("pc_1_1_1_1", "pkill -STOP dhclient")]        # to the PC that holds the fault, once
    assert gt.params["dhclient"] == "stopped"                        # and the ground truth says so
    assert "dhclient" not in gateway_spec().params                   # while the incident description is unchanged


def test_no_other_fault_freezes_dhclient(monkeypatch):               # their addresses have lease lifetimes and would expire
    monkeypatch.setattr(inj.time, "sleep", lambda s: None)           # never wait in a unit test
    lab = StubLab()                                                  # named looks dead to this stub
    gt = inj.inject(lab, make_instance("dns_service_down", 0))       # a DNS fault
    assert not any("pkill -STOP" in c for _, c in lab.commands)      # no command stopped the DHCP client
    assert "dhclient" not in gt.params                               # and the ground truth has no such marker


def test_inject_resumes_a_dhclient_left_stopped_by_an_earlier_run(monkeypatch):  # a crashed campaign must not leak into the next fault
    monkeypatch.setattr(inj.time, "sleep", lambda s: None)           # never wait in a unit test
    lab = StubLab()                                                  # ps shows T on both PCs from the start
    inj.inject(lab, make_instance("dns_service_down", 0))            # a fault that must not run with a frozen client
    resumed = [(h, c) for h, c in lab.commands if "pkill -CONT dhclient" in c]  # resume commands sent
    assert {h for h, _ in resumed} == {"pc_1_1_1_1", "pc_2_1_1_1"}   # on both PCs, before anything was injected


def test_a_dhclient_that_stays_awake_fails_the_injection(monkeypatch):  # the instance would heal by itself
    monkeypatch.setattr(inj.time, "sleep", lambda s: None)           # never wait in a unit test
    cleaned = []                                                     # reset calls seen
    monkeypatch.setattr(inj, "reset", lambda lab, gt: cleaned.append(gt) or True)  # a reset that works
    lab = StubLab()                                                  # route is wrong
    lab.dhclient_state = "S\n"                                       # but ps still shows the client sleeping, not stopped
    with pytest.raises(inj.InjectError, match="could not stop dhclient"):  # reported
        inj.inject(lab, gateway_spec())                              # try
    assert cleaned == [None]                                         # the full sweep ran


def test_inject_refuses_when_the_hook_is_missing(monkeypatch):       # DESIGN 3.2: no hardening, no faults
    lab = StubLab(hardened={"pc_1_1_1_1": True, "pc_2_1_1_1": False})  # the hook is not on pc_2
    with pytest.raises(inj.InjectError, match="harden"):             # refused
        inj.inject(lab, gateway_spec())                              # try
    assert lab.injected == []                                        # NIKA was never called


def test_inject_refuses_a_lab_that_is_not_healthy(monkeypatch):      # a leftover from an earlier incident
    monkeypatch.setattr(inj.time, "sleep", lambda s: None)           # never wait in a unit test
    lab = StubLab(probe={**HEALTHY_PROBE, "named": False})           # named is down
    with pytest.raises(inj.InjectError, match="named"):              # refused, and the message names the broken item
        inj.inject(lab, gateway_spec())                              # try
    assert lab.injected == [] and lab.probes == inj.PRE_LOOKS        # NIKA was never called, after the allowed number of looks


def test_inject_looks_again_before_refusing(monkeypatch):            # one slow user check on a busy machine is not a leftover
    monkeypatch.setattr(inj.time, "sleep", lambda s: None)           # never wait in a unit test
    lab = StubLab(first_probe={**HEALTHY_PROBE, "user:pc_1_1_1_1": False})  # the first look sees a slow check, the second is fine
    gt = inj.inject(lab, gateway_spec())                             # injects normally
    assert gt.fault_id == "host_incorrect_gateway" and lab.probes == 2  # after exactly two looks


def test_a_failed_nika_command_cleans_up_and_raises(monkeypatch):    # exit status != 0
    cleaned = []                                                     # reset calls seen
    monkeypatch.setattr(inj, "reset", lambda lab, gt: cleaned.append(gt) or True)  # a reset that works
    lab = StubLab(nika_rc=1)                                         # NIKA fails
    with pytest.raises(inj.InjectError, match="exit 1"):             # reported with its status
        inj.inject(lab, gateway_spec())                              # try
    assert cleaned == [None]                                         # the full sweep ran, without a ground truth


def test_a_fault_that_never_appears_is_reported(monkeypatch):        # NIKA said fine, the lab disagrees
    monkeypatch.setattr(inj.time, "sleep", lambda s: None)           # never wait in a unit test
    monkeypatch.setattr(inj, "EFFECTIVE_TIMEOUT_S", -1)              # the budget is already spent
    monkeypatch.setattr(inj, "reset", lambda lab, gt: True)          # cleanup works
    lab = StubLab(route=GOOD_ROUTE)                                  # the route was never changed
    with pytest.raises(inj.InjectError, match="not effective"):      # reported
        inj.inject(lab, gateway_spec())                              # try


def test_a_healthy_instance_injects_nothing():                       # the control group
    lab = StubLab()                                                  # a healthy lab
    spec = make_instance("healthy", 2000)                            # nothing to break
    gt = inj.inject(lab, spec)                                       # returns at once
    assert lab.injected == [] and gt.fault_id == "healthy" and gt.instance_id == "healthy__2000"  # NIKA untouched, truth says healthy


def check(pc: str, ok: bool) -> UserCheck:                           # a user check with only the fields the tests read
    return UserCheck(pc, "ok" if ok else "dns_fail", ok, 8.0, "200" if ok else "000", 0.0, 0.0, 0.0, 1.0, "")  # label, ok, numbers, seconds, output


class ChecksLab:                                                     # a lab whose user checks follow a script
    def __init__(self, results: dict[str, list[bool]]):              # pc -> successive answers
        self.results, self.asked = results, []                       # script and log of PCs asked

    def user_check(self, pc):                                        # same call shape as Lab.user_check
        self.asked.append(pc)                                        # remember
        return check(pc, self.results[pc].pop(0))                    # the next scripted answer


def test_ticket_is_the_first_abnormal_check(monkeypatch):            # DESIGN 3.5
    monkeypatch.setattr(inj.time, "sleep", lambda s: None)           # never wait in a unit test
    lab = ChecksLab({"pc_1_1_1_1": [True, True, False, False]})      # fine, fine, broken
    seen = inj.ticket(lab, "pc_1_1_1_1")                             # the user's complaint
    assert seen is not None and seen.label == "dns_fail"             # the third look
    assert lab.asked == ["pc_1_1_1_1"] * 3                           # and the user stopped looking there


def test_an_invisible_fault_has_no_ticket(monkeypatch):              # five fine looks
    monkeypatch.setattr(inj.time, "sleep", lambda s: None)           # never wait in a unit test
    lab = ChecksLab({"pc_1_1_1_1": [True] * 5})                      # always fine
    assert inj.ticket(lab, "pc_1_1_1_1") is None                     # nobody calls
    assert len(lab.asked) == 5                                       # after five looks


def test_n_users_counts_failing_pcs():                               # DESIGN 6.5
    lab = ChecksLab({"pc_1_1_1_1": [False], "pc_2_1_1_1": [True]})   # pc_1 broken, pc_2 fine
    assert inj.n_users(lab) == 1                                     # one user hurt


def test_n_users_counts_the_ticket_pc_without_asking_again():        # an intermittent fault looks fine on a second look
    lab = ChecksLab({"pc_2_1_1_1": [False]})                         # only pc_2 may be asked
    seen = check("pc_1_1_1_1", False)                                # the ticket came from pc_1
    assert inj.n_users(lab, seen) == 2                               # pc_1 counted from the ticket, pc_2 from its own check
    assert lab.asked == ["pc_2_1_1_1"]                               # pc_1 was not asked a second time
