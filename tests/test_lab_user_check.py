"""The user check's labels, on outputs captured live on 2026-10-14 (docs/RECON.md)."""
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
