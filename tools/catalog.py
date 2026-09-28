"""The 15 diagnostic tools: vantage point, exact command, label set, traffic and hop counts (docs/DESIGN.md §4)."""

from __future__ import annotations                                   # type hints may name classes defined below
from dataclasses import dataclass                                    # plain record for one catalogue row

import lab                                                           # the intended design: names, addresses, path routers, gateways

DESIGN_PREFIXES = ("10.1.1.0/24", "10.2.1.0/24", "10.200.0.0/24")    # user and server subnets every router must know through OSPF (RECON.md healthy tables)
HOPS_WEB = 4                                                         # routers crossed on the way to the load balancer: dist, core, server-side core, server router
HOPS_DNS = 4                                                         # the DNS server sits on the same server subnet, so the same four routers
HOPS_GATEWAY = 0                                                     # the gateway is on the PC's own subnet: no router is crossed
SLOW_RTT_MS = 50.0                                                   # healthy ping RTT averages 3-6 ms; the incast fault gives 304 ms, so 50 ms separates them
SLOW_DIG_MS = lab.SLOW_DNS_S * 1000.0                                # a dig query slower than this is "slow" (healthy 0-22 ms, latency fault >= 500 ms)
HEALTHY_QDISCS = ("fq_codel", "pfifo_fast", "noqueue", "mq", "fq", "pfifo")  # queueing disciplines a healthy container interface carries
SILENT_EXIT = {"resolv_conf": 0, "route_default": 0, "routes_path": 0, "named_status": 1}  # tools whose command may print nothing as a real answer, and the exit status it then has; any other silence is a failed measurement


@dataclass(frozen=True)                                              # frozen: the catalogue cannot change while a campaign runs
class ToolSpec:
    """One row of the DESIGN section 4 tool table."""
    name: str                                                        # tool name, the key used everywhere (ToolResult.tool, runs.jsonl)
    vantage: str                                                     # "pc" (ticket PC) | "path" (routers of its path) | "svc" (DNS server and load balancer) | "dns_server"
    command: str                                                     # shell command; {web_name} {web_ip} {dns_ip} {gateway} are filled from lab.py
    labels: tuple[str, ...]                                          # every label the parser can return, "ok" first
    sends_traffic: bool                                              # True when the command puts packets on the network (priced as user impact)
    hops: int                                                        # routers those packets cross (0 for local inspections)
    timeout_s: float                                                 # docker exec budget, above the command's own internal timeouts
    separates: str                                                   # one line: what this test tells apart (README table)


# The curl command prints an inet_ok marker first, like lab.Lab.user_check, so that a lost DHCP lease is told apart from a dead resolver.
_CURL = ("ip -4 -br addr show dev eth0 | grep -q '\\.' && echo inet_ok; "   # first the address marker, like lab.Lab.user_check
         "curl -s -o /dev/null -w 'code=%{{http_code}} dns=%{{time_namelookup}} conn=%{{time_connect}} total=%{{time_total}}\\n' "  # curl's -w fields: status code and the phase timings
         "--max-time 15 http://{web_name}/")                         # code and the three phase timings, page abandoned after 15 s
_NSTAT = ("nstat -n; ping -c 20 -i 0.1 -W 1 {web_ip} 2>&1 | tail -2; "  # reset the nstat history, then a 20-packet ping burst
          "nstat -z IpInHdrErrors IcmpInErrors IcmpInCsumErrors TcpInCsumErrors UdpInCsumErrors TcpRetransSegs")  # reset history, 20 pings, then the error counters

