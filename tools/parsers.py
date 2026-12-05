"""Turn the raw text of each tool into one outcome label from its fixed set (docs/DESIGN.md §4). Pure functions."""

from __future__ import annotations                                   # type hints may name classes defined below
import re                                                            # the outputs are plain text with stable shapes

import lab                                                           # the intended design: addresses, gateways, OSPF adjacencies, thresholds
from tools.catalog import DESIGN_PREFIXES, HEALTHY_QDISCS, SLOW_DIG_MS, SLOW_RTT_MS  # design prefixes and the frozen thresholds

DROP_NOISE = 10                                                      # a healthy router port may show one or two dropped frames since boot (RECON); this many is a symptom
CSUM_COUNTERS = ("IpInHdrErrors", "IcmpInErrors", "IcmpInCsumErrors", "TcpInCsumErrors", "UdpInCsumErrors")  # nstat counters a corrupted frame increments


class Unreadable(ValueError):                                        # raised instead of a label when the text does not hold what "ok" needs
    """The output lacks the lines a label needs, and the tool's label set has no catch-all label to say so."""


def sections(output: str) -> dict[str, str]:                         # split a multi-host output at its "== host" header lines
    """Split a multi-host output at its '== host' header lines."""
    blocks: dict[str, list[str]] = {}                                # host -> its lines, in first-seen order
    current = ""                                                     # lines before any header belong to the unnamed block
    for line in output.splitlines():                                 # walk the whole output
        if line.startswith("== "):                                   # a header written by run_tool
            current = line[3:].strip()                               # the host name after "== "
            blocks.setdefault(current, [])                           # start (or continue) that host's block
        else:                                                        # ordinary output line
            blocks.setdefault(current, []).append(line)              # belongs to the current host
    return {host: "\n".join(lines) for host, lines in blocks.items()}  # one text block per host


def ping_stats(text: str) -> tuple[int, int, float | None] | None:   # (sent, received, average RTT in ms) from a ping summary; None without one
    """(sent, received, average RTT) from a ping summary, or None when there is no summary."""
    m = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", text)  # "20 packets transmitted, 19 received, ..."
    if not m:                                                        # ping printed no summary (no address, killed, error before sending)
        return None                                                  # the caller treats that as no reply at all
    rtt = re.search(r"rtt min/avg/max/mdev = [\d.]+/([\d.]+)/", text)  # absent when nothing came back
    return int(m.group(1)), int(m.group(2)), float(rtt.group(1)) if rtt else None  # counts and the average


def parse_dig(output: str, ticket_pc: str) -> str:                   # dig_name and dig_server: ok | slow | timeout | refused | unreachable | other
    """Label for dig_name and dig_server."""
    low = output.lower()                                             # error texts are matched case-insensitively
    status = re.search(r"status:\s*(\w+)", output)                   # DNS status of the reply, absent when no reply came
    answer = re.search(rf"^{re.escape(lab.WEB_NAME)}\.?\s+\d+\s+IN\s+A\s+(\S+)", output, re.M)  # the A record in the answer section
    if answer and status and status.group(1) == "NOERROR":           # the resolver answered the question
        if answer.group(1) != lab.WEB_IP:                            # ... with an address that is not the load balancer
            return "other"                                           # a wrong answer is neither slow nor dead
        ms = re.search(r"Query time:\s*(\d+)\s*msec", output)        # dig's own timing of the exchange
        return "slow" if ms and float(ms.group(1)) >= SLOW_DIG_MS else "ok"  # late answer or normal answer
    if "connection refused" in low or (status and status.group(1) == "REFUSED"):  # nobody listens on port 53, or the server refuses the query
        return "refused"                                             # the resolver process is dead or refuses to serve
    if "unreachable" in low:                                         # "network unreachable" / "host unreachable": the PC has no way to send
        return "unreachable"                                         # no route to the resolver
    if "timed out" in low or "no servers could be reached" in low:   # the query went out and nothing came back in time
        return "timeout"                                             # silence from the resolver
    return "other"                                                   # SERVFAIL, NXDOMAIN, empty output, anything unexpected


