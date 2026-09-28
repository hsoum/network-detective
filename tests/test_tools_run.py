"""run_tool: timing, size, traffic and label bookkeeping, tested against a fake lab that replays real outputs."""
import pytest                                                        # skip when the tokenizer files are unavailable

from lab import ExecResult                                           # what Lab.exec returns
from tools import catalog, run                                       # modules under test

PC = "pc_1_1_1_1"                                                    # ticket PC used throughout

RESOLV = "nameserver 10.200.0.2\n"                                   # real: cat /etc/resolv.conf on a healthy PC (docs/RECON.md, capture 2026-10-14)
NAMED_UP = "29 /usr/sbin/named -f -u bind\n"                         # real: pgrep -a named on dns_server, healthy
OSPF_HDR = "\nNeighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL\n"  # real header line
OSPF = {                                                             # real: show ip ospf neighbor on the four path routers of pc_1, healthy
    "router_dist_1_1": OSPF_HDR + "172.16.0.0        1 Full/Backup     13m46s            33.522s 172.16.0.6      eth0:172.16.0.7                      0     0     0\n",  # dist router: its single uplink adjacency
    "router_core_1": OSPF_HDR + "172.16.0.1        1 Full/DR         13m46s            33.428s 172.16.0.1      eth0:172.16.0.0                      0     0     0\n"  # core_1: three adjacencies (first line)
                              "172.16.0.3        1 Full/DR         13m41s            33.068s 172.16.0.3      eth1:172.16.0.2                      0     0     0\n"  # core_1: second adjacency
                              "172.16.0.7        1 Full/DR         13m46s            33.335s 172.16.0.7      eth2:172.16.0.6                      0     0     0\n",  # core_1: third adjacency
    "router_core_3": OSPF_HDR + "172.16.0.0        1 Full/Backup     13m37s            33.141s 172.16.0.2      eth0:172.16.0.3                      0     0     0\n"  # core_3: three adjacencies (first line)
                              "172.16.0.1        1 Full/Backup     13m42s            33.251s 172.16.0.4      eth1:172.16.0.5                      0     0     0\n"  # core_3: second adjacency
                              "172.16.0.11       1 Full/DR         13m45s            34.983s 172.16.0.11     eth2:172.16.0.10                     0     0     0\n",  # core_3: third adjacency
    "server_access_router": OSPF_HDR + "172.16.0.3        1 Full/Backup     13m45s            32.668s 172.16.0.10     eth7:172.16.0.11                     0     0     0\n",  # server router: its single uplink adjacency
}
PING_GW = """PING 10.1.1.1 (10.1.1.1) 56(84) bytes of data.
64 bytes from 10.1.1.1: icmp_seq=1 ttl=64 time=1.72 ms
64 bytes from 10.1.1.1: icmp_seq=2 ttl=64 time=1.50 ms
64 bytes from 10.1.1.1: icmp_seq=3 ttl=64 time=1.90 ms

--- 10.1.1.1 ping statistics ---
3 packets transmitted, 3 received, 0% packet loss, time 1999ms
rtt min/avg/max/mdev = 1.495/1.705/1.904/0.167 ms
"""                                                                  # real: ping -c 3 -W 1 10.1.1.1 from pc_1, healthy


class FakeLab:                                                        # a stand-in for lab.Lab
    """Replays canned outputs per (host, command), with a fixed duration per call and a tx_bytes counter that grows by `grow` per read."""

    def __init__(self, outputs: dict, seconds: float = 0.5, grow: int = 450, code: int = 0):  # outputs: (host, command) -> text
        self.outputs, self.seconds, self.grow, self.code = outputs, seconds, grow, code  # canned data, and the exit status of every command
        self.calls, self.tx = [], 1000                               # every exec call, and the fake counter

    def exec(self, host, command, timeout=30):                       # same signature as lab.Lab.exec
        self.calls.append((host, command, timeout))                  # remember what was asked
        return ExecResult(host, command, self.outputs[(host, command)], self.seconds, self.code, False)  # the record Lab.exec returns

    def tx_bytes(self, host, iface="eth0"):                          # same signature as lab.Lab.tx_bytes
        self.tx += self.grow                                         # the PC "sent" something between two reads
        return self.tx                                                # the new counter value


