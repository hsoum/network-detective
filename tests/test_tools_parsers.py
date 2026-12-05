"""Parsers against REAL outputs: every constant below was captured on a live campus_lan session (NIKA 6b4f58a) on 2026-10-14.

Each output is exactly what tools.run.run_tool hands to the parser: the "== host" header(s) plus the raw text of the command.
The comment after each constant names the state of the lab it was captured in. Faults were injected with NIKA (or the cable-proxy
helper for random loss) and removed with the repair commands of docs/RECON.md; the lab was healthy again after each capture.
"""
import pytest                                                        # parametrised cases

from tools import catalog, parsers                                   # modules under test

# ---- dig_name --------------------------------------------------------------------------------------------
DIG_OK = """\
== pc_1_1_1_1

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 web99.local
;; global options: +cmd
;; Got answer:
;; WARNING: .local is reserved for Multicast DNS
;; You are currently testing what happens when an mDNS query is leaked to DNS
;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 57982
;; flags: qr aa rd; QUERY: 1, ANSWER: 1, AUTHORITY: 0, ADDITIONAL: 1
;; WARNING: recursion requested but not available

;; OPT PSEUDOSECTION:
; EDNS: version: 0, flags:; udp: 1232
; COOKIE: ce6d9d70d06e0e52010000006acf8dd7d81fc182cf6ee504 (good)
;; QUESTION SECTION:
;web99.local.			IN	A

;; ANSWER SECTION:
web99.local.		3600	IN	A	10.200.0.7

;; Query time: 3 msec
;; SERVER: 10.200.0.2#53(10.200.0.2) (UDP)
;; WHEN: Wed Oct 14 14:12:39 UTC 2026
;; MSG SIZE  rcvd: 84

"""  # healthy network
DIG_SLOW_500 = """\
== pc_1_1_1_1

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 web99.local
;; global options: +cmd
;; Got answer:
;; WARNING: .local is reserved for Multicast DNS
;; You are currently testing what happens when an mDNS query is leaked to DNS
;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 24089
;; flags: qr aa rd; QUERY: 1, ANSWER: 1, AUTHORITY: 0, ADDITIONAL: 1
;; WARNING: recursion requested but not available

;; OPT PSEUDOSECTION:
; EDNS: version: 0, flags:; udp: 1232
; COOKIE: 395e4a971c377e90010000006acf8e63e01b9577043aa039 (good)
;; QUESTION SECTION:
;web99.local.			IN	A

;; ANSWER SECTION:
web99.local.		3600	IN	A	10.200.0.7

;; Query time: 511 msec
;; SERVER: 10.200.0.2#53(10.200.0.2) (UDP)
;; WHEN: Wed Oct 14 14:14:59 UTC 2026
;; MSG SIZE  rcvd: 84

"""  # dns_lookup_latency 500 ms: Query time 511 msec
DIG_SLOW_2000 = """\
== pc_1_1_1_1

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 web99.local
;; global options: +cmd
;; Got answer:
;; WARNING: .local is reserved for Multicast DNS
;; You are currently testing what happens when an mDNS query is leaked to DNS
;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 38590
;; flags: qr aa rd; QUERY: 1, ANSWER: 1, AUTHORITY: 0, ADDITIONAL: 1
;; WARNING: recursion requested but not available

;; OPT PSEUDOSECTION:
; EDNS: version: 0, flags:; udp: 1232
; COOKIE: d8ca3cf2a75cf5cf010000006acf8eab2cc8b97a4efcf94f (good)
;; QUESTION SECTION:
;web99.local.			IN	A

;; ANSWER SECTION:
web99.local.		3600	IN	A	10.200.0.7

;; Query time: 2004 msec
;; SERVER: 10.200.0.2#53(10.200.0.2) (UDP)
;; WHEN: Wed Oct 14 14:16:13 UTC 2026
;; MSG SIZE  rcvd: 84

"""  # dns_lookup_latency 2000 ms: Query time 2004 msec
DIG_TIMEOUT = """\
== pc_1_1_1_1
;; communications error to 192.0.2.1#53: timed out

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 web99.local
;; global options: +cmd
;; no servers could be reached
"""  # host_incorrect_dns: resolver 192.0.2.1 never answers
DIG_TIMEOUT_GATEWAY = """\
== pc_1_1_1_1
;; communications error to 10.200.0.2#53: timed out

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 web99.local
;; global options: +cmd
;; no servers could be reached
"""  # host_incorrect_gateway: the query leaves through a gateway that does not exist
DIG_REFUSED = """\
== pc_1_1_1_1
;; communications error to 10.200.0.2#53: connection refused

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 web99.local
;; global options: +cmd
;; no servers could be reached
"""  # dns_service_down: nobody listens on port 53
DIG_UNREACHABLE = """\
== pc_1_1_1_1
;; UDP setup with 10.200.0.2#53(10.200.0.2) for web99.local failed: network unreachable.
;; no servers could be reached
"""  # ospf_neighbor_missing on the distribution router, 70 s later: the PC lost its lease
DIG_NXDOMAIN = """\
== pc_1_1_1_1

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 nosuchhost.local
;; global options: +cmd
;; Got answer:
;; WARNING: .local is reserved for Multicast DNS
;; You are currently testing what happens when an mDNS query is leaked to DNS
;; ->>HEADER<<- opcode: QUERY, status: NXDOMAIN, id: 46311
;; flags: qr aa rd; QUERY: 1, ANSWER: 0, AUTHORITY: 1, ADDITIONAL: 1
;; WARNING: recursion requested but not available

;; OPT PSEUDOSECTION:
; EDNS: version: 0, flags:; udp: 1232
; COOKIE: a1ad6096aa167fde010000006acf9489dd60f4d328d7787f (good)
;; QUESTION SECTION:
;nosuchhost.local.		IN	A

;; AUTHORITY SECTION:
local.			3600	IN	SOA	ns1.local. admin.local. 2025111101 3600 900 604800 86400

;; Query time: 4 msec
;; SERVER: 10.200.0.2#53(10.200.0.2) (UDP)
;; WHEN: Wed Oct 14 14:41:13 UTC 2026
;; MSG SIZE  rcvd: 119

"""  # healthy network, another name asked (nosuchhost.local): status NXDOMAIN, no answer

# ---- dig_server ------------------------------------------------------------------------------------------
DIGS_OK = """\
== pc_1_1_1_1

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 @10.200.0.2 web99.local
; (1 server found)
;; global options: +cmd
;; Got answer:
;; WARNING: .local is reserved for Multicast DNS
;; You are currently testing what happens when an mDNS query is leaked to DNS
;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 34148
;; flags: qr aa rd; QUERY: 1, ANSWER: 1, AUTHORITY: 0, ADDITIONAL: 1
;; WARNING: recursion requested but not available

;; OPT PSEUDOSECTION:
; EDNS: version: 0, flags:; udp: 1232
; COOKIE: 44589a86c61b7823010000006acf8dd717bc169ee5bfc20e (good)
;; QUESTION SECTION:
;web99.local.			IN	A

;; ANSWER SECTION:
web99.local.		3600	IN	A	10.200.0.7

;; Query time: 7 msec
;; SERVER: 10.200.0.2#53(10.200.0.2) (UDP)
;; WHEN: Wed Oct 14 14:12:39 UTC 2026
;; MSG SIZE  rcvd: 84

"""  # healthy network
DIGS_OK_WRONG_RESOLV = """\
== pc_1_1_1_1

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 @10.200.0.2 web99.local
; (1 server found)
;; global options: +cmd
;; Got answer:
;; WARNING: .local is reserved for Multicast DNS
;; You are currently testing what happens when an mDNS query is leaked to DNS
;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 34315
;; flags: qr aa rd; QUERY: 1, ANSWER: 1, AUTHORITY: 0, ADDITIONAL: 1
;; WARNING: recursion requested but not available

;; OPT PSEUDOSECTION:
; EDNS: version: 0, flags:; udp: 1232
; COOKIE: d33a221ec68e44fd010000006acf8e3f905f820b4487d52f (good)
;; QUESTION SECTION:
;web99.local.			IN	A

;; ANSWER SECTION:
web99.local.		3600	IN	A	10.200.0.7

;; Query time: 0 msec
;; SERVER: 10.200.0.2#53(10.200.0.2) (UDP)
;; WHEN: Wed Oct 14 14:14:23 UTC 2026
;; MSG SIZE  rcvd: 84

"""  # host_incorrect_dns: the real server still answers a direct query
DIGS_SLOW = """\
== pc_1_1_1_1

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 @10.200.0.2 web99.local
; (1 server found)
;; global options: +cmd
;; Got answer:
;; WARNING: .local is reserved for Multicast DNS
;; You are currently testing what happens when an mDNS query is leaked to DNS
;; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 13869
;; flags: qr aa rd; QUERY: 1, ANSWER: 1, AUTHORITY: 0, ADDITIONAL: 1
;; WARNING: recursion requested but not available

;; OPT PSEUDOSECTION:
; EDNS: version: 0, flags:; udp: 1232
; COOKIE: db5f1e3697866b1c010000006acf8e875abb68fe8f9189f8 (good)
;; QUESTION SECTION:
;web99.local.			IN	A

;; ANSWER SECTION:
web99.local.		3600	IN	A	10.200.0.7

;; Query time: 1004 msec
;; SERVER: 10.200.0.2#53(10.200.0.2) (UDP)
;; WHEN: Wed Oct 14 14:15:36 UTC 2026
;; MSG SIZE  rcvd: 84

"""  # dns_lookup_latency 1000 ms
DIGS_REFUSED = """\
== pc_1_1_1_1
;; communications error to 10.200.0.2#53: connection refused

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 @10.200.0.2 web99.local
; (1 server found)
;; global options: +cmd
;; no servers could be reached
"""  # dns_service_down
DIGS_TIMEOUT = """\
== pc_1_1_1_1
;; communications error to 10.200.0.2#53: timed out

; <<>> DiG 9.18.44-1~deb12u1-Debian <<>> +tries=1 +time=3 @10.200.0.2 web99.local
; (1 server found)
;; global options: +cmd
;; no servers could be reached
"""  # host_incorrect_gateway