def parse_resolv_conf(output: str, ticket_pc: str) -> str:           # ok | wrong_server | empty
    """Label for resolv_conf."""
    servers = re.findall(r"^nameserver\s+(\S+)", output, re.M)       # every resolver address the PC would try
    if not servers:                                                  # no resolver configured (or file missing)
        return "empty"                                               # the PC has nowhere to send queries
    return "ok" if all(s == lab.DNS_IP for s in servers) else "wrong_server"  # only the design's DNS server is acceptable


def parse_curl(output: str, ticket_pc: str) -> str:                  # ok | no_address | dns_fail | connect_fail | dns_slow | slow (labels of lab.UserCheck)
    """Label for curl_web (the labels of lab.UserCheck)."""
    vals = dict(re.findall(r"\b(code|dns|conn|total)=(\S+)", output))  # curl's -w fields
    if "code" not in vals:                                           # curl's -w line is printed even when curl fails: without it the command did not run
        raise Unreadable("curl_web: no code= field")                 # neither a page nor a failed page, and not a lost address either
    if "inet_ok" not in output:                                      # the PC has no IPv4 address: nothing else matters
        return "no_address"                                          # the DHCP lease is gone
    code = vals.get("code", "000")                                   # HTTP status, 000 when curl got none
    t_dns, t_total = float(vals.get("dns", 0) or 0), float(vals.get("total", 0) or 0)  # seconds to resolve, seconds for the whole page
    if code == "000":                                                # no HTTP answer at all
        return "connect_fail" if t_dns > 0 else "dns_fail"           # the name resolved but the connection failed, or the name never resolved
    if code != "200":                                                # the web front answered with an error status
        return "connect_fail"                                        # same label as a failed connection, like lab.classify_user_check
    if t_dns >= lab.SLOW_DNS_S:                                      # page came, but the lookup was slow
        return "dns_slow"                                            # the resolver was late
    return "slow" if t_total >= lab.SLOW_PAGE_S else "ok"            # slow transfer or a normal page


def parse_ping_web(output: str, ticket_pc: str) -> str:              # ok | loss | high_rtt | unreachable
    """Label for ping_web."""
    stats = ping_stats(output)                                       # (sent, received, average RTT)
    if stats is None or stats[1] == 0:                               # no summary, or not one reply came back
        return "unreachable"                                         # nothing answers
    if stats[1] < stats[0]:                                          # some replies are missing
        return "loss"                                                # a lossy path
    return "high_rtt" if stats[2] is not None and stats[2] >= SLOW_RTT_MS else "ok"  # slow round trips, or a normal path


def parse_ping_gateway(output: str, ticket_pc: str) -> str:          # ok | fail
    """Label for ping_gateway."""
    stats = ping_stats(output)                                       # (sent, received, average RTT)
    return "ok" if stats is not None and stats[0] > 0 and stats[1] == stats[0] else "fail"  # the gateway must answer every ping


def parse_route_default(output: str, ticket_pc: str) -> str:         # ok | wrong_gateway | no_default | no_address
    """Label for route_default, against the gateway of the design."""
    if not re.search(r"\b\d+\.\d+\.\d+\.\d+/\d+", output):           # `ip -br addr` shows no IPv4 address on eth0: the lease is gone
        return "no_address"                                          # nothing else can work
    via = re.findall(r"^default via (\S+)", output, re.M)            # gateways of the default routes, best first
    if not via:                                                      # address but no default route
        return "no_default"                                          # the PC cannot leave its subnet
    return "ok" if via[0] == lab.PCS[ticket_pc]["gateway"] else "wrong_gateway"  # must be this PC's gateway in the design


def parse_traceroute(output: str, ticket_pc: str) -> str:            # ok (target reached) | stops_early | unreachable
    """Label for traceroute_web."""
    hops = re.findall(r"^\s*\d+\s+(.*\S)\s*$", output, re.M)         # the text after the hop number on every hop line
    answered = [h for h in hops if not h.startswith("*")]            # hops where some router answered
    if any(h.split()[0] == lab.WEB_IP for h in answered):            # the last hop is the target itself
        return "ok"                                                  # the path is complete
    return "stops_early" if answered else "unreachable"              # some routers answered but not the target, or none did


