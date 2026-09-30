"""The nine repairs of docs/DESIGN.md section 5: each moves the network toward its intended design (lab.py) and reports what it did."""

from __future__ import annotations                                                          # type hints may name classes defined below
import subprocess                                                                           # the NIKA helper call can time out
import time                                                                                 # wall-clock timing and the pauses of the settling loop
from dataclasses import dataclass                                                           # plain records
from pathlib import Path                                                                    # location of the helper that runs in NIKA's interpreter
from typing import Callable                                                                 # type of the nine repair functions

from contracts import MUST_FAULTS, RepairResult                                             # the nine fault ids and the record a repair returns
from lab import DNS_IP, OSPF_FULL_NEIGHBOURS, PATH_LINKS, PCS, Lab, UserCheck, path_routers  # intended design, lab handle, user-check record
from repair.verify import new_failures                                                      # probe comparison: healthy before, broken after

REPAIR_NAMES = tuple(f"repair_{fault}" for fault in MUST_FAULTS)                            # "repair_<fault_id>" for each Must fault, in contracts order
HELPER = Path(__file__).resolve().with_name("proxy_helper.py")                                        # script that finds and removes NIKA's cable proxies
DEFAULT_QDISCS = ("fq_codel", "noqueue", "pfifo_fast", "mq")                                # root queues the kernel installs by itself: not faults
SETTLE_CAP_S = 60.0                                                                         # measure mode gives up after this many seconds
SETTLE_POLL_S = 2.0                                                                         # pause between two user checks in measure mode
RESTORE_FRR = (                                                                             # shell command: put the OSPF network lines back, restart FRR
    "if [ -f /etc/frr/frr.conf.bak ] && ! grep -q '^[[:space:]]*# network' /etc/frr/frr.conf.bak; "  # a clean saved copy exists
    "then cp /etc/frr/frr.conf.bak /etc/frr/frr.conf; "                                     # restore the file NIKA saved before it commented the lines
    "else sed -i -E 's|^([[:space:]]*)# network([[:space:]])|\\1network\\2|' /etc/frr/frr.conf; fi; "  # no clean copy: uncomment in place
    "service frr restart"                                                                   # FRR reads the file again and re-forms its adjacencies
)


@dataclass(frozen=True)                                                                     # what the commands of one repair did, before settling and verification
class Act:                                                                                  # plain record: what the commands of one repair did
    hosts: tuple[str, ...]                                                                  # hosts whose state the repair changed
    changed: bool                                                                           # False when the network already matched the design
    command_ok: bool                                                                        # every changing command exited with status 0


@dataclass(frozen=True)                                                                     # a repair plus the extra numbers the repair matrix records
class RepairRun:                                                                            # plain record: a repair result plus the extras the matrix writes
    result: RepairResult                                                                    # the record that agents and the cost model use
    verify_seconds: float                                                                   # duration of the final user check
    before: dict[str, bool]                                                                 # health probe taken just before the repair
    after: dict[str, bool]                                                                  # health probe taken after settling


# ---- parsers of command output (pure functions, tested on real outputs) --------------------------
def root_qdisc(tc_output: str) -> str:                                                      # kind of the root queue in `tc qdisc show dev X` output
    """Kind of the root qdisc ("netem", "tbf", "fq_codel"...) printed by `tc qdisc show dev X`; "" when none is printed."""
    for line in tc_output.splitlines():                                                     # one queue per line
        words = line.split()                                                                # e.g. ["qdisc", "netem", "8001:", "root", "refcnt", "2", ...]
        if len(words) > 2 and words[0] == "qdisc" and "root" in words:                      # the line that describes the root of the interface
            return words[1]                                                                 # its kind
    return ""                                                                               # no root queue in the output


def has_fault_qdisc(tc_output: str) -> bool:                                                # is the root queue something the kernel does not install by itself?
    """True when the root qdisc is not one of DEFAULT_QDISCS (netem, tbf and the like are what the fault injectors add)."""
    kind = root_qdisc(tc_output)                                                            # kind of the root queue
    return kind != "" and kind not in DEFAULT_QDISCS                                        # a missing queue is not a fault; fq_codel is normal