# ---- resolv_conf -----------------------------------------------------------------------------------------
RESOLV_OK = """\
== pc_1_1_1_1
nameserver 10.200.0.2
"""  # healthy network
RESOLV_WRONG = """\
== pc_1_1_1_1
nameserver 192.0.2.1
"""  # host_incorrect_dns: 192.0.2.1
RESOLV_EMPTY = """\
== pc_1_1_1_1
"""  # resolv.conf emptied by hand (not one of the 9 faults)

# ---- curl_web --------------------------------------------------------------------------------------------
CURL_OK = """\
== pc_1_1_1_1
inet_ok
code=200 dns=0.005928 conn=0.008697 total=0.879588
"""  # healthy network
CURL_DNS_FAIL_DOWN = """\
== pc_1_1_1_1
inet_ok
code=000 dns=0.000000 conn=0.000000 total=0.005568
"""  # dns_service_down: lookup refused at once
CURL_DNS_FAIL_RESOLV = """\
== pc_1_1_1_1
inet_ok
code=000 dns=0.000000 conn=0.000000 total=4.975101
"""  # host_incorrect_dns: lookup times out after about 5 s
CURL_DNS_SLOW = """\
== pc_1_1_1_1
inet_ok
code=200 dns=1.006641 conn=1.010564 total=1.882821
"""  # dns_lookup_latency 1000 ms
CURL_SLOW_BOTTLENECK = """\
== pc_1_1_1_1
inet_ok
code=200 dns=0.006806 conn=0.009584 total=10.368216
"""  # link_capacity_bottleneck 200 kbit
CURL_SLOW_LOSS = """\
== pc_1_1_1_1
inet_ok
code=200 dns=0.003835 conn=1.032800 total=8.994063
"""  # netem_random_loss 30%
CURL_SLOW_INCAST = """\
== pc_1_1_1_1
inet_ok
code=200 dns=0.005340 conn=0.310019 total=7.903019
"""  # incast: 300 ms delay and 256 kbit on the load balancer
CURL_NO_ADDRESS = """\
== pc_1_1_1_1
code=000 dns=0.000000 conn=0.000000 total=0.000135
"""  # ospf_neighbor_missing on the distribution router, 70 s later: no DHCP lease
CURL_CONNECT_FAIL = """\
== pc_1_1_1_1
inet_ok
code=000 dns=0.005250 conn=0.000000 total=0.008689
"""  # nginx stopped on the load balancer by hand (not one of the 9 faults)

# ---- ping_web --------------------------------------------------------------------------------------------
PING_OK = """\
== pc_1_1_1_1
PING 10.200.0.7 (10.200.0.7) 56(84) bytes of data.
64 bytes from 10.200.0.7: icmp_seq=1 ttl=60 time=3.87 ms
64 bytes from 10.200.0.7: icmp_seq=2 ttl=60 time=4.38 ms
64 bytes from 10.200.0.7: icmp_seq=3 ttl=60 time=4.95 ms
64 bytes from 10.200.0.7: icmp_seq=4 ttl=60 time=4.13 ms
64 bytes from 10.200.0.7: icmp_seq=5 ttl=60 time=4.92 ms
64 bytes from 10.200.0.7: icmp_seq=6 ttl=60 time=3.95 ms
64 bytes from 10.200.0.7: icmp_seq=7 ttl=60 time=6.18 ms
64 bytes from 10.200.0.7: icmp_seq=8 ttl=60 time=6.32 ms
64 bytes from 10.200.0.7: icmp_seq=9 ttl=60 time=4.19 ms
64 bytes from 10.200.0.7: icmp_seq=10 ttl=60 time=3.69 ms
64 bytes from 10.200.0.7: icmp_seq=11 ttl=60 time=4.25 ms
64 bytes from 10.200.0.7: icmp_seq=12 ttl=60 time=5.13 ms
64 bytes from 10.200.0.7: icmp_seq=13 ttl=60 time=4.36 ms
64 bytes from 10.200.0.7: icmp_seq=14 ttl=60 time=4.94 ms
64 bytes from 10.200.0.7: icmp_seq=15 ttl=60 time=4.32 ms
64 bytes from 10.200.0.7: icmp_seq=16 ttl=60 time=5.94 ms
64 bytes from 10.200.0.7: icmp_seq=17 ttl=60 time=5.33 ms
64 bytes from 10.200.0.7: icmp_seq=18 ttl=60 time=4.27 ms
64 bytes from 10.200.0.7: icmp_seq=19 ttl=60 time=5.01 ms
64 bytes from 10.200.0.7: icmp_seq=20 ttl=60 time=6.54 ms

--- 10.200.0.7 ping statistics ---
20 packets transmitted, 20 received, 0% packet loss, time 1916ms
rtt min/avg/max/mdev = 3.687/4.832/6.543/0.832 ms
"""  # healthy network
PING_LOSS = """\
== pc_1_1_1_1
PING 10.200.0.7 (10.200.0.7) 56(84) bytes of data.
64 bytes from 10.200.0.7: icmp_seq=1 ttl=60 time=4.23 ms
64 bytes from 10.200.0.7: icmp_seq=2 ttl=60 time=5.24 ms
64 bytes from 10.200.0.7: icmp_seq=3 ttl=60 time=5.07 ms
64 bytes from 10.200.0.7: icmp_seq=4 ttl=60 time=5.94 ms
64 bytes from 10.200.0.7: icmp_seq=8 ttl=60 time=5.93 ms
64 bytes from 10.200.0.7: icmp_seq=9 ttl=60 time=6.20 ms
64 bytes from 10.200.0.7: icmp_seq=10 ttl=60 time=5.94 ms
64 bytes from 10.200.0.7: icmp_seq=11 ttl=60 time=5.76 ms
64 bytes from 10.200.0.7: icmp_seq=12 ttl=60 time=5.13 ms
64 bytes from 10.200.0.7: icmp_seq=14 ttl=60 time=6.15 ms
64 bytes from 10.200.0.7: icmp_seq=15 ttl=60 time=7.07 ms
64 bytes from 10.200.0.7: icmp_seq=16 ttl=60 time=4.55 ms
64 bytes from 10.200.0.7: icmp_seq=17 ttl=60 time=4.59 ms
64 bytes from 10.200.0.7: icmp_seq=18 ttl=60 time=5.50 ms
64 bytes from 10.200.0.7: icmp_seq=19 ttl=60 time=5.70 ms
64 bytes from 10.200.0.7: icmp_seq=20 ttl=60 time=5.51 ms

--- 10.200.0.7 ping statistics ---
20 packets transmitted, 16 received, 20% packet loss, time 1934ms
rtt min/avg/max/mdev = 4.226/5.531/7.069/0.697 ms
"""  # netem_random_loss 30%: 16 of 20 replies
PING_HIGH_RTT = """\
== pc_1_1_1_1
PING 10.200.0.7 (10.200.0.7) 56(84) bytes of data.
64 bytes from 10.200.0.7: icmp_seq=1 ttl=60 time=304 ms
64 bytes from 10.200.0.7: icmp_seq=2 ttl=60 time=303 ms
64 bytes from 10.200.0.7: icmp_seq=3 ttl=60 time=304 ms
64 bytes from 10.200.0.7: icmp_seq=4 ttl=60 time=304 ms
64 bytes from 10.200.0.7: icmp_seq=5 ttl=60 time=304 ms
64 bytes from 10.200.0.7: icmp_seq=6 ttl=60 time=305 ms
64 bytes from 10.200.0.7: icmp_seq=7 ttl=60 time=305 ms
64 bytes from 10.200.0.7: icmp_seq=8 ttl=60 time=303 ms
64 bytes from 10.200.0.7: icmp_seq=9 ttl=60 time=304 ms
64 bytes from 10.200.0.7: icmp_seq=10 ttl=60 time=304 ms
64 bytes from 10.200.0.7: icmp_seq=11 ttl=60 time=303 ms
64 bytes from 10.200.0.7: icmp_seq=12 ttl=60 time=304 ms
64 bytes from 10.200.0.7: icmp_seq=13 ttl=60 time=304 ms
64 bytes from 10.200.0.7: icmp_seq=14 ttl=60 time=304 ms
64 bytes from 10.200.0.7: icmp_seq=15 ttl=60 time=304 ms
64 bytes from 10.200.0.7: icmp_seq=16 ttl=60 time=305 ms
64 bytes from 10.200.0.7: icmp_seq=17 ttl=60 time=305 ms
64 bytes from 10.200.0.7: icmp_seq=18 ttl=60 time=304 ms
64 bytes from 10.200.0.7: icmp_seq=19 ttl=60 time=305 ms
64 bytes from 10.200.0.7: icmp_seq=20 ttl=60 time=304 ms

--- 10.200.0.7 ping statistics ---
20 packets transmitted, 20 received, 0% packet loss, time 1945ms
rtt min/avg/max/mdev = 303.218/304.111/305.060/0.528 ms, pipe 4
"""  # incast: 304 ms round trips
PING_UNREACHABLE = """\
== pc_1_1_1_1
PING 10.200.0.7 (10.200.0.7) 56(84) bytes of data.
From 10.1.1.10 icmp_seq=1 Destination Host Unreachable
From 10.1.1.10 icmp_seq=2 Destination Host Unreachable
From 10.1.1.10 icmp_seq=3 Destination Host Unreachable
From 10.1.1.10 icmp_seq=4 Destination Host Unreachable
From 10.1.1.10 icmp_seq=5 Destination Host Unreachable
From 10.1.1.10 icmp_seq=6 Destination Host Unreachable
From 10.1.1.10 icmp_seq=8 Destination Host Unreachable
From 10.1.1.10 icmp_seq=9 Destination Host Unreachable
From 10.1.1.10 icmp_seq=10 Destination Host Unreachable
From 10.1.1.10 icmp_seq=11 Destination Host Unreachable
From 10.1.1.10 icmp_seq=12 Destination Host Unreachable
From 10.1.1.10 icmp_seq=13 Destination Host Unreachable
From 10.1.1.10 icmp_seq=14 Destination Host Unreachable
From 10.1.1.10 icmp_seq=15 Destination Host Unreachable
From 10.1.1.10 icmp_seq=16 Destination Host Unreachable
From 10.1.1.10 icmp_seq=17 Destination Host Unreachable
From 10.1.1.10 icmp_seq=18 Destination Host Unreachable
From 10.1.1.10 icmp_seq=19 Destination Host Unreachable

--- 10.200.0.7 ping statistics ---
20 packets transmitted, 0 received, +18 errors, 100% packet loss, time 9155ms
pipe 7
ping: sendmsg: No route to host
ping: sendmsg: No route to host
"""  # host_incorrect_gateway: no route to host
PING_UNREACHABLE_ICMP_ERRORS = """\
== pc_1_1_1_1
PING 10.200.0.7 (10.200.0.7) 56(84) bytes of data.
From 10.1.1.1 icmp_seq=1 Destination Net Unreachable
From 10.1.1.1 icmp_seq=11 Destination Net Unreachable

--- 10.200.0.7 ping statistics ---
20 packets transmitted, 0 received, +2 errors, 100% packet loss, time 2021ms

"""  # ospf_neighbor_missing 12 s after injection: 100% loss with '+2 errors' (the router answers net unreachable)
PING_UNREACHABLE_NO_ADDRESS = """\
== pc_1_1_1_1
ping: connect: Network is unreachable
"""  # no address: ping cannot even connect

