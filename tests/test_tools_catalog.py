"""Catalogue: the 15 tools of DESIGN section 4, in order, with bounded commands and consistent label sets."""
import re                                                            # look for unfilled placeholders

import lab                                                           # the intended design
from tools import catalog, parsers                                   # modules under test

DESIGN_ORDER = ("dig_name", "dig_server", "resolv_conf", "curl_web", "ping_web", "ping_gateway", "route_default",  # DESIGN section 4 table, top to bottom
                "traceroute_web", "mtr_web", "nstat_pc", "ospf_neighbors_path", "routes_path", "link_counters_path",  # second half of the DESIGN section 4 table
                "tc_services", "named_status")                        # service tools


def test_fifteen_tools_in_design_order():                            # frozen names and order
    assert catalog.TOOL_NAMES == DESIGN_ORDER                         # same names, same order as the DESIGN table
    assert len(set(catalog.TOOL_NAMES)) == 15                         # no duplicate names


def test_labels_ok_first_and_unique():                                # abnormal = label != "ok", so "ok" must exist and lead
    for tool, labels in catalog.LABELS.items():                       # every tool
        assert labels[0] == "ok" and len(set(labels)) == len(labels), tool  # ok leads, no label twice
        assert 2 <= len(labels) <= 6                                 # small sets keep the decision term of reading effort low


def test_curl_labels_are_the_user_check_labels():                    # curl_web shares its label set with lab.UserCheck
    assert set(catalog.LABELS["curl_web"]) == {"ok", "no_address", "dns_fail", "connect_fail", "dns_slow", "slow"}  # the lab.UserCheck label set


def test_every_tool_has_a_parser():                                  # parse() must cover the catalogue exactly
    assert set(parsers.PARSERS) == set(catalog.TOOL_NAMES)            # one parser per tool, no extra


def test_vantage_hosts():                                            # PC tools on the ticket PC, path tools on its routers, service tools on the servers
    for pc in lab.PCS:                                                # both user PCs
        assert catalog.vantage_hosts("dig_name", pc) == [pc]          # PC tools run on the ticket PC
        assert catalog.vantage_hosts("ospf_neighbors_path", pc) == lab.path_routers(pc)  # path tools run on the PC's four routers
        assert catalog.vantage_hosts("link_counters_path", pc) == lab.path_routers(pc)  # link counters too
        assert catalog.vantage_hosts("tc_services", pc) == ["dns_server", "load_balancer"]  # service tools run on the DNS server then the load balancer
        assert catalog.vantage_hosts("named_status", pc) == ["dns_server"]  # named_status only needs the DNS server
    assert catalog.vantage_hosts("ping_web", "pc_2_1_1_1") == ["pc_2_1_1_1"]  # the other PC


def test_commands_are_filled_in_and_bounded():                       # no placeholder left; every network command has its own timeout
    for pc in lab.PCS:                                                # both ticket PCs
        for tool in catalog.TOOL_NAMES:                               # every tool
            cmd = catalog.command_for(tool, pc)                       # the command as it will be run
            assert not re.search(r"(?<!%)\{[a-z_]+\}", cmd), (tool, cmd)  # curl's %{...} fields are fine, our {placeholders} must be gone
    c = lambda t: catalog.command_for(t, "pc_1_1_1_1")                # shorthand: the command for pc_1
    assert c("dig_name") == "dig +tries=1 +time=3 web99.local"        # name lookup through the PC's own resolver
    assert c("dig_server") == "dig +tries=1 +time=3 @10.200.0.2 web99.local"  # the same lookup asked of the design's DNS server
    assert "--max-time 15" in c("curl_web") and "%{http_code}" in c("curl_web") and "inet_ok" in c("curl_web")  # curl keeps its own timeout, its -w fields and the address marker
    assert c("ping_web") == "ping -c 20 -i 0.1 -W 1 10.200.0.7"       # 20 pings, 0.1 s apart, 1 s wait
    assert c("ping_gateway") == "ping -c 3 -W 1 10.1.1.1"             # 3 pings to pc_1's gateway
    assert catalog.command_for("ping_gateway", "pc_2_1_1_1") == "ping -c 3 -W 1 10.2.1.1"  # the intended gateway of that PC
    assert c("traceroute_web") == "traceroute -n -w 1 -q 1 -m 8 10.200.0.7"  # one probe per hop, 8 hops at most
    assert c("mtr_web") == "mtr -n -r -c 20 -i 0.2 10.200.0.7"        # 20 probes per hop
    assert c("nstat_pc").startswith("nstat -n; ping -c 20 -i 0.1 -W 1 10.200.0.7") and "nstat -z" in c("nstat_pc")  # one exec: reset, burst, read
    assert c("ospf_neighbors_path") == "vtysh -c 'show ip ospf neighbor'" and c("routes_path") == "vtysh -c 'show ip route ospf'"  # OSPF adjacencies and OSPF routes through vtysh
    assert (c("link_counters_path"), c("tc_services"), c("named_status"), c("resolv_conf")) == (  # the local inspections
        "ip -s link", "tc -s qdisc show dev eth0", "pgrep -a named", "cat /etc/resolv.conf")  # exactly the commands of the DESIGN table


def test_traffic_and_hops_follow_the_design():                       # DESIGN 6.4: bytes x hops; local inspections send nothing
    for tool in ("resolv_conf", "route_default", "ospf_neighbors_path", "routes_path", "link_counters_path", "tc_services", "named_status"):  # tools that only read local state
        assert catalog.BY_NAME[tool].sends_traffic is False and catalog.BY_NAME[tool].hops == 0, tool  # no packets sent, no router crossed
    for tool in ("dig_name", "dig_server", "curl_web", "ping_web", "traceroute_web", "mtr_web", "nstat_pc"):  # tools that put packets on the network
        assert catalog.BY_NAME[tool].sends_traffic is True and catalog.BY_NAME[tool].hops == 4, tool  # four routers on the way to the servers
    assert catalog.BY_NAME["ping_gateway"].sends_traffic is True and catalog.BY_NAME["ping_gateway"].hops == 0  # on-link: no router crossed


def test_exec_budgets_exceed_internal_timeouts():                    # the docker exec must outlast the command's own limits
    assert catalog.BY_NAME["curl_web"].timeout_s > 15 + 1            # curl --max-time 15 plus the address check
    assert catalog.BY_NAME["mtr_web"].timeout_s >= 20                # 20 cycles of 0.2 s plus mtr's grace period
    assert all(s.timeout_s >= 15 for s in catalog.SPECS)              # no budget shorter than the slowest healthy command