def parse_mtr(output: str, ticket_pc: str) -> str:                   # ok | loss | unreachable
    """Label for mtr_web."""
    rows = re.findall(r"^\s*\d+\.\|--\s+(\S+)\s+(\d+(?:\.\d+)?)%", output, re.M)  # (address or ???, loss percentage) of every hop row
    if not rows or rows[-1][0] != lab.WEB_IP:                         # no report, or the last row is not the target: no probe reached it
        return "unreachable"                                         # the path is cut (rows of ??? and of a router answering "unreachable")
    return "loss" if any(float(loss) > 0.0 for _, loss in rows) else "ok"  # some probes lost on the way, or every probe answered


def parse_nstat(output: str, ticket_pc: str) -> str:                 # ok | csum_errors | loss_clean | unreachable
    """Label for nstat_pc."""
    counters = {name: int(v) for name, v in re.findall(r"^([A-Z]\w+)\s+(\d+)\s+[\d.]+\s*$", output, re.M)}  # nstat lines: name, delta, rate
    if sum(counters.get(name, 0) for name in CSUM_COUNTERS) > 0:     # corrupted frames reached this PC and failed their checksums
        return "csum_errors"                                         # corruption, not plain loss
    if not all(name in counters for name in CSUM_COUNTERS):          # nstat -z prints every counter asked for, zeros included
        raise Unreadable("nstat_pc: error counters missing")         # without them a clean ping says nothing about corruption
    stats = ping_stats(output)                                       # the burst's own summary
    if stats is None or stats[1] == 0:                               # nothing came back at all
        return "unreachable"                                         # no route
    return "loss_clean" if stats[1] < stats[0] else "ok"             # replies missing without any checksum error, or a clean burst


def parse_ospf_neighbors(output: str, ticket_pc: str) -> str:        # ok | missing
    """Label for ospf_neighbors_path, against lab.OSPF_FULL_NEIGHBOURS."""
    blocks = sections(output)                                        # one block per path router
    for router in lab.path_routers(ticket_pc):                       # every router the PC's traffic crosses
        full = len(re.findall(r"\bFull/", blocks.get(router, "")))   # adjacencies in state Full
        if full < lab.OSPF_FULL_NEIGHBOURS[router]:                  # fewer than the design has
            return "missing"                                         # an adjacency is down on this router
    return "ok"                                                      # every path router has all its adjacencies


def parse_routes(output: str, ticket_pc: str) -> str:                # ok | missing
    """Label for routes_path, against the three subnets of the design."""
    blocks = sections(output)                                        # one block per path router
    for router in lab.path_routers(ticket_pc):                       # every router the PC's traffic crosses
        known = set(re.findall(r"^O[>*]*\s+(\d+\.\d+\.\d+\.\d+/\d+)", blocks.get(router, ""), re.M))  # prefixes learned (or announced) through OSPF
        if not set(DESIGN_PREFIXES) <= known:                        # a user or server subnet is absent from its table
            return "missing"                                         # routes lost on this router
    return "ok"                                                      # all three subnets everywhere


def interface_counters(text: str) -> list[tuple[str, str, list[int]]]:  # (interface, "RX" or "TX", six counters) for every block of `ip -s link`
    """(interface, direction, six counters) for every block of `ip -s link`."""
    found, iface, lines = [], "", text.splitlines()                  # results, current interface, all lines
    for i, line in enumerate(lines):                                 # `ip -s link` prints a header line, then a numbers line, for RX and for TX
        m = re.match(r"^\d+:\s+([^:@\s]+)", line)                   # "143: eth0: <BROADCAST,...>" starts an interface block
        if m:                                                        # a new interface starts here
            iface = m.group(1)                                       # remember whose counters follow
        d = re.match(r"^\s+(RX|TX):", line)                          # the counter header line of one direction
        if d and i + 1 < len(lines):                                 # the numbers are on the next line
            nums = [int(x) for x in re.findall(r"\d+", lines[i + 1])]  # bytes packets errors dropped (missed|carrier) (mcast|collsns)
            if len(nums) == 6:                                       # a well-formed numbers line
                found.append((iface, d.group(1), nums))             # interface, direction, the six counters
    return found                                                     # loopback included; the caller decides what counts