# ---- ping_gateway ----------------------------------------------------------------------------------------
PINGGW_OK = """\
== pc_1_1_1_1
PING 10.1.1.1 (10.1.1.1) 56(84) bytes of data.
64 bytes from 10.1.1.1: icmp_seq=1 ttl=64 time=1.09 ms
64 bytes from 10.1.1.1: icmp_seq=2 ttl=64 time=2.15 ms
64 bytes from 10.1.1.1: icmp_seq=3 ttl=64 time=0.758 ms

--- 10.1.1.1 ping statistics ---
3 packets transmitted, 3 received, 0% packet loss, time 2011ms
rtt min/avg/max/mdev = 0.758/1.332/2.145/0.590 ms
"""  # healthy network
PINGGW_OK_WRONG_GW = """\
== pc_1_1_1_1
PING 10.1.1.1 (10.1.1.1) 56(84) bytes of data.
64 bytes from 10.1.1.1: icmp_seq=1 ttl=64 time=3.93 ms
64 bytes from 10.1.1.1: icmp_seq=2 ttl=64 time=2.52 ms
64 bytes from 10.1.1.1: icmp_seq=3 ttl=64 time=1.91 ms

--- 10.1.1.1 ping statistics ---
3 packets transmitted, 3 received, 0% packet loss, time 2014ms
rtt min/avg/max/mdev = 1.911/2.788/3.929/0.844 ms
"""  # host_incorrect_gateway: the real gateway still answers on the PC's own subnet
PINGGW_FAIL = """\
== pc_1_1_1_1
ping: connect: Network is unreachable
"""  # no address any more: nothing can be sent

# ---- route_default ---------------------------------------------------------------------------------------
ROUTE_OK = """\
== pc_1_1_1_1
default via 10.1.1.1 dev eth0 
eth0             UP             10.1.1.10/24 
"""  # healthy network, pc_1
ROUTE_OK_PC2 = """\
== pc_2_1_1_1
default via 10.2.1.1 dev eth0 
eth0             UP             10.2.1.10/24 
"""  # healthy network, pc_2 (gateway 10.2.1.1)
ROUTE_WRONG_GW = """\
== pc_1_1_1_1
default via 10.1.1.254 dev eth0 
eth0             UP             10.1.1.10/24 
"""  # host_incorrect_gateway: default via 10.1.1.254
ROUTE_NO_ADDRESS = """\
== pc_1_1_1_1
"""  # no DHCP lease: eth0 has no address
ROUTE_NO_DEFAULT = """\
== pc_1_1_1_1
eth0             UP             10.1.1.10/24 
"""  # default route deleted by hand (not one of the 9 faults)

# ---- traceroute_web --------------------------------------------------------------------------------------
TRACE_OK = """\
== pc_1_1_1_1
traceroute to 10.200.0.7 (10.200.0.7), 8 hops max, 60 byte packets
 1  10.1.1.1  1.231 ms
 2  172.16.0.6  1.815 ms
 3  172.16.0.3  3.373 ms
 4  172.16.0.11  3.561 ms
 5  10.200.0.7  4.765 ms
"""  # healthy network
TRACE_OK_WITH_STAR = """\
== pc_1_1_1_1
traceroute to 10.200.0.7 (10.200.0.7), 8 hops max, 60 byte packets
 1  10.1.1.1  1.301 ms
 2  172.16.0.6  6.290 ms
 3  172.16.0.3  8.662 ms
 4  172.16.0.11  9.447 ms
 5  *
 6  10.200.0.7  12.414 ms
"""  # netem_random_loss 30%: one reply lost, the target still answers at hop 6
TRACE_STOPS_EARLY = """\
== pc_1_1_1_1
traceroute to 10.200.0.7 (10.200.0.7), 8 hops max, 60 byte packets
 1  10.1.1.1  1.233 ms !N
"""  # ospf_neighbor_missing on the distribution router, 12 s after injection
TRACE_UNREACHABLE = """\
== pc_1_1_1_1
traceroute to 10.200.0.7 (10.200.0.7), 8 hops max, 60 byte packets
 1  *
 2  *
 3  *
 4  *
 5  *
 6  *
 7  *
 8  *
"""  # host_incorrect_gateway: not even the first hop answers
TRACE_UNREACHABLE_NO_ADDRESS = """\
== pc_1_1_1_1
traceroute to 10.200.0.7 (10.200.0.7), 8 hops max, 60 byte packets
connect: Network is unreachable
"""  # no address: traceroute cannot connect
TRACE_STOPS_EARLY_CORE = """\
== pc_1_1_1_1
traceroute to 10.200.0.7 (10.200.0.7), 8 hops max, 60 byte packets
 1  10.1.1.1  3.127 ms !N
"""  # ospf_neighbor_missing on router_core_1: the distribution router answers !N

