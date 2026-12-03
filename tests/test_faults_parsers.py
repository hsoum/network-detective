"""The qdisc readers of faults/inject.py, on `tc qdisc show` lines captured live on 2026-10-14 (docs/RECON.md)."""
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