def default_gateways(route_output: str) -> list[str]:                                       # next hops of the default routes in `ip route show default` output
    """Next hop of every default route, in the order printed."""
    gateways = []                                                                           # one entry per default route
    for line in route_output.splitlines():                                                  # one route per line
        words = line.split()                                                                # e.g. ["default", "via", "10.1.1.254", "dev", "eth0"]
        if words[:1] == ["default"] and "via" in words[:-1]:                                # a default route that has a next hop
            gateways.append(words[words.index("via") + 1])                                  # the word after "via"
    return gateways                                                                         # empty list: no default route


def nameservers(resolv_text: str) -> list[str]:                                             # resolver addresses of a resolv.conf
    """Addresses on the `nameserver` lines of a resolv.conf, in file order."""
    rows = [line.split() for line in resolv_text.splitlines()]                              # each line cut into words
    return [row[1] for row in rows if len(row) > 1 and row[0] == "nameserver"]              # the word after the keyword


def last_int(text: str) -> int:                                                             # the number a `grep -c` printed on its last line
    """Integer on the last line of `text`; 0 when the output is empty or not a number (command failed)."""
    lines = text.strip().splitlines()                                                       # output lines without the blank ends
    return int(lines[-1]) if lines and lines[-1].strip().isdigit() else 0                   # error messages before the count are ignored


# ---- the nine repairs ----------------------------------------------------------------------------
def clear_root_qdisc(lab: Lab, host: str, intf: str = "eth0") -> Act:                       # remove a netem/tbf queue the kernel did not install
    shown = lab.exec(host, f"tc qdisc show dev {intf}")                                     # what queue the interface has now
    if not has_fault_qdisc(shown.output):                                                   # root queue is the default: nothing to remove
        return Act((), False, shown.exit_code == 0)                                         # a no-op, ok when the look itself worked
    gone = lab.exec(host, f"tc qdisc del dev {intf} root")                                  # the kernel puts its default queue back
    return Act((host,), True, gone.exit_code == 0)                                          # changed one host


def repair_dns_service_down(lab: Lab, pc: str) -> Act:                                      # restart named on dns_server; always acts
    r = lab.exec("dns_server", "systemctl restart named && systemctl is-active named", timeout=60)  # stop, start, then ask whether it runs
    return Act(("dns_server",), True, r.exit_code == 0)                                     # a restart changes the process even when named was healthy


def repair_host_incorrect_dns(lab: Lab, pc: str) -> Act:                                    # put the intended resolver back on the ticket PC
    have = lab.exec(pc, "cat /etc/resolv.conf")                                             # what the PC uses now
    if nameservers(have.output) == [DNS_IP]:                                                # already the intended resolver
        return Act((), False, have.exit_code == 0)                                          # nothing to change
    fix = lab.exec(pc, f"printf 'nameserver {DNS_IP}\\n' > /etc/resolv.conf")               # write the intended file
    return Act((pc,), True, fix.exit_code == 0)                                             # changed the ticket PC


def repair_dns_lookup_latency(lab: Lab, pc: str) -> Act:                                    # remove the added delay on the DNS server's interface
    return clear_root_qdisc(lab, "dns_server")                                              # netem on eth0 is the fault; the default queue is the design


def repair_host_incorrect_gateway(lab: Lab, pc: str) -> Act:                                # put the intended default route back on the ticket PC
    want = PCS[pc]["gateway"]                                                               # the gateway the design gives this PC
    have = lab.exec(pc, "ip route show default")                                            # the default routes the PC has now
    if default_gateways(have.output) == [want]:                                             # exactly the intended one
        return Act((), False, have.exit_code == 0)                                          # nothing to change
    fix = lab.exec(pc, f"while ip route del default 2>/dev/null; do :; done; ip route add default via {want} dev eth0")  # drop all, add the right one
    return Act((pc,), True, fix.exit_code == 0)                                             # changed the ticket PC


def repair_incast_traffic_network_limitation(lab: Lab, pc: str) -> Act:                     # stop flood senders, remove the queue added on the load balancer
    hosts, ok = [], True                                                                    # hosts changed, all commands fine so far
    for host in (*PCS, "load_balancer"):                                                    # the senders (user PCs) and the target
        r = lab.exec(host, "n=$(pgrep -x iperf3 | wc -l); pkill -x iperf3; echo $n; true")  # count the flood processes, kill them (-x: name match, never the shell)
        if last_int(r.output) > 0:                                                          # at least one iperf3 was running here
            hosts.append(host)                                                              # this host changed
        ok = ok and r.exit_code == 0                                                        # the command itself worked
    queue = clear_root_qdisc(lab, "load_balancer")                                          # netem + tbf on the target's egress
    return Act(tuple(dict.fromkeys((*hosts, *queue.hosts))), bool(hosts) or queue.changed, ok and queue.command_ok)  # each host once; changed when either part did something


