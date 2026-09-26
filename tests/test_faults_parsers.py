"""The qdisc readers of faults/inject.py, on `tc qdisc show` lines captured live on 2026-10-14 (docs/RECON.md)."""
from types import SimpleNamespace                                    # a stand-in for a command result and for a spec

import lab as labmod                                                 # ExecResult and ExecFailure
from faults import inject as inj, reset as rst                       # the modules under test
from faults.inject import tc_delay_ms, tc_percent, tc_rate_kbit      # the functions under test

DEFAULT = "qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 "  # healthy eth0
DNS_DELAY = "qdisc netem 8001: root refcnt 2 limit 1000 delay 1s seed 14350721943812737366"  # dns_lookup_latency, delay_ms=1000, on dns_server
INCAST = ("qdisc netem 1: root refcnt 2 limit 1000 delay 300ms seed 2843775029282543658\n"  # incast: netem root ...
          "qdisc tbf 10: parent 1:1 rate 256Kbit burst 128Kb lat 0us ")  # ... with a token bucket below it, on load_balancer
PROXY_LOSS = "qdisc netem 800d: root refcnt 2 limit 1000 loss 20% seed 6150546770638538912"  # our loss fault, read from the proxy container


def test_default_qdisc_has_nothing_to_read():                        # a healthy host must read as "no fault"
    assert tc_delay_ms(DEFAULT) is None                              # "interval 100ms" and "target 5ms" are not delays
    assert tc_percent(DEFAULT, "loss") is None                       # no loss
    assert tc_percent(DEFAULT, "corrupt") is None                    # no corruption
    assert tc_rate_kbit(DEFAULT) is None                             # no token bucket


def test_delay_is_converted_to_milliseconds():                       # tc prints 1000 ms as "1s" and 300 ms as "300ms"
    assert tc_delay_ms(DNS_DELAY) == 1000.0                          # seconds
    assert tc_delay_ms(INCAST) == 300.0                              # milliseconds


def test_rate_is_converted_to_kbit():                                # tc prints 256 kbit as "256Kbit"
    assert tc_rate_kbit(INCAST) == 256.0                             # the incast token bucket


def test_loss_percentage():                                          # the proxy's netem line
    assert tc_percent(PROXY_LOSS, "loss") == 20.0                    # the loss we asked for
    assert tc_percent(PROXY_LOSS, "corrupt") is None                 # and no corruption


class OneAnswerLab:                                                  # a lab that answers every command with the same text
    def __init__(self, output):                                      # the text
        self.output = output                                         # kept for exec

    def exec(self, host, command, timeout=30):                       # same call shape as Lab.exec
        return SimpleNamespace(output=self.output)                   # the only attribute the checks read


def test_named_is_dead_only_when_pgrep_said_so():                    # dns_service_down's artifact check
    spec = SimpleNamespace(fault_id="dns_service_down")              # the check ignores the rest of the spec
    assert inj._check_named_dead(OneAnswerLab("NONE\n"), spec) is True  # pgrep found nothing, the fallback echo printed NONE
    assert inj._check_named_dead(OneAnswerLab("29 /usr/sbin/named -f -u bind\n"), spec) is False  # named is running
    assert inj._check_named_dead(OneAnswerLab("Error response from daemon: container is not running\n"), spec) is False  # docker failed: no proof that the fault is in place
    assert inj._check_named_dead(OneAnswerLab(""), spec) is False    # nothing printed: no proof either


class FlakyProbeLab:                                                 # a lab whose first health looks cannot run
    def __init__(self, failures):                                    # how many looks fail before the lab answers
        self.failures, self.looks = failures, 0                      # scripted failures, and a counter of full probes

    def exec(self, host, command, timeout=30):                       # the cheap items of _quick_ok
        full = labmod.OSPF_FULL_NEIGHBOURS.get(host, 0)              # the design's adjacency count for a router
        return SimpleNamespace(output=f"{full}\n" if "grep -c Full" in command else "1 named nginx\n")  # everything looks healthy

    def proxies(self):                                               # same call shape as Lab.proxies
        return []                                                    # plain cables

    def probe(self):                                                 # same call shape as Lab.probe
        self.looks += 1                                              # count the look
        if self.looks <= self.failures:                              # still failing
            raise labmod.ExecFailure(labmod.ExecResult("pc_1_1_1_1", "user check", "", 25.0, -1, True), "docker exec timed out")  # the look could not run
        return {"user:pc_1_1_1_1": True, "named": True}              # healthy


def test_wait_healthy_looks_again_after_a_look_that_could_not_run(monkeypatch):  # one stuck docker exec must not end a reset
    monkeypatch.setattr(rst.time, "sleep", lambda s: None)           # never wait in a unit test
    lab = FlakyProbeLab(failures=2)                                  # two looks fail, the third answers
    assert rst._wait_healthy(lab, 60) == (True, {"user:pc_1_1_1_1": True, "named": True})  # healthy on the third look
    assert lab.looks == 3                                            # it did look three times


def test_wait_healthy_reports_not_healthy_when_no_look_ever_runs(monkeypatch):  # the lab cannot be asked at all
    monkeypatch.setattr(rst.time, "sleep", lambda s: None)           # never wait in a unit test
    healthy, probe = rst._wait_healthy(FlakyProbeLab(failures=10 ** 6), 0)  # no time left after the first look
    assert healthy is False and probe == {"lab_exec": False}         # not healthy, and the reason is not a network item