# ---- mtr_web ---------------------------------------------------------------------------------------------
MTR_OK = """\
== pc_1_1_1_1
Start: 2026-10-14T14:12:45+0000
HOST: pc_1_1_1_1                  Loss%   Snt   Last   Avg  Best  Wrst StDev
  1.|-- 10.1.1.1                   0.0%    20    2.0   1.7   0.8   2.5   0.6
  2.|-- 172.16.0.6                 0.0%    20    3.4   2.2   0.9   3.7   0.8
  3.|-- 172.16.0.3                 0.0%    20    3.3   3.1   1.4   5.6   1.1
  4.|-- 172.16.0.11                0.0%    20    4.3   3.4   1.7   5.4   1.1
  5.|-- 10.200.0.7                 0.0%    20    4.6   4.3   1.9   6.3   1.4
"""  # healthy network
MTR_LOSS = """\
== pc_1_1_1_1
Start: 2026-10-14T14:24:07+0000
HOST: pc_1_1_1_1                  Loss%   Snt   Last   Avg  Best  Wrst StDev
  1.|-- 10.1.1.1                   0.0%    20    1.0   1.7   0.8   2.9   0.6
  2.|-- 172.16.0.6                 0.0%    20    1.3   2.1   1.1   3.6   0.7
  3.|-- 172.16.0.3                10.0%    20    2.0   3.3   2.0   6.3   1.0
  4.|-- 172.16.0.11               20.0%    20    4.0   3.3   2.4   5.0   0.8
  5.|-- 10.200.0.7                30.0%    20    2.8   3.3   2.2   4.8   0.8
"""  # netem_random_loss 30%: loss from hop 3 on
MTR_UNREACHABLE = """\
== pc_1_1_1_1
mtr: udp socket connect failed: Network is unreachable
"""  # no DHCP lease: mtr cannot send
MTR_UNREACHABLE_ROUTER_REPLIES = """\
== pc_1_1_1_1
Start: 2026-10-14T14:43:29+0000
HOST: pc_1_1_1_1                  Loss%   Snt   Last   Avg  Best  Wrst StDev
  1.|-- ???                       100.0    20    0.0   0.0   0.0   0.0   0.0
  2.|-- ???                       100.0    20    0.0   0.0   0.0   0.0   0.0
  3.|-- ???                       100.0    20    0.0   0.0   0.0   0.0   0.0
  4.|-- ???                       100.0    20    0.0   0.0   0.0   0.0   0.0
  5.|-- ???                       100.0    20    0.0   0.0   0.0   0.0   0.0
  6.|-- ???                       100.0    20    0.0   0.0   0.0   0.0   0.0
  7.|-- ???                       100.0    20    0.0   0.0   0.0   0.0   0.0
  8.|-- 10.1.1.1                  95.0%    20    1.6   1.6   1.6   1.6   0.0
"""  # ospf_neighbor_missing 12 s after injection: rows of ???, then 10.1.1.1 answering 'unreachable' (95% loss)
MTR_LOSS_SERVER_LINK = """\
== pc_1_1_1_1
Start: 2026-10-14T14:52:15+0000
HOST: pc_1_1_1_1                  Loss%   Snt   Last   Avg  Best  Wrst StDev
  1.|-- 10.1.1.1                   0.0%    20    2.3   1.4   0.7   2.4   0.5
  2.|-- 172.16.0.6                 0.0%    20    2.1   1.7   0.9   3.0   0.6
  3.|-- 172.16.0.3                 0.0%    20    3.1   2.7   1.6   5.2   1.0
  4.|-- 172.16.0.11                5.0%    20    3.6   3.3   1.8   4.3   0.7
  5.|-- 10.200.0.7                 5.0%    20    4.3   3.6   2.3   5.6   1.1
"""  # link_packet_corruption 20% on the server router's uplink: loss from hop 4 on
MTR_LOSS_GATEWAY_HEALING = """\
== pc_1_1_1_1
Start: 2026-10-14T14:17:17+0000
HOST: pc_1_1_1_1                  Loss%   Snt   Last   Avg  Best  Wrst StDev
  1.|-- 10.1.1.1                  55.0%    20    2.0   2.0   1.6   2.8   0.4
  2.|-- 172.16.0.6                55.0%    20    2.5   2.6   2.1   3.2   0.3
  3.|-- 172.16.0.3                55.0%    20    3.7   3.6   2.9   4.5   0.6
  4.|-- 172.16.0.11               55.0%    20    4.5   3.8   3.3   4.5   0.4
  5.|-- 10.200.0.7                55.0%    20    4.8   4.5   3.6   4.9   0.4
"""  # host_incorrect_gateway: 55% loss on every hop while the PC regains its route

# ---- nstat_pc --------------------------------------------------------------------------------------------
NSTAT_OK = """\
== pc_1_1_1_1
20 packets transmitted, 20 received, 0% packet loss, time 1930ms
rtt min/avg/max/mdev = 1.622/3.930/5.606/1.133 ms
#kernel
IpInHdrErrors                   0                  0.0
IcmpInErrors                    0                  0.0
IcmpInCsumErrors                0                  0.0
TcpRetransSegs                  0                  0.0
TcpInCsumErrors                 0                  0.0
UdpInCsumErrors                 0                  0.0
"""  # healthy network
NSTAT_LOSS_CLEAN = """\
== pc_1_1_1_1
20 packets transmitted, 15 received, 25% packet loss, time 1933ms
rtt min/avg/max/mdev = 2.191/4.973/6.045/0.970 ms
#kernel
IpInHdrErrors                   0                  0.0
IcmpInErrors                    0                  0.0
IcmpInCsumErrors                0                  0.0
TcpRetransSegs                  0                  0.0
TcpInCsumErrors                 0                  0.0
UdpInCsumErrors                 0                  0.0
"""  # netem_random_loss 30%: replies missing, all checksum counters zero
NSTAT_CSUM = """\
== pc_1_1_1_1
20 packets transmitted, 18 received, 10% packet loss, time 1926ms
rtt min/avg/max/mdev = 1.962/3.893/15.179/2.991 ms
#kernel
IpInHdrErrors                   0                  0.0
IcmpInErrors                    2                  0.0
IcmpInCsumErrors                2                  0.0
TcpRetransSegs                  0                  0.0
TcpInCsumErrors                 0                  0.0
UdpInCsumErrors                 0                  0.0
"""  # link_packet_corruption 30%: IcmpInCsumErrors 2
NSTAT_UNREACHABLE = """\
== pc_1_1_1_1
ping: connect: Network is unreachable
#kernel
IpInHdrErrors                   0                  0.0
IcmpInErrors                    0                  0.0
IcmpInCsumErrors                0                  0.0
TcpRetransSegs                  0                  0.0
TcpInCsumErrors                 0                  0.0
UdpInCsumErrors                 0                  0.0
"""  # no DHCP lease: the ping cannot start
NSTAT_UNREACHABLE_ICMP_ERRORS = """\
== pc_1_1_1_1
20 packets transmitted, 0 received, +2 errors, 100% packet loss, time 1979ms

#kernel
IpInHdrErrors                   0                  0.0
IcmpInErrors                    0                  0.0
IcmpInCsumErrors                0                  0.0
TcpRetransSegs                  0                  0.0
TcpInCsumErrors                 0                  0.0
UdpInCsumErrors                 0                  0.0
"""  # ospf_neighbor_missing 12 s after injection: 0 of 20 replies, '+2 errors'
NSTAT_CSUM_10 = """\
== pc_1_1_1_1
20 packets transmitted, 18 received, 10% packet loss, time 1923ms
rtt min/avg/max/mdev = 1.930/3.200/6.741/1.236 ms
#kernel
IpInHdrErrors                   0                  0.0
IcmpInErrors                    1                  0.0
IcmpInCsumErrors                1                  0.0
TcpRetransSegs                  0                  0.0
TcpInCsumErrors                 0                  0.0
UdpInCsumErrors                 0                  0.0
"""  # link_packet_corruption 10%: a burst that saw checksum errors
NSTAT_LOSS_CLEAN_UNDER_CORRUPTION = """\
== pc_1_1_1_1
20 packets transmitted, 19 received, 5% packet loss, time 1928ms
rtt min/avg/max/mdev = 2.328/4.756/6.768/1.152 ms
#kernel
IpInHdrErrors                   0                  0.0
IcmpInErrors                    0                  0.0
IcmpInCsumErrors                0                  0.0
TcpRetransSegs                  0                  0.0
TcpInCsumErrors                 0                  0.0
UdpInCsumErrors                 0                  0.0
"""  # link_packet_corruption 10%: a burst whose lost frame left no checksum error (corruption can look like plain loss)

# ---- ospf_neighbors_path ---------------------------------------------------------------------------------
OSPF_OK = """\
== router_dist_1_1

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.0        1 Full/Backup     16m44s            35.211s 172.16.0.6      eth0:172.16.0.7                      0     0     0

== router_core_1

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.1        1 Full/DR         16m44s            35.158s 172.16.0.1      eth0:172.16.0.0                      0     0     0
172.16.0.3        1 Full/DR         16m40s            34.797s 172.16.0.3      eth1:172.16.0.2                      0     0     0
172.16.0.7        1 Full/DR         16m44s            35.066s 172.16.0.7      eth2:172.16.0.6                      0     0     0

== router_core_3

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.0        1 Full/Backup     16m35s            34.935s 172.16.0.2      eth0:172.16.0.3                      0     0     0
172.16.0.1        1 Full/Backup     16m40s            35.043s 172.16.0.4      eth1:172.16.0.5                      0     0     0
172.16.0.11       1 Full/DR         16m43s            36.788s 172.16.0.11     eth2:172.16.0.10                     0     0     0

== server_access_router

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.3        1 Full/Backup     16m43s            34.558s 172.16.0.10     eth7:172.16.0.11                     0     0     0

"""  # healthy network, four path routers of pc_1
OSPF_MISSING_DIST = """\
== router_dist_1_1

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL

== router_core_1

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.1        1 Full/DR         47m24s            35.551s 172.16.0.1      eth0:172.16.0.0                      0     0     0
172.16.0.3        1 Full/DR         6m22s             32.539s 172.16.0.3      eth1:172.16.0.2                      0     0     0

== router_core_3

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.1        1 Full/Backup     47m19s            35.412s 172.16.0.4      eth1:172.16.0.5                      0     0     0
172.16.0.11       1 Full/DR         47m22s            37.285s 172.16.0.11     eth2:172.16.0.10                     0     0     0
172.16.0.0        1 Full/Backup     6m22s             34.734s 172.16.0.2      eth0:172.16.0.3                      0     0     0

== server_access_router

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.3        1 Full/Backup     47m23s            34.981s 172.16.0.10     eth7:172.16.0.11                     0     0     0

"""  # ospf_neighbor_missing on router_dist_1_1
OSPF_MISSING_CORE = """\
== router_dist_1_1

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL

== router_core_1

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL

== router_core_3

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.1        1 Full/Backup     49m13s            31.733s 172.16.0.4      eth1:172.16.0.5                      0     0     0
172.16.0.11       1 Full/DR         49m16s            33.609s 172.16.0.11     eth2:172.16.0.10                     0     0     0

== server_access_router

Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.3        1 Full/Backup     49m16s            31.232s 172.16.0.10     eth7:172.16.0.11                     0     0     0

"""  # ospf_neighbor_missing on router_core_1