def restart_frr(lab: Lab, router: str) -> Act:                                              # restart FRR on one router; always acts
    r = lab.exec(router, "service frr restart", timeout=60)                                 # FRR stops and starts again, adjacencies re-form
    return Act((router,), True, r.exit_code == 0)                                           # a restart drops the router's adjacencies for a while


def repair_ospf_neighbor_missing(lab: Lab, pc: str) -> Act:                                 # restore lost OSPF network lines, else restart FRR where adjacencies lag
    routers = path_routers(pc)                                                              # the PC's gateway, its core, the server-side core, the server gateway
    for router in routers:                                                                  # first: a configuration that lost its `network` lines
        n = lab.exec(router, "grep -c '^[[:space:]]*# network' /etc/frr/frr.conf; true")    # how many lines are commented out
        if last_int(n.output) > 0:                                                          # this router lost them
            r = lab.exec(router, RESTORE_FRR, timeout=60)                                   # put them back and restart FRR
            return Act((router,), True, r.exit_code == 0)                                   # changed this router
    full = {r: last_int(lab.exec(r, "vtysh -c 'show ip ospf neighbor' | grep -c Full; true").output) for r in routers}  # Full adjacencies now
    behind = {r: full[r] / OSPF_FULL_NEIGHBOURS[r] for r in routers if full[r] < OSPF_FULL_NEIGHBOURS[r]}  # share of the design count, short routers only
    target = min(behind, key=behind.get) if behind else PCS[pc]["dist"]                     # lowest share first (path order breaks ties); else the PC's gateway router
    return restart_frr(lab, target)                                                         # always acts


def wait_adjacencies(lab: Lab, routers: tuple[str, ...]) -> None:                           # return when the routers have their designed Full neighbours again
    """After a cable is reattached OSPF needs about 45 s to re-form; NIKA's own wait for this only looks for BGP, so it is done here."""
    start = time.perf_counter()                                                             # the wait is part of the repair's time
    while True:                                                                             # poll until the design count is back or the cap is used up
        full = {r: last_int(lab.exec(r, "vtysh -c 'show ip ospf neighbor' | grep -c Full; true").output) for r in routers}  # Full neighbours now
        if all(full[r] >= OSPF_FULL_NEIGHBOURS[r] for r in routers):                        # every router has its designed adjacencies
            return                                                                          # the link is fully back
        if time.perf_counter() - start >= SETTLE_CAP_S:                                     # give up; the probe after settling will show what is still broken
            return                                                                          # leave the rest to the new-failure check
        time.sleep(SETTLE_POLL_S)                                                           # pause, then count again


def replace_faulty_cable(lab: Lab, pc: str) -> Act:                                         # loss, corruption and bottleneck share one repair: replace the faulty cable
    links = [f"{host}:{intf}" for host, intf in PATH_LINKS[pc]]                             # the three links of the PC's path, nearest the PC first
    try:                                                                                    # the NIKA helper may hang or be killed
        done = lab.nika_python(HELPER, "remove_first", *links, timeout=300)                 # one NIKA process looks at each link in order, removes the first proxy
    except subprocess.TimeoutExpired:                                                       # no answer in five minutes
        return Act((), False, False)                                                        # unknown state: report a failed command
    words = (done.stdout.strip().splitlines() or [""])[-1].split()                          # last line the helper printed, as words
    ok = done.returncode == 0 and bool(words)                                               # the helper ran to the end and said something
    if words[:1] == ["removed"]:                                                            # "removed <host>:<intf> <router> <router>"
        routers = tuple(words[2:4])                                                         # the two routers the replaced cable joined
        wait_adjacencies(lab, routers)                                                      # the repair is complete when their OSPF adjacencies are back
        return Act(routers, True, ok)                                                       # changed both ends of the cable
    return Act((), False, ok)                                                               # "none": every link was a plain cable