def parse_link_counters(output: str, ticket_pc: str) -> str:         # ok | errors
    """Label for link_counters_path."""
    for iface, direction, n in interface_counters(output):           # every direction of every interface of every path router
        if iface == "lo":                                            # loopback is not a link
            continue                                                 # skip it
        errors = n[2] + n[4] + (n[5] if direction == "TX" else 0)    # errors, plus missed (RX) or carrier and collisions (TX); RX mcast is normal traffic
        if errors > 0 or n[3] >= DROP_NOISE:                         # any error, or more than a stray drop or two
            return "errors"                                          # the counters show trouble
    blocks = sections(output)                                        # one block per path router
    for router in lab.path_routers(ticket_pc):                       # "ok" needs the counters of every router on the path
        if not any(iface != "lo" for iface, _, _ in interface_counters(blocks.get(router, ""))):  # no link counters read for this router
            raise Unreadable(f"link_counters_path: no interface counters for {router}")  # silence is not a healthy link
    return "ok"                                                      # silent counters, as expected on veth links


def parse_tc(output: str, ticket_pc: str) -> str:                    # ok | dns_delay | lb_shaping
    """Label for tc_services."""
    blocks = sections(output)                                        # block for dns_server and block for load_balancer

    def shaped(text: str) -> bool:                                   # does this host carry a root qdisc other than the container default?
        """True when the host carries a qdisc other than the container default."""
        return any(k not in HEALTHY_QDISCS for k in re.findall(r"^qdisc (\S+)", text, re.M))  # netem, tbf, htb ...

    def listed(host: str) -> str:                                    # the host's block, which must show at least one qdisc
        """The host's block; Unreadable when it lists no qdisc at all."""
        if not re.search(r"^qdisc \S+", blocks.get(host, ""), re.M):  # tc always lists the root qdisc of an existing interface
            raise Unreadable(f"tc_services: no qdisc line for {host}")  # nothing listed is not "nothing wrong"
        return blocks[host]                                          # the text to judge

    if shaped(listed("dns_server")):                                 # delay on the resolver host
        return "dns_delay"                                           # DNS answers are held back
    return "lb_shaping" if shaped(listed("load_balancer")) else "ok"  # shaping on the web front, or nothing


def parse_named(output: str, ticket_pc: str) -> str:                 # ok | down
    """Label for named_status."""
    return "ok" if re.search(r"^\d+\s+\S*named\b", output, re.M) else "down"  # pgrep -a prints "PID command line" for a live process


PARSERS = {                                                          # tool name -> its parser, same keys as catalog.TOOL_NAMES
    "dig_name": parse_dig, "dig_server": parse_dig, "resolv_conf": parse_resolv_conf, "curl_web": parse_curl,  # DNS and page from the PC
    "ping_web": parse_ping_web, "ping_gateway": parse_ping_gateway, "route_default": parse_route_default,      # reachability from the PC
    "traceroute_web": parse_traceroute, "mtr_web": parse_mtr, "nstat_pc": parse_nstat,                         # path and counters from the PC
    "ospf_neighbors_path": parse_ospf_neighbors, "routes_path": parse_routes, "link_counters_path": parse_link_counters,  # routers
    "tc_services": parse_tc, "named_status": parse_named,                                                      # service hosts
}


def parse(tool: str, output: str, ticket_pc: str) -> str:            # label in catalog.LABELS[tool]
    """The outcome label of one tool's raw output (the label is in catalog.LABELS[tool]); Unreadable when the text cannot carry one."""
    return PARSERS[tool](output, ticket_pc)                          # KeyError on an unknown tool: fail loudly