# ---- routes_path -----------------------------------------------------------------------------------------
ROUTES_OK = """\
== router_dist_1_1
Codes: K - kernel route, C - connected, L - local, S - static,
       R - RIP, O - OSPF, I - IS-IS, B - BGP, E - EIGRP, N - NHRP,
       T - Table, v - VNC, V - VNC-Direct, A - Babel, F - PBR,
       f - OpenFabric, t - Table-Direct,
       > - selected route, * - FIB route, q - queued, r - rejected, b - backup
       t - trapped, o - offload failure

IPv4 unicast VRF default:
O   10.1.1.0/24 [110/10] is directly connected, br0, weight 1, 00:17:25
O>* 10.2.1.0/24 [110/40] via 172.16.0.6, eth0, weight 1, 00:16:35
O>* 10.200.0.0/24 [110/40] via 172.16.0.6, eth0, weight 1, 00:16:30
O>* 172.16.0.0/31 [110/20] via 172.16.0.6, eth0, weight 1, 00:16:40
O>* 172.16.0.2/31 [110/20] via 172.16.0.6, eth0, weight 1, 00:16:30
O>* 172.16.0.4/31 [110/30] via 172.16.0.6, eth0, weight 1, 00:16:40
O   172.16.0.6/31 [110/10] is directly connected, eth0, weight 1, 00:17:25
O>* 172.16.0.8/31 [110/30] via 172.16.0.6, eth0, weight 1, 00:16:40
O>* 172.16.0.10/31 [110/30] via 172.16.0.6, eth0, weight 1, 00:16:30
== router_core_1
Codes: K - kernel route, C - connected, L - local, S - static,
       R - RIP, O - OSPF, I - IS-IS, B - BGP, E - EIGRP, N - NHRP,
       T - Table, v - VNC, V - VNC-Direct, A - Babel, F - PBR,
       f - OpenFabric, t - Table-Direct,
       > - selected route, * - FIB route, q - queued, r - rejected, b - backup
       t - trapped, o - offload failure

IPv4 unicast VRF default:
O>* 10.1.1.0/24 [110/20] via 172.16.0.7, eth2, weight 1, 00:16:41
O>* 10.2.1.0/24 [110/30] via 172.16.0.1, eth0, weight 1, 00:16:36
O>* 10.200.0.0/24 [110/30] via 172.16.0.3, eth1, weight 1, 00:16:31
O   172.16.0.0/31 [110/10] is directly connected, eth0, weight 1, 00:17:26
O   172.16.0.2/31 [110/10] is directly connected, eth1, weight 1, 00:16:36
O>* 172.16.0.4/31 [110/20] via 172.16.0.1, eth0, weight 1, 00:16:31
  *                        via 172.16.0.3, eth1, weight 1, 00:16:31
O   172.16.0.6/31 [110/10] is directly connected, eth2, weight 1, 00:16:46
O>* 172.16.0.8/31 [110/20] via 172.16.0.1, eth0, weight 1, 00:16:41
O>* 172.16.0.10/31 [110/20] via 172.16.0.3, eth1, weight 1, 00:16:31
== router_core_3
Codes: K - kernel route, C - connected, L - local, S - static,
       R - RIP, O - OSPF, I - IS-IS, B - BGP, E - EIGRP, N - NHRP,
       T - Table, v - VNC, V - VNC-Direct, A - Babel, F - PBR,
       f - OpenFabric, t - Table-Direct,
       > - selected route, * - FIB route, q - queued, r - rejected, b - backup
       t - trapped, o - offload failure

IPv4 unicast VRF default:
O>* 10.1.1.0/24 [110/30] via 172.16.0.2, eth0, weight 1, 00:16:36
O>* 10.2.1.0/24 [110/30] via 172.16.0.4, eth1, weight 1, 00:16:36
O>* 10.200.0.0/24 [110/20] via 172.16.0.11, eth2, weight 1, 00:16:44
O>* 172.16.0.0/31 [110/20] via 172.16.0.2, eth0, weight 1, 00:16:36
  *                        via 172.16.0.4, eth1, weight 1, 00:16:36
O   172.16.0.2/31 [110/10] is directly connected, eth0, weight 1, 00:17:26
O   172.16.0.4/31 [110/10] is directly connected, eth1, weight 1, 00:17:26
O>* 172.16.0.6/31 [110/20] via 172.16.0.2, eth0, weight 1, 00:16:36
O>* 172.16.0.8/31 [110/20] via 172.16.0.4, eth1, weight 1, 00:16:36
O   172.16.0.10/31 [110/10] is directly connected, eth2, weight 1, 00:17:26
== server_access_router
Codes: K - kernel route, C - connected, L - local, S - static,
       R - RIP, O - OSPF, I - IS-IS, B - BGP, E - EIGRP, N - NHRP,
       T - Table, v - VNC, V - VNC-Direct, A - Babel, F - PBR,
       f - OpenFabric, t - Table-Direct,
       > - selected route, * - FIB route, q - queued, r - rejected, b - backup
       t - trapped, o - offload failure

IPv4 unicast VRF default:
O>* 10.1.1.0/24 [110/40] via 172.16.0.10, eth7, weight 1, 00:16:36
O>* 10.2.1.0/24 [110/40] via 172.16.0.10, eth7, weight 1, 00:16:36
O   10.200.0.0/24 [110/10] is directly connected, br0, weight 1, 00:17:24
O>* 172.16.0.0/31 [110/30] via 172.16.0.10, eth7, weight 1, 00:16:36
O>* 172.16.0.2/31 [110/20] via 172.16.0.10, eth7, weight 1, 00:16:41
O>* 172.16.0.4/31 [110/20] via 172.16.0.10, eth7, weight 1, 00:16:41
O>* 172.16.0.6/31 [110/30] via 172.16.0.10, eth7, weight 1, 00:16:36
O>* 172.16.0.8/31 [110/30] via 172.16.0.10, eth7, weight 1, 00:16:36
O   172.16.0.10/31 [110/10] is directly connected, eth7, weight 1, 00:17:24
"""  # healthy network
ROUTES_MISSING_DIST = """\
== router_dist_1_1
== router_core_1
Codes: K - kernel route, C - connected, L - local, S - static,
       R - RIP, O - OSPF, I - IS-IS, B - BGP, E - EIGRP, N - NHRP,
       T - Table, v - VNC, V - VNC-Direct, A - Babel, F - PBR,
       f - OpenFabric, t - Table-Direct,
       > - selected route, * - FIB route, q - queued, r - rejected, b - backup
       t - trapped, o - offload failure

IPv4 unicast VRF default:
O>* 10.2.1.0/24 [110/30] via 172.16.0.1, eth0, weight 1, 00:47:15
O   10.200.0.0/24 [110/30] via 172.16.0.3, eth1, weight 1, 00:06:23
O   172.16.0.0/31 [110/10] is directly connected, eth0, weight 1, 00:48:05
O   172.16.0.2/31 [110/10] is directly connected, eth1, weight 1, 00:06:23
O>* 172.16.0.4/31 [110/20] via 172.16.0.1, eth0, weight 1, 00:06:23
  *                        via 172.16.0.3, eth1, weight 1, 00:06:23
O   172.16.0.6/31 [110/10] is directly connected, eth2, weight 1, 00:00:15
O>* 172.16.0.8/31 [110/20] via 172.16.0.1, eth0, weight 1, 00:47:20
O   172.16.0.10/31 [110/20] via 172.16.0.3, eth1, weight 1, 00:06:23
== router_core_3
Codes: K - kernel route, C - connected, L - local, S - static,
       R - RIP, O - OSPF, I - IS-IS, B - BGP, E - EIGRP, N - NHRP,
       T - Table, v - VNC, V - VNC-Direct, A - Babel, F - PBR,
       f - OpenFabric, t - Table-Direct,
       > - selected route, * - FIB route, q - queued, r - rejected, b - backup
       t - trapped, o - offload failure

IPv4 unicast VRF default:
O>* 10.2.1.0/24 [110/30] via 172.16.0.4, eth1, weight 1, 00:47:15
O>* 10.200.0.0/24 [110/20] via 172.16.0.11, eth2, weight 1, 00:47:23
O>* 172.16.0.0/31 [110/20] via 172.16.0.2, eth0, weight 1, 00:06:23
  *                        via 172.16.0.4, eth1, weight 1, 00:06:23
O   172.16.0.2/31 [110/10] is directly connected, eth0, weight 1, 00:07:08
O   172.16.0.4/31 [110/10] is directly connected, eth1, weight 1, 00:48:05
O   172.16.0.6/31 [110/20] via 172.16.0.2, eth0, weight 1, 00:00:15
O>* 172.16.0.8/31 [110/20] via 172.16.0.4, eth1, weight 1, 00:47:15
O   172.16.0.10/31 [110/10] is directly connected, eth2, weight 1, 00:48:05
== server_access_router
Codes: K - kernel route, C - connected, L - local, S - static,
       R - RIP, O - OSPF, I - IS-IS, B - BGP, E - EIGRP, N - NHRP,
       T - Table, v - VNC, V - VNC-Direct, A - Babel, F - PBR,
       f - OpenFabric, t - Table-Direct,
       > - selected route, * - FIB route, q - queued, r - rejected, b - backup
       t - trapped, o - offload failure

IPv4 unicast VRF default:
O>* 10.2.1.0/24 [110/40] via 172.16.0.10, eth7, weight 1, 00:47:15
O   10.200.0.0/24 [110/10] is directly connected, br0, weight 1, 00:48:03
O>* 172.16.0.0/31 [110/30] via 172.16.0.10, eth7, weight 1, 00:47:15
O>* 172.16.0.2/31 [110/20] via 172.16.0.10, eth7, weight 1, 00:06:23
O>* 172.16.0.4/31 [110/20] via 172.16.0.10, eth7, weight 1, 00:47:20
O>* 172.16.0.6/31 [110/30] via 172.16.0.10, eth7, weight 1, 00:00:15
O>* 172.16.0.8/31 [110/30] via 172.16.0.10, eth7, weight 1, 00:47:15
O   172.16.0.10/31 [110/10] is directly connected, eth7, weight 1, 00:48:03
"""  # ospf_neighbor_missing on router_dist_1_1
ROUTES_MISSING_CORE = """\
== router_dist_1_1
Codes: K - kernel route, C - connected, L - local, S - static,
       R - RIP, O - OSPF, I - IS-IS, B - BGP, E - EIGRP, N - NHRP,
       T - Table, v - VNC, V - VNC-Direct, A - Babel, F - PBR,
       f - OpenFabric, t - Table-Direct,
       > - selected route, * - FIB route, q - queued, r - rejected, b - backup
       t - trapped, o - offload failure

IPv4 unicast VRF default:
O   10.1.1.0/24 [110/10] is directly connected, br0, weight 1, 00:01:13
O   172.16.0.6/31 [110/10] is directly connected, eth0, weight 1, 00:00:19
== router_core_1
== router_core_3
Codes: K - kernel route, C - connected, L - local, S - static,
       R - RIP, O - OSPF, I - IS-IS, B - BGP, E - EIGRP, N - NHRP,
       T - Table, v - VNC, V - VNC-Direct, A - Babel, F - PBR,
       f - OpenFabric, t - Table-Direct,
       > - selected route, * - FIB route, q - queued, r - rejected, b - backup
       t - trapped, o - offload failure

IPv4 unicast VRF default:
O>* 10.2.1.0/24 [110/30] via 172.16.0.4, eth1, weight 1, 00:49:09
O>* 10.200.0.0/24 [110/20] via 172.16.0.11, eth2, weight 1, 00:49:17
O>* 172.16.0.0/31 [110/20] via 172.16.0.4, eth1, weight 1, 00:00:54
O   172.16.0.2/31 [110/10] is directly connected, eth0, weight 1, 00:09:02
O   172.16.0.4/31 [110/10] is directly connected, eth1, weight 1, 00:49:59
O>* 172.16.0.8/31 [110/20] via 172.16.0.4, eth1, weight 1, 00:49:09
O   172.16.0.10/31 [110/10] is directly connected, eth2, weight 1, 00:49:59
== server_access_router
Codes: K - kernel route, C - connected, L - local, S - static,
       R - RIP, O - OSPF, I - IS-IS, B - BGP, E - EIGRP, N - NHRP,
       T - Table, v - VNC, V - VNC-Direct, A - Babel, F - PBR,
       f - OpenFabric, t - Table-Direct,
       > - selected route, * - FIB route, q - queued, r - rejected, b - backup
       t - trapped, o - offload failure

IPv4 unicast VRF default:
O>* 10.2.1.0/24 [110/40] via 172.16.0.10, eth7, weight 1, 00:49:09
O   10.200.0.0/24 [110/10] is directly connected, br0, weight 1, 00:49:57
O>* 172.16.0.0/31 [110/30] via 172.16.0.10, eth7, weight 1, 00:49:09
O>* 172.16.0.2/31 [110/20] via 172.16.0.10, eth7, weight 1, 00:08:17
O>* 172.16.0.4/31 [110/20] via 172.16.0.10, eth7, weight 1, 00:49:14
O>* 172.16.0.8/31 [110/30] via 172.16.0.10, eth7, weight 1, 00:49:09
O   172.16.0.10/31 [110/10] is directly connected, eth7, weight 1, 00:49:57
"""  # ospf_neighbor_missing on router_core_1