def test_single_host_tool():                                         # a local inspection: no traffic, one exec
    cmd = catalog.command_for("resolv_conf", PC)                      # the exact command run_tool will send
    lab = FakeLab({(PC, cmd): RESOLV})                                # a lab that knows only that command
    r = run.run_tool(lab, "resolv_conf", PC)                          # run the tool
    assert r.tool == "resolv_conf" and r.host == PC                   # right tool, right host
    assert r.output == "== pc_1_1_1_1\nnameserver 10.200.0.2\n"     # header, then the text exactly as printed
    assert (r.lines, r.seconds, r.bytes_sent, r.hops) == (2, 0.5, 0, 0)  # local inspection sends nothing and crosses no router
    assert r.label == "ok" and r.abnormal is False                    # healthy resolver file: ok, not abnormal
    assert r.tokens > 0                                               # the output was tokenised
    assert len(lab.calls) == 1                                       # no tx_bytes reads for a test that sends no traffic


def test_multi_host_tool_adds_up_seconds_and_keeps_headers():        # path tool: four routers, one after the other
    cmd = catalog.command_for("ospf_neighbors_path", PC)              # the command sent to every router
    lab = FakeLab({(h, cmd): OSPF[h] for h in OSPF}, seconds=0.25)    # each router answers with its own output
    r = run.run_tool(lab, "ospf_neighbors_path", PC)                  # run the tool on the four routers
    assert r.host == "router_dist_1_1,router_core_1,router_core_3,server_access_router"  # run in path order
    assert [c[0] for c in lab.calls] == r.host.split(",")            # sequentially, in that order
    assert r.seconds == pytest.approx(4 * 0.25)                      # sum of the four exec wall-clocks
    assert r.output.count("== ") == 4                                # one header per router
    assert r.lines == len(r.output.splitlines())                      # lines counts the whole output, headers included
    assert r.label == "ok"                                            # four healthy routers


def test_traffic_tool_measures_tx_bytes_delta():                     # a PC test that sends packets
    cmd = catalog.command_for("ping_gateway", PC)                     # the exact command run_tool will send
    lab = FakeLab({(PC, cmd): PING_GW}, grow=450)                     # the counter grows by 450 between the two reads
    r = run.run_tool(lab, "ping_gateway", PC)                         # run the tool
    assert r.bytes_sent == 450                                       # counter after minus counter before
    assert r.hops == 0                                               # the gateway is on the PC's own subnet
    assert r.label == "ok"                                            # three of three pings answered
    assert [c[1] for c in lab.calls].count(cmd) == 1                 # the test itself ran once


def test_abnormal_follows_label():                                   # a dead resolver process: empty pgrep output
    cmd = catalog.command_for("named_status", PC)                     # the exact command run_tool will send
    lab = FakeLab({("dns_server", cmd): ""}, code=1)                  # pgrep printed nothing and exited 1, as it does when no process matches
    r = run.run_tool(lab, "named_status", PC)                         # run the tool
    assert r.output == "== dns_server\n" and r.lines == 1            # only the header
    assert r.label == "down" and r.abnormal is True                   # no named process: down, and abnormal


def test_sent_bytes_guards():                                        # no made-up traffic when a counter read failed
    assert run.sent_bytes(0, 5000) == 0                              # failed first read (Lab.tx_bytes returns 0); run_tool itself raises before using such a pair
    assert run.sent_bytes(5000, 0) == 0                              # failed second read
    assert run.sent_bytes(5000, 4000) == 0                           # counter went backwards
    assert run.sent_bytes(5000, 5600) == 600                          # a normal delta


def test_section_format():                                           # header, text, and exactly one newline between blocks
    assert run.section("h", "a\nb\n") == "== h\na\nb\n"               # text with a trailing newline keeps exactly one
    assert run.section("h", "a\nb") == "== h\na\nb\n"                # output without trailing newline gets one
    assert run.section("h", "") == "== h\n"                           # an empty output leaves only the header


def test_token_count_is_deterministic():                             # tiktoken cl100k_base, the same answer every time
    try:                                                              # the encoder is built from a cached file
        n = run.count_tokens("nameserver 10.200.0.2\n")               # count the tokens of a real line
    except Exception as e:                                           # no network and no cached encoder file
        pytest.skip(f"tokenizer unavailable: {e}")                    # no cached encoder and no network: skip, do not fail
    assert n == run.count_tokens("nameserver 10.200.0.2\n") and 3 <= n <= 20  # same text, same count, a plausible number