REPAIRS: dict[str, Callable[[Lab, str], Act]] = {                                           # fault id -> the function that applies its repair
    "dns_service_down": repair_dns_service_down,                                            # restart named
    "host_incorrect_dns": repair_host_incorrect_dns,                                        # rewrite resolv.conf
    "dns_lookup_latency": repair_dns_lookup_latency,                                        # remove netem from the DNS server
    "netem_random_loss": replace_faulty_cable,                                              # remove the cable proxy
    "link_packet_corruption": replace_faulty_cable,                                         # same procedure
    "ospf_neighbor_missing": repair_ospf_neighbor_missing,                                  # restore network lines, restart FRR
    "host_incorrect_gateway": repair_host_incorrect_gateway,                                # restore the default route
    "link_capacity_bottleneck": replace_faulty_cable,                                       # same procedure
    "incast_traffic_network_limitation": repair_incast_traffic_network_limitation,          # stop senders, remove queues
}


# ---- settling, verification, bookkeeping ---------------------------------------------------------
def settle(lab: Lab, pc: str, settle_s: float | None) -> tuple[float, UserCheck]:           # wait for the service, then take the verifying check
    """Measure mode (settle_s None): poll until ok or SETTLE_CAP_S. Fixed mode: sleep settle_s, check once."""
    if settle_s is not None:                                                                # fixed mode: the agent's settling time T_settle
        time.sleep(settle_s)                                                                # wait as long as told
        return float(settle_s), lab.user_check(pc)                                          # one check decides
    start = time.perf_counter()                                                             # measure mode: the clock starts when the repair ends
    while True:                                                                             # poll until ok or until the cap
        waited = time.perf_counter() - start                                                # time waited before this check starts
        check = lab.user_check(pc)                                                          # the user's view right now
        if check.ok:                                                                        # service is back
            return min(waited, SETTLE_CAP_S), check                                         # settling time = wait before the check that passed
        if time.perf_counter() - start >= SETTLE_CAP_S:                                     # the cap is used up
            return SETTLE_CAP_S, check                                                      # give up; service_up will be False
        time.sleep(SETTLE_POLL_S)                                                           # pause, then look again


def run_repair(lab: Lab, fault_id: str, ticket_pc: str, settle_s: float | None = None) -> RepairRun:  # apply one repair; also return what the matrix records
    """Probe, apply repair_<fault_id>, settle and verify, probe again; repair() returns only the RepairResult part."""
    if fault_id not in REPAIRS:                                                             # only the nine Must faults have a repair
        raise ValueError(f"no repair for {fault_id!r}; choose one of {MUST_FAULTS}")        # fail loudly
    if ticket_pc not in PCS:                                                                # the ticket PC must be one of the two user PCs
        raise ValueError(f"unknown ticket PC {ticket_pc!r}")                                # fail loudly
    before = lab.probe()                                                                    # health of everything, just before the repair
    start = time.perf_counter()                                                             # the repair clock starts: localisation is part of the repair
    act = REPAIRS[fault_id](lab, ticket_pc)                                                 # inspect and change
    seconds = time.perf_counter() - start                                                   # wall-clock time of the repair itself
    settled, check = settle(lab, ticket_pc, settle_s)                                       # wait for the service and verify from the ticket PC
    after = lab.probe()                                                                     # health of everything, after settling
    result = RepairResult(                                                                  # the record of this attempt
        action=f"repair_{fault_id}", host=",".join(act.hosts), seconds=seconds,             # which repair, where it changed things, how long it took
        command_ok=act.command_ok, changed=act.changed,                                     # commands fine; something was actually changed
        settle_seconds=settled, service_up=check.ok,                                        # waiting time before verification; verification passed
        new_failures=new_failures(before, after), undo=())                                  # items broken by the repair; no rollback (DESIGN section 5)
    return RepairRun(result, check.seconds, before, after)                                  # plus the numbers only the matrix needs


def repair(lab: Lab, fault_id: str, ticket_pc: str, settle_s: float | None = None) -> RepairResult:  # public entry point (docs interfaces)
    """Apply repair_<fault_id> on the network, settle (measure mode when settle_s is None) and verify from the ticket PC."""
    return run_repair(lab, fault_id, ticket_pc, settle_s).result                            # the record without the matrix-only extras