# ---- link_counters_path ----------------------------------------------------------------------------------
LINKS_OK = """\
== router_dist_1_1
1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default qlen 1000
    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
             0       0      0       0       0       0 
2: br0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT group default qlen 1000
    link/ether 12:12:e8:a9:11:d2 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
         78979    1121      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
       1446843    1523      0       0       0       0 
143: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether ca:5f:58:4a:71:a9 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
       1456835    1531      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        130739    1291      0       0       0       0 
147: eth1: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 12:12:e8:a9:11:d2 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
         94673    1121      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
       1446789    1522      0       0       0       0 
== router_core_1
1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default qlen 1000
    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
             0       0      0       0       0       0 
149: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether 7a:58:db:6a:a0:1f brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
         10668     127      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         11420     132      0       0       0       0 
163: eth1: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether 8a:3f:84:c3:b0:18 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
       1452631    1490      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        115513    1218      0       0       0       0 
167: eth2: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether 5e:e1:cc:b2:81:50 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
        131555    1291      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
       1456019    1531      0       0       0       0 
== router_core_3
1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default qlen 1000
    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
             0       0      0       0       0       0 
144: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether e2:b6:fe:f8:a7:a2 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
        116347    1218      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
       1451797    1490      0       0       0       0 
154: eth1: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether ae:26:ed:6b:cb:8d brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
         68544     560      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        600122     663      0       0       0       0 
162: eth2: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether 26:b7:99:df:40:97 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
       2035673    1947      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        167679    1572      0       0       0       0 
== server_access_router
1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default qlen 1000
    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
             0       0      0       0       0       0 
2: br0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT group default qlen 1000
    link/ether 2e:c0:5d:99:1d:6d brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
       1999663    1828      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        164525    1537      0       0       0       0 
169: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether f6:7d:ac:c2:13:da brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
          5234      58      0       1       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         11394     150      0       0       0       0 
173: eth1: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether a2:32:e6:06:25:70 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
          8744     117      0       0       0       0 
174: eth2: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 86:eb:66:2c:49:10 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
          8744     117      0       0       0       0 
175: eth3: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 8e:f3:a4:c5:08:84 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
          8744     117      0       0       0       0 
176: eth4: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 2e:c0:5d:99:1d:6d brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
          8744     117      0       0       0       0 
177: eth5: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 72:91:e1:b5:70:2a brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
       1943769    1505      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         86505    1239      0       0       0       0 
178: eth6: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 8e:b2:d8:03:fb:6d brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
         76312     266      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         84114     382      0       0       0       0 
179: eth7: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether ce:43:f0:bd:f6:4f brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
        169491    1573      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
       2035793    1950      0       0       0       0 
"""  # healthy network (server_access_router eth0 shows one dropped frame)
LINKS_OK_UNDER_CORRUPTION = """\
== router_dist_1_1
1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default qlen 1000
    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
             0       0      0       0       0       0 
2: br0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT group default qlen 1000
    link/ether 12:12:e8:a9:11:d2 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
        478367    7670      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
      10122578    9648      0       0       0       0 
143: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether ca:5f:58:4a:71:a9 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
      10121366    9461      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        647431    7794      0       0       0       0 
147: eth1: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 12:12:e8:a9:11:d2 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
        585765    7670      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
      10122524    9647      0       0       0       0 
== router_core_1
1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default qlen 1000
    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
             0       0      0       0       0       0 
303: eth1: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether 8a:3f:84:c3:b0:18 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
        814696     717      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         43930     548      0       0       0       0 
149: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether 7a:58:db:6a:a0:1f brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
         30614     346      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         32778     355      0       0       0       0 
167: eth2: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether 5e:e1:cc:b2:81:50 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
        649381    7794      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
      10119434    9461      0       0       0       0 
== router_core_3
1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default qlen 1000
    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
             0       0      0       0       0       0 
302: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether e2:b6:fe:f8:a7:a2 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
         44342     552      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        814552     717      0       0       0       0 
154: eth1: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether ae:26:ed:6b:cb:8d brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
        258620    2786      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
       3990147    3539      0       0       0       0 
162: eth2: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether 26:b7:99:df:40:97 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
      14551495   12442      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        803213    9504      0       0       0       0 
== server_access_router
1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default qlen 1000
    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
             0       0      0       0       0       0 
2: br0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT group default qlen 1000
    link/ether 2e:c0:5d:99:1d:6d brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
      14332913   11932      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        769063    9155      0       0       0       0 
169: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether f6:7d:ac:c2:13:da brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
         27324     281      0       1       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         35760     477      0       0       0       0 
173: eth1: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether a2:32:e6:06:25:70 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
          6120      64      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         24470     312      0       0       0       0 
174: eth2: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 86:eb:66:2c:49:10 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         18506     250      0       0       0       0 
175: eth3: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 8e:f3:a4:c5:08:84 brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         18506     250      0       0       0       0 
176: eth4: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 2e:c0:5d:99:1d:6d brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
             0       0      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
         18506     250      0       0       0       0 
177: eth5: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 72:91:e1:b5:70:2a brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
      14306431   11034      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        587621    8314      0       0       0       0 
178: eth6: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel master br0 state UP mode DEFAULT group default qlen 1000
    link/ether 8e:b2:d8:03:fb:6d brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
        160146     554      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
        176730     802      0       0       0       0 
179: eth7: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
    link/ether ce:43:f0:bd:f6:4f brd ff:ff:ff:ff:ff:ff
    RX:  bytes packets errors dropped  missed   mcast           
        805061    9502      0       0       0       0 
    TX:  bytes packets errors dropped carrier collsns           
      14549545   12442      0       0       0       0 
"""  # link_packet_corruption 30%: the router counters stay silent