SPECS: tuple[ToolSpec, ...] = (                                      # the 15 tools, in the order of the DESIGN §4 table
    ToolSpec("dig_name", "pc", "dig +tries=1 +time=3 {web_name}",     # ask the PC's own resolver, one try, 3 s
             ("ok", "slow", "timeout", "refused", "unreachable", "other"),  # labels
             True, HOPS_DNS, 15,                                      # sends packets, routers crossed, docker exec budget in seconds
             "resolver dead (refused) / unreachable (timeout) / slow, as the PC's resolv.conf sees it"), # what the test tells apart
    ToolSpec("dig_server", "pc", "dig +tries=1 +time=3 @{dns_ip} {web_name}",  # ask the intended DNS server directly
             ("ok", "slow", "timeout", "refused", "unreachable", "other"),  # labels
             True, HOPS_DNS, 15,                                      # sends packets, routers crossed, docker exec budget in seconds
             "client configuration (dig_name fails, dig_server ok) versus the server itself"), # what the test tells apart
    ToolSpec("resolv_conf", "pc", "cat /etc/resolv.conf",             # the file the PC's resolver reads
             ("ok", "wrong_server", "empty"),                         # labels
             False, 0, 15,                                            # local inspection: no packets, no routers
             "a resolver address that is not the design's DNS server"), # what the test tells apart
    ToolSpec("curl_web", "pc", _CURL,                                 # fetch the page with timings, as a user would
             ("ok", "no_address", "dns_fail", "connect_fail", "dns_slow", "slow"),  # the labels of lab.UserCheck
             True, HOPS_DNS, 25,                                      # sends packets (DNS query, TCP, HTTP), four routers, 25 s budget
             "slow lookup, slow connect, slow transfer, or no page at all"), # what the test tells apart
    ToolSpec("ping_web", "pc", "ping -c 20 -i 0.1 -W 1 {web_ip}",     # 20 pings, 0.1 s apart, 1 s wait for each reply
             ("ok", "loss", "high_rtt", "unreachable"),               # labels
             True, HOPS_WEB, 20,                                      # sends packets, four routers, 20 s budget
             "loss, high round-trip time (304 ms under incast), no route"), # what the test tells apart
    ToolSpec("ping_gateway", "pc", "ping -c 3 -W 1 {gateway}",        # 3 pings to the gateway the design gives this PC
             ("ok", "fail"),                                          # labels
             True, HOPS_GATEWAY, 15,                                  # sends packets, but no router is crossed
             "gateway alive while the PC's default route points elsewhere, or PC without address"), # what the test tells apart
    ToolSpec("route_default", "pc", "ip route show default; ip -4 -br addr show dev eth0",  # default route and address
             ("ok", "wrong_gateway", "no_default", "no_address"),     # labels
             False, 0, 15,                                            # local inspection
             "default route not via the design's gateway; lost DHCP lease"), # what the test tells apart
    ToolSpec("traceroute_web", "pc", "traceroute -n -w 1 -q 1 -m 8 {web_ip}",  # one probe per hop, 1 s wait, 8 hops at most
             ("ok", "stops_early", "unreachable"),                    # labels ("ok" = the target answered, i.e. the path is complete)
             True, HOPS_WEB, 20,                                      # sends packets, four routers, 20 s budget
             "where the path stops"),                                  # what the test tells apart
    ToolSpec("mtr_web", "pc", "mtr -n -r -c 20 -i 0.2 {web_ip}",      # 20 probes per hop, 0.2 s apart, one report
             ("ok", "loss", "unreachable"),                           # labels
             True, HOPS_WEB, 40,                                      # sends packets, four routers, 40 s budget (about 9 s when it runs normally)
             "from which hop loss starts"),                            # what the test tells apart
    ToolSpec("nstat_pc", "pc", _NSTAT,                                # error counters around a short ping burst
             ("ok", "csum_errors", "loss_clean", "unreachable"),      # labels
             True, HOPS_WEB, 25,                                      # sends packets, four routers, 25 s budget
             "corruption (checksum errors arrive) versus plain loss (nothing arrives)"), # what the test tells apart
    ToolSpec("ospf_neighbors_path", "path", "vtysh -c 'show ip ospf neighbor'",  # OSPF adjacencies of each path router
             ("ok", "missing"),                                       # labels
             False, 0, 15,                                            # local inspection on each router
             "an adjacency missing against the design"),               # what the test tells apart
    ToolSpec("routes_path", "path", "vtysh -c 'show ip route ospf'",  # OSPF routes of each path router
             ("ok", "missing"),                                       # labels
             False, 0, 15,                                            # local inspection on each router
             "routes to the user or server subnets missing"),          # what the test tells apart
    ToolSpec("link_counters_path", "path", "ip -s link",              # interface counters of each path router
             ("ok", "errors"),                                        # labels
             False, 0, 15,                                            # local inspection on each router
             "interface errors and drops (expected silent on veth links: a realistic low-value check)"), # what the test tells apart
    ToolSpec("tc_services", "svc", "tc -s qdisc show dev eth0",       # queueing discipline of the two service hosts
             ("ok", "dns_delay", "lb_shaping"),                       # labels
             False, 0, 15,                                            # local inspection on each service host
             "delay or shaping on the DNS server or the load balancer"), # what the test tells apart
    ToolSpec("named_status", "dns_server", "pgrep -a named",          # is the BIND process alive?
             ("ok", "down"),                                          # labels
             False, 0, 15,                                            # local inspection
             "resolver process dead"),                                 # what the test tells apart
)                                                                    # end of the catalogue

TOOL_NAMES: tuple[str, ...] = tuple(s.name for s in SPECS)           # frozen order, DESIGN §4 table
LABELS: dict[str, tuple[str, ...]] = {s.name: s.labels for s in SPECS}  # tool -> its possible labels, "ok" first
BY_NAME: dict[str, ToolSpec] = {s.name: s for s in SPECS}            # tool -> its catalogue row


def vantage_hosts(tool: str, ticket_pc: str) -> list[str]:           # lab hosts the tool runs on, in the order they are run
    """The lab hosts a tool runs on for this ticket PC, in the order they are run."""
    v = BY_NAME[tool].vantage                                        # KeyError on a misspelt tool name: fail loudly
    if v == "pc":                                                    # a test the ticket PC runs about itself
        return [ticket_pc]                                           # just the ticket PC
    if v == "path":                                                  # every router the PC's traffic crosses
        return lab.path_routers(ticket_pc)                           # dist router, core, server-side core, server router
    if v == "svc":                                                   # the two service hosts users depend on
        return ["dns_server", "load_balancer"]                       # the resolver host, then the web front
    return ["dns_server"]                                            # vantage "dns_server": the resolver host only


def command_for(tool: str, ticket_pc: str) -> str:                   # the exact shell command, with this PC's design values filled in
    """The exact shell command of a tool, with this PC's design values filled in."""
    return BY_NAME[tool].command.format(web_name=lab.WEB_NAME, web_ip=lab.WEB_IP,  # service name and address from the design
                                        dns_ip=lab.DNS_IP, gateway=lab.PCS[ticket_pc]["gateway"])  # resolver and this PC's intended gateway
