"""The user check's labels, on outputs captured live on 2026-10-14 (docs/RECON.md)."""
import pytest                                                        # exception checks

import lab as labmod                                                 # Lab, ExecResult and ExecFailure
from lab import classify_user_check                                  # the function under test

HEALTHY = """inet_ok
web99.local.		3600	IN	A	10.200.0.7
;; Query time: 7 msec
;; SERVER: 10.200.0.2#53(10.200.0.2) (UDP)
---
code=200 dns=0.007379 conn=0.010312 total=0.860706"""               # both PCs, healthy lab

DNS_DOWN = """inet_ok
;; communications error to 10.200.0.2#53: connection refused
---
code=000 dns=0.000000 conn=0.000000 total=0.008149"""               # dns_service_down: lookup refused, curl gives up at once

LATENCY = """inet_ok
web99.local.		3600	IN	A	10.200.0.7
;; Query time: 1002 msec
---
code=200 dns=1.006709 conn=1.011064 total=1.877782"""               # dns_lookup_latency 1000 ms

BOTTLENECK = """inet_ok
web99.local.		3600	IN	A	10.200.0.7
;; Query time: 4 msec
---
code=200 dns=0.007635 conn=0.011289 total=8.482332"""               # link_capacity_bottleneck 200 kbit

NO_LEASE = """;; UDP setup with 10.200.0.2#53(10.200.0.2) for web99.local failed: network unreachable.
---
code=000 dns=0.000000 conn=0.000000 total=0.000123"""               # PC lost its DHCP lease (no inet_ok marker)


def test_healthy_is_ok():                                            # the normal case
    assert classify_user_check(HEALTHY)[0] == "ok"                   # label
    assert classify_user_check(HEALTHY)[1] == 7.0                    # dig query time parsed


def test_dns_down_is_dns_fail():                                     # resolver dead
    assert classify_user_check(DNS_DOWN)[0] == "dns_fail"            # no answer and no page


def test_latency_is_dns_slow():                                      # resolver late
    assert classify_user_check(LATENCY)[0] == "dns_slow"             # page came, lookup took 1 s


def test_bottleneck_is_slow():                                       # capped link
    assert classify_user_check(BOTTLENECK)[0] == "slow"              # fast lookup, 8.5 s page


def test_lost_lease_is_no_address():                                 # routing fault cascaded into DHCP
    assert classify_user_check(NO_LEASE)[0] == "no_address"          # no address beats every other label


class ScriptedLab(labmod.Lab):                                       # a real Lab whose docker calls are replaced by a script
    """Lab.user_check, Lab.probe and Lab.tx_bytes as written in lab.py, on top of a scripted exec."""

    def __init__(self, answer):                                      # answer(host, command) -> (output, exit code, timed out)
        self.answer, self.session_id, self.lab_name, self.containers = answer, "scripted", "", {}  # no NIKA call, no container table

    def exec(self, host, command, timeout=30):                       # same signature as Lab.exec
        output, code, timed_out = self.answer(host, command)         # the scripted result
        return labmod.ExecResult(host, command, output, 0.1, code, timed_out)  # the record Lab.exec returns

    def proxies(self):                                               # same signature as Lab.proxies
        return []                                                    # plain cables


def healthy_answer(host, command):                                   # what a healthy lab answers to the commands of Lab.probe
    if "curl" in command:                                            # the user check
        return HEALTHY, 0, False                                     # the real healthy capture
    if "grep -c Full" in command:                                    # the OSPF count of one router
        return f"{labmod.OSPF_FULL_NEIGHBOURS[host]}\n", 0, False     # as many as the design has
    return ("29 /usr/sbin/named -f -u bind\n" if host == "dns_server" else "41 nginx: master process /usr/sbin/nginx\n"), 0, False  # pgrep on the two service hosts


@pytest.mark.parametrize("answer", [                                 # (output, exit code, timed out) of the failed docker exec
    ("Error response from daemon: No such container: kathara_x_pc_1_1_1_1\n", 1, False),  # the container is gone
    ("sh: 1: dig: not found\n---\ncode=000 dns=0.000000 conn=0.000000 total=0.000100", 0, False),  # a program is missing in the PC
    ("", 127, False),                                                # docker could not find the shell
    ("", -1, True),                                                  # the exec was killed at its budget
    ("", 0, False),                                                  # nothing printed at all
])
def test_user_check_that_could_not_run_is_not_a_user_complaint(answer):  # the old code read all of these as no_address
    lab = ScriptedLab(lambda host, command: answer)                  # every command fails the same way
    with pytest.raises(labmod.ExecFailure) as err:                   # no UserCheck, so no ticket, no verification result
        lab.user_check("pc_1_1_1_1")                                 # the check
    assert err.value.host == "pc_1_1_1_1" and err.value.exit_code == answer[1] and err.value.timed_out is answer[2]  # the failed call is described


def test_user_check_still_reads_real_outputs():                      # the network results are untouched
    assert ScriptedLab(lambda h, c: (HEALTHY, 0, False)).user_check("pc_1_1_1_1").ok is True  # healthy
    assert ScriptedLab(lambda h, c: (DNS_DOWN, 0, False)).user_check("pc_1_1_1_1").label == "dns_fail"  # resolver dead
    assert ScriptedLab(lambda h, c: (NO_LEASE, 0, False)).user_check("pc_1_1_1_1").label == "no_address"  # a real lost lease keeps its label
    assert ScriptedLab(lambda h, c: (DNS_DOWN, 28, False)).user_check("pc_1_1_1_1").label == "dns_fail"  # curl's own exit status is not a failure of the check


def test_probe_is_all_true_on_a_healthy_lab():                       # the scripted healthy lab passes
    assert all(ScriptedLab(healthy_answer).probe().values())         # users, OSPF, named, nginx, cables


@pytest.mark.parametrize("broken", ["router_core_3", "dns_server", "load_balancer"])  # one host whose docker exec fails
def test_probe_does_not_turn_a_failed_command_into_a_broken_item(broken):  # "could not look" is not "looked and it is broken"
    def answer(host, command):                                       # healthy everywhere but on one host
        return ("Error response from daemon: container is not running\n", 1, False) if host == broken else healthy_answer(host, command)  # docker's error there
    with pytest.raises(labmod.ExecFailure) as err:                   # no health verdict
        ScriptedLab(answer).probe()                                  # the probe
    assert err.value.host == broken                                  # names the host that could not be asked


def test_probe_still_reports_a_dead_resolver_as_an_item():           # pgrep printing nothing is a real answer
    def answer(host, command):                                       # healthy, but named is not running
        return ("", 0, False) if host == "dns_server" else healthy_answer(host, command)  # `pgrep -a named || true` prints nothing and exits 0
    assert ScriptedLab(answer).probe()["named"] is False             # a broken item, not an exception