# ---- tc_services -----------------------------------------------------------------------------------------
TC_OK = """\
== dns_server
qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 
 Sent 5114 bytes 59 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
  maxpacket 0 drop_overlimit 0 new_flow_count 0 ecn_mark 0
  new_flows_len 0 old_flows_len 0
== load_balancer
qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 
 Sent 1943715 bytes 1505 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
  maxpacket 0 drop_overlimit 0 new_flow_count 0 ecn_mark 0
  new_flows_len 0 old_flows_len 0
"""  # healthy network
TC_DNS_DELAY = """\
== dns_server
qdisc netem 8009: root refcnt 2 limit 1000 delay 1s seed 7805537769638625350
 Sent 870 bytes 9 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
== load_balancer
qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 
 Sent 5836674 bytes 4584 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
  maxpacket 0 drop_overlimit 0 new_flow_count 0 ecn_mark 0
  new_flows_len 0 old_flows_len 0
"""  # dns_lookup_latency 1000 ms: netem on dns_server
TC_LB_SHAPING = """\
== dns_server
qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64 
 Sent 14880 bytes 152 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
  maxpacket 0 drop_overlimit 0 new_flow_count 0 ecn_mark 0
  new_flows_len 0 old_flows_len 0
== load_balancer
qdisc netem 1: root refcnt 2 limit 1000 delay 300ms seed 10032666484229255978
 Sent 557370 bytes 448 pkt (dropped 0, overlimits 0 requeues 0) 
 backlog 0b 0p requeues 0
qdisc tbf 10: parent 1:1 rate 256Kbit burst 128Kb lat 0us 
 Sent 557370 bytes 448 pkt (dropped 0, overlimits 491 requeues 0) 
 backlog 0b 0p requeues 0
"""  # incast: netem delay and tbf on load_balancer

# ---- named_status ----------------------------------------------------------------------------------------
NAMED_OK = """\
== dns_server
29 /usr/sbin/named -f -u bind
"""  # healthy network
NAMED_DOWN = """\
== dns_server
"""  # dns_service_down: pgrep prints nothing


CASES = [                                                            # (tool, real output, ticket PC, expected label)
    ("dig_name", DIG_OK, "pc_1_1_1_1", "ok"),                                                         # healthy network
    ("dig_name", DIG_SLOW_500, "pc_1_1_1_1", "slow"),                                                 # dns_lookup_latency 500 ms: Query time 511 msec
    ("dig_name", DIG_SLOW_2000, "pc_1_1_1_1", "slow"),                                                # dns_lookup_latency 2000 ms: Query time 2004 msec
    ("dig_name", DIG_TIMEOUT, "pc_1_1_1_1", "timeout"),                                               # host_incorrect_dns: resolver 192.0.2.1 never answers
    ("dig_name", DIG_TIMEOUT_GATEWAY, "pc_1_1_1_1", "timeout"),                                       # host_incorrect_gateway: the query leaves through a gateway that does not exist
    ("dig_name", DIG_REFUSED, "pc_1_1_1_1", "refused"),                                               # dns_service_down: nobody listens on port 53
    ("dig_name", DIG_UNREACHABLE, "pc_1_1_1_1", "unreachable"),                                       # ospf_neighbor_missing on the distribution router, 70 s later: the PC lost its lease
    ("dig_name", DIG_NXDOMAIN, "pc_1_1_1_1", "other"),                                                # healthy network, another name asked (nosuchhost.local): status NXDOMAIN, no answer
    ("dig_server", DIGS_OK, "pc_1_1_1_1", "ok"),                                                      # healthy network
    ("dig_server", DIGS_OK_WRONG_RESOLV, "pc_1_1_1_1", "ok"),                                         # host_incorrect_dns: the real server still answers a direct query
    ("dig_server", DIGS_SLOW, "pc_1_1_1_1", "slow"),                                                  # dns_lookup_latency 1000 ms
    ("dig_server", DIGS_REFUSED, "pc_1_1_1_1", "refused"),                                            # dns_service_down
    ("dig_server", DIGS_TIMEOUT, "pc_1_1_1_1", "timeout"),                                            # host_incorrect_gateway
    ("resolv_conf", RESOLV_OK, "pc_1_1_1_1", "ok"),                                                   # healthy network
    ("resolv_conf", RESOLV_WRONG, "pc_1_1_1_1", "wrong_server"),                                      # host_incorrect_dns: 192.0.2.1
    ("resolv_conf", RESOLV_EMPTY, "pc_1_1_1_1", "empty"),                                             # resolv.conf emptied by hand (not one of the 9 faults)
    ("curl_web", CURL_OK, "pc_1_1_1_1", "ok"),                                                        # healthy network
    ("curl_web", CURL_DNS_FAIL_DOWN, "pc_1_1_1_1", "dns_fail"),                                       # dns_service_down: lookup refused at once
    ("curl_web", CURL_DNS_FAIL_RESOLV, "pc_1_1_1_1", "dns_fail"),                                     # host_incorrect_dns: lookup times out after about 5 s
    ("curl_web", CURL_DNS_SLOW, "pc_1_1_1_1", "dns_slow"),                                            # dns_lookup_latency 1000 ms
    ("curl_web", CURL_SLOW_BOTTLENECK, "pc_1_1_1_1", "slow"),                                         # link_capacity_bottleneck 200 kbit
    ("curl_web", CURL_SLOW_LOSS, "pc_1_1_1_1", "slow"),                                               # netem_random_loss 30%
    ("curl_web", CURL_SLOW_INCAST, "pc_1_1_1_1", "slow"),                                             # incast: 300 ms delay and 256 kbit on the load balancer
    ("curl_web", CURL_NO_ADDRESS, "pc_1_1_1_1", "no_address"),                                        # ospf_neighbor_missing on the distribution router, 70 s later: no DHCP lease
    ("curl_web", CURL_CONNECT_FAIL, "pc_1_1_1_1", "connect_fail"),                                    # nginx stopped on the load balancer by hand (not one of the 9 faults)
    ("ping_web", PING_OK, "pc_1_1_1_1", "ok"),                                                        # healthy network
    ("ping_web", PING_LOSS, "pc_1_1_1_1", "loss"),                                                    # netem_random_loss 30%: 16 of 20 replies
    ("ping_web", PING_HIGH_RTT, "pc_1_1_1_1", "high_rtt"),                                            # incast: 304 ms round trips
    ("ping_web", PING_UNREACHABLE, "pc_1_1_1_1", "unreachable"),                                      # host_incorrect_gateway: no route to host
    ("ping_web", PING_UNREACHABLE_ICMP_ERRORS, "pc_1_1_1_1", "unreachable"),                          # ospf_neighbor_missing 12 s after injection: 100% loss with '+2 errors' (the router answers net unreachable)
    ("ping_web", PING_UNREACHABLE_NO_ADDRESS, "pc_1_1_1_1", "unreachable"),                           # no address: ping cannot even connect
    ("ping_gateway", PINGGW_OK, "pc_1_1_1_1", "ok"),                                                  # healthy network
    ("ping_gateway", PINGGW_OK_WRONG_GW, "pc_1_1_1_1", "ok"),                                         # host_incorrect_gateway: the real gateway still answers on the PC's own subnet
    ("ping_gateway", PINGGW_FAIL, "pc_1_1_1_1", "fail"),                                              # no address any more: nothing can be sent
    ("route_default", ROUTE_OK, "pc_1_1_1_1", "ok"),                                                  # healthy network, pc_1
    ("route_default", ROUTE_OK_PC2, "pc_2_1_1_1", "ok"),                                              # healthy network, pc_2 (gateway 10.2.1.1)
    ("route_default", ROUTE_WRONG_GW, "pc_1_1_1_1", "wrong_gateway"),                                 # host_incorrect_gateway: default via 10.1.1.254
    ("route_default", ROUTE_NO_ADDRESS, "pc_1_1_1_1", "no_address"),                                  # no DHCP lease: eth0 has no address
    ("route_default", ROUTE_NO_DEFAULT, "pc_1_1_1_1", "no_default"),                                  # default route deleted by hand (not one of the 9 faults)
    ("traceroute_web", TRACE_OK, "pc_1_1_1_1", "ok"),                                                 # healthy network
    ("traceroute_web", TRACE_OK_WITH_STAR, "pc_1_1_1_1", "ok"),                                       # netem_random_loss 30%: one reply lost, the target still answers at hop 6
    ("traceroute_web", TRACE_STOPS_EARLY, "pc_1_1_1_1", "stops_early"),                               # ospf_neighbor_missing on the distribution router, 12 s after injection
    ("traceroute_web", TRACE_UNREACHABLE, "pc_1_1_1_1", "unreachable"),                               # host_incorrect_gateway: not even the first hop answers
    ("traceroute_web", TRACE_UNREACHABLE_NO_ADDRESS, "pc_1_1_1_1", "unreachable"),                    # no address: traceroute cannot connect
    ("traceroute_web", TRACE_STOPS_EARLY_CORE, "pc_1_1_1_1", "stops_early"),                          # ospf_neighbor_missing on router_core_1: the distribution router answers !N
    ("mtr_web", MTR_OK, "pc_1_1_1_1", "ok"),                                                          # healthy network
    ("mtr_web", MTR_LOSS, "pc_1_1_1_1", "loss"),                                                      # netem_random_loss 30%: loss from hop 3 on
    ("mtr_web", MTR_UNREACHABLE, "pc_1_1_1_1", "unreachable"),                                        # no DHCP lease: mtr cannot send
    ("mtr_web", MTR_UNREACHABLE_ROUTER_REPLIES, "pc_1_1_1_1", "unreachable"),                         # ospf_neighbor_missing 12 s after injection: rows of ???, then 10.1.1.1 answering 'unreachable' (95% loss)
    ("mtr_web", MTR_LOSS_SERVER_LINK, "pc_1_1_1_1", "loss"),                                          # link_packet_corruption 20% on the server router's uplink: loss from hop 4 on
    ("mtr_web", MTR_LOSS_GATEWAY_HEALING, "pc_1_1_1_1", "loss"),                                      # host_incorrect_gateway: 55% loss on every hop while the PC regains its route
    ("nstat_pc", NSTAT_OK, "pc_1_1_1_1", "ok"),                                                       # healthy network
    ("nstat_pc", NSTAT_LOSS_CLEAN, "pc_1_1_1_1", "loss_clean"),                                       # netem_random_loss 30%: replies missing, all checksum counters zero
    ("nstat_pc", NSTAT_CSUM, "pc_1_1_1_1", "csum_errors"),                                            # link_packet_corruption 30%: IcmpInCsumErrors 2
    ("nstat_pc", NSTAT_UNREACHABLE, "pc_1_1_1_1", "unreachable"),                                     # no DHCP lease: the ping cannot start
    ("nstat_pc", NSTAT_UNREACHABLE_ICMP_ERRORS, "pc_1_1_1_1", "unreachable"),                         # ospf_neighbor_missing 12 s after injection: 0 of 20 replies, '+2 errors'
    ("nstat_pc", NSTAT_CSUM_10, "pc_1_1_1_1", "csum_errors"),                                         # link_packet_corruption 10%: a burst that saw checksum errors
    ("nstat_pc", NSTAT_LOSS_CLEAN_UNDER_CORRUPTION, "pc_1_1_1_1", "loss_clean"),                      # link_packet_corruption 10%: a burst whose lost frame left no checksum error (corruption can look like plain loss)
    ("ospf_neighbors_path", OSPF_OK, "pc_1_1_1_1", "ok"),                                             # healthy network, four path routers of pc_1
    ("ospf_neighbors_path", OSPF_MISSING_DIST, "pc_1_1_1_1", "missing"),                              # ospf_neighbor_missing on router_dist_1_1
    ("ospf_neighbors_path", OSPF_MISSING_CORE, "pc_1_1_1_1", "missing"),                              # ospf_neighbor_missing on router_core_1
    ("routes_path", ROUTES_OK, "pc_1_1_1_1", "ok"),                                                   # healthy network
    ("routes_path", ROUTES_MISSING_DIST, "pc_1_1_1_1", "missing"),                                    # ospf_neighbor_missing on router_dist_1_1
    ("routes_path", ROUTES_MISSING_CORE, "pc_1_1_1_1", "missing"),                                    # ospf_neighbor_missing on router_core_1
    ("link_counters_path", LINKS_OK, "pc_1_1_1_1", "ok"),                                             # healthy network (server_access_router eth0 shows one dropped frame)
    ("link_counters_path", LINKS_OK_UNDER_CORRUPTION, "pc_1_1_1_1", "ok"),                            # link_packet_corruption 30%: the router counters stay silent
    ("tc_services", TC_OK, "pc_1_1_1_1", "ok"),                                                       # healthy network
    ("tc_services", TC_DNS_DELAY, "pc_1_1_1_1", "dns_delay"),                                         # dns_lookup_latency 1000 ms: netem on dns_server
    ("tc_services", TC_LB_SHAPING, "pc_1_1_1_1", "lb_shaping"),                                       # incast: netem delay and tbf on load_balancer
    ("named_status", NAMED_OK, "pc_1_1_1_1", "ok"),                                                   # healthy network
    ("named_status", NAMED_DOWN, "pc_1_1_1_1", "down"),                                               # dns_service_down: pgrep prints nothing
]

HEALTHY = {                                                          # one healthy output per tool for pc_1: used by the run and bank tests
    "dig_name": DIG_OK,                                                 # dig_name on a healthy network
    "dig_server": DIGS_OK,                                              # dig_server on a healthy network
    "resolv_conf": RESOLV_OK,                                           # resolv_conf on a healthy network
    "curl_web": CURL_OK,                                                # curl_web on a healthy network
    "ping_web": PING_OK,                                                # ping_web on a healthy network
    "ping_gateway": PINGGW_OK,                                          # ping_gateway on a healthy network
    "route_default": ROUTE_OK,                                          # route_default on a healthy network
    "traceroute_web": TRACE_OK,                                         # traceroute_web on a healthy network
    "mtr_web": MTR_OK,                                                  # mtr_web on a healthy network
    "nstat_pc": NSTAT_OK,                                               # nstat_pc on a healthy network
    "ospf_neighbors_path": OSPF_OK,                                     # ospf_neighbors_path on a healthy network
    "routes_path": ROUTES_OK,                                           # routes_path on a healthy network
    "link_counters_path": LINKS_OK,                                     # link_counters_path on a healthy network
    "tc_services": TC_OK,                                               # tc_services on a healthy network
    "named_status": NAMED_OK,                                           # named_status on a healthy network
}


@pytest.mark.parametrize("tool,output,pc,expected", CASES, ids=[f"{c[0]}-{c[3]}-{i}" for i, c in enumerate(CASES)])  # one test per real output
def test_real_output_gets_the_expected_label(tool, output, pc, expected):  # the heart of this file
    assert parsers.parse(tool, output, pc) == expected               # the parser reads the real output the way the comment says


def test_expected_labels_belong_to_the_catalogue():                  # a typo in CASES would otherwise pass for a wrong label
    for tool, _, _, expected in CASES:                               # every case
        assert expected in catalog.LABELS[tool], (tool, expected)    # the expected label is one the tool can return


def test_every_tool_has_a_healthy_case_and_it_is_ok():               # abnormal = label != "ok", so healthy output must say ok
    assert set(HEALTHY) == set(catalog.TOOL_NAMES)                   # all 15 tools have a healthy sample
    for tool, output in HEALTHY.items():                             # every healthy sample
        assert parsers.parse(tool, output, "pc_1_1_1_1") == "ok", tool  # reads as ok


def test_empty_output_is_never_ok():                                 # a killed command prints nothing: that is no evidence of health
    for tool in catalog.TOOL_NAMES:                                  # every tool
        for pc in ("pc_1_1_1_1", "pc_2_1_1_1"):                      # either ticket PC
            try:                                                     # a parser either answers with a label of its set or refuses
                label = parsers.parse(tool, "", pc)                  # nothing to read
            except parsers.Unreadable:                               # refused: run_tool turns this into a MeasurementError
                continue                                             # fine
            assert label in catalog.LABELS[tool] and label != "ok", tool  # a label of the tool's set, and never ok
    assert parsers.parse("named_status", "== dns_server\n", "pc_1_1_1_1") == "down"  # the header alone means pgrep found nothing


def test_the_design_decides_what_the_gateway_should_be():            # same real output, other PC: pc_1's route is wrong for pc_2
    assert parsers.parse("route_default", HEALTHY["route_default"], "pc_2_1_1_1") == "wrong_gateway"  # 10.1.1.1 is not pc_2's gateway
    assert parsers.parse("route_default", ROUTE_OK_PC2, "pc_2_1_1_1") == "ok"  # pc_2's own output is fine for pc_2


def test_sections_split_multi_host_output():                         # the "== host" headers written by run_tool
    blocks = parsers.sections(HEALTHY["ospf_neighbors_path"])        # four routers in one text
    assert list(blocks) == ["router_dist_1_1", "router_core_1", "router_core_3", "server_access_router"]  # in path order
    assert blocks["router_core_1"].count("Full/") == 3 and blocks["server_access_router"].count("Full/") == 1  # their own adjacencies
    assert parsers.sections("no header at all") == {"": "no header at all"}  # text without a header is one unnamed block


def edit_counter(text: str, column: int, value: int) -> str:         # change one number of the first RX line of eth0 in a real `ip -s link` output
    i = text.index(" eth0:")                                         # the interface block
    k = text.index("\n", text.index("RX:", i)) + 1                   # start of its RX numbers line
    e = text.index("\n", k)                                         # end of that line
    nums = text[k:e].split()                                         # bytes packets errors dropped missed mcast
    nums[column] = str(value)                                        # the edit
    return text[:k] + "    " + " ".join(nums) + text[e:]              # the same output with one counter changed


def test_link_counter_rules_on_real_output_with_one_counter_edited():  # no real fault makes veth counters move (expected silent): the edit is the only way to reach "errors"
    base = HEALTHY["link_counters_path"]                             # real healthy counters of four routers
    assert parsers.parse("link_counters_path", base, "pc_1_1_1_1") == "ok"  # unedited: ok
    assert parsers.parse("link_counters_path", edit_counter(base, 2, 3), "pc_1_1_1_1") == "errors"    # RX errors
    assert parsers.parse("link_counters_path", edit_counter(base, 3, 50), "pc_1_1_1_1") == "errors"   # many drops
    assert parsers.parse("link_counters_path", edit_counter(base, 3, 1), "pc_1_1_1_1") == "ok"        # a stray drop is normal (server_access_router eth0 shows one on a healthy lab)
    assert parsers.parse("link_counters_path", edit_counter(base, 5, 40), "pc_1_1_1_1") == "ok"       # received multicast is normal traffic
