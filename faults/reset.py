"""Bring the lab back to healthy: reverse the injected fault, restart the DHCP relays, wait for the health probe."""

from __future__ import annotations                                   # type hints may name classes defined further down
import re                                                            # read the session id NIKA prints
import subprocess                                                    # NIKA's command line for closing and starting sessions
import time                                                          # polling pauses and durations
from dataclasses import dataclass                                    # plain record for what a reset did
from pathlib import Path                                             # location of the proxy helper next to this file
from contracts import GroundTruth                                    # the record that says what was broken
from faults.sampler import LINK_FAULTS                               # the faults that splice a proxy into a cable
from lab import Lab, ExecFailure, PCS, DNS_IP, OSPF_FULL_NEIGHBOURS, NIKA_BIN, NIKA_HOME  # lab access, its "command did not run" error, and the intended design

NIKA_PROXY = Path(__file__).with_name("nika_proxy.py")               # helper that NIKA's interpreter runs for cable faults
HEALTHY_TIMEOUT_S = 90                                               # how long the lab may take to pass the health probe after the reversal
SWEEP_TIMEOUT_S = 60                                                 # extra wait after a full sweep, used only when the targeted reversal was not enough
POLL_S = 3.0                                                         # pause between two health probes
RESOLV_OK = f"nameserver {DNS_IP}"                                   # the intended /etc/resolv.conf of both PCs (docs/RECON.md)


@dataclass(frozen=True)                                              # frozen: a report cannot change after it is written
class ResetReport:                                                   # what reset_report() returns: the yes/no plus the evidence
    """Outcome of one reset: healthy or not, how long it took, what was reversed, and the last health probe."""

    ok: bool                                                         # every item of the final health probe is True
    seconds: float                                                   # wall-clock time of the whole reset
    actions: tuple[str, ...]                                         # reversals that found something to undo, in order
    probe: dict[str, bool]                                           # the last Lab.probe(): item -> healthy


# ---- one function per reversal; each returns the actions it took (empty when it found nothing to undo) ---------------
def _restart_named(lab: Lab) -> list[str]:                           # dns_service_down
    """Start the resolver if it is not running."""
    if "named" in lab.exec("dns_server", "pgrep -a named || true", timeout=10).output:  # already running
        return []                                                    # nothing to undo
    lab.exec("dns_server", "systemctl restart named; sleep 1; systemctl is-active named", timeout=60)  # same commands as the recon repair
    return ["restart named on dns_server"]                           # what we did


def _restore_resolv(lab: Lab) -> list[str]:                          # host_incorrect_dns, dns_lookup_latency
    """Put the intended resolv.conf back on both PCs and delete NIKA's backup copy."""
    actions = []                                                     # what we changed
    for pc in PCS:                                                   # both PCs: dns_lookup_latency rewrites the file on pc_1 whatever the ticket PC is
        text = lab.exec(pc, "cat /etc/resolv.conf; ls /etc/resolv.conf.nika_bak 2>/dev/null", timeout=10).output  # file and backup marker
        if text.strip().splitlines()[:1] != [RESOLV_OK] or "nika_bak" in text:  # wrong content, or NIKA's backup is lying around
            lab.exec(pc, f"printf '%s\\n' '{RESOLV_OK}' > /etc/resolv.conf; rm -f /etc/resolv.conf.nika_bak", timeout=10)  # restore and tidy
            actions.append(f"restore resolv.conf on {pc}")           # what we did
    return actions                                                   # empty when both PCs were fine


def _clear_qdisc(lab: Lab, host: str) -> list[str]:                  # dns_lookup_latency (dns_server), incast (load_balancer)
    """Delete a non-default root qdisc (netem or tbf) on the host's eth0."""
    shown = lab.exec(host, "tc qdisc show dev eth0", timeout=10).output  # the default is fq_codel
    if "netem" not in shown and "tbf" not in shown:                  # default qdisc: nothing to undo
        return []                                                    # found nothing
    lab.exec(host, "tc qdisc del dev eth0 root", timeout=10)         # back to the default
    return [f"tc qdisc del on {host}"]                               # what we did


def _stop_floods(lab: Lab) -> list[str]:                             # incast_traffic_network_limitation
    """Stop iperf3 on the PCs and the load balancer (NIKA's incast injector may start senders and a receiver)."""
    actions = []                                                     # where something was running
    for host in (*PCS, "load_balancer"):                             # the hosts the NIKA recovery code also cleans
        if lab.exec(host, "pgrep iperf3 >/dev/null && pkill iperf3 && echo killed", timeout=10).output.strip() == "killed":  # something was running
            actions.append(f"pkill iperf3 on {host}")                # what we did
    return actions                                                   # empty when no flood was running


def _remove_proxies(lab: Lab, gt: GroundTruth | None) -> list[str]:  # netem_random_loss, link_packet_corruption, link_capacity_bottleneck
    """Put the original cables back: the one in the ground truth first, then anything else of this lab."""
    if not lab.proxies():                                            # plain cables everywhere
        return []                                                    # nothing to undo
    actions = []                                                     # what we did
    if gt is not None and gt.fault_id in LINK_FAULTS:                # we know which cable
        lab.nika_python(NIKA_PROXY, "remove", gt.host, gt.intf, timeout=300)  # reattach both ends, delete the proxy
        actions.append(f"remove proxy on {gt.host}:{gt.intf}")       # what we did
    if lab.proxies():                                                # unknown cable, or a second proxy
        lab.nika_python(NIKA_PROXY, "remove_all", timeout=600)       # every proxy of this lab
        actions.append("remove_all proxies")                         # what we did
    return actions                                                   # the lab's cables are plain again (the final probe checks it)


def _restore_frr(lab: Lab, routers: tuple[str, ...]) -> list[str]:   # ospf_neighbor_missing
    """On each router whose config has commented-out network lines, restore NIKA's backup and restart FRR."""
    actions = []                                                     # what we did
    for router in routers:                                           # the faulty router, or all of them for a full sweep
        n = lab.exec(router, "grep -c '^[[:space:]]*# network' /etc/frr/frr.conf", timeout=10).output.strip()  # commented-out lines
        if n.isdigit() and int(n) > 0:                               # NIKA's fault is in this router
            lab.exec(router, "cp /etc/frr/frr.conf.bak /etc/frr/frr.conf && service frr restart >/dev/null 2>&1; echo done", timeout=90)  # DESIGN 5
            actions.append(f"restore frr.conf and restart frr on {router}")  # what we did
    return actions                                                   # empty when no router had the fault


def resume_dhclient(lab: Lab) -> list[str]:                          # host_incorrect_gateway (see inject.freeze_dhclient)
    """Resume every PC's DHCP client that is stopped (state T), so the PC leases and routes by itself again."""
    actions = []                                                     # where something was stopped
    for pc in PCS:                                                   # both PCs
        states = lab.exec(pc, "ps -o stat= -C dhclient", timeout=10).output.split()  # S normally, T when stopped
        if any(state.startswith("T") for state in states):           # frozen by inject()
            lab.exec(pc, "pkill -CONT dhclient", timeout=10)         # let it run again
            actions.append(f"resume dhclient on {pc}")               # what we did
    return actions                                                   # empty when no client was stopped


def _restore_gateway(lab: Lab) -> list[str]:                         # host_incorrect_gateway
    """Point each PC's default route back at its designed gateway, if it holds an address and the route is wrong."""
    actions = []                                                     # what we did
    for pc, design in PCS.items():                                   # both PCs
        out = lab.exec(pc, "ip -4 -br addr show dev eth0; echo ---; ip route show default", timeout=10).output  # address and default route
        addr, _, route = out.partition("---")                        # the two answers
        if "." not in addr or f"via {design['gateway']} " in route + " ":  # no address (the DHCP client will fix that) or the route is right
            continue                                                 # nothing to undo here
        lab.exec(pc, f"while ip route del default 2>/dev/null; do :; done; ip route add default via {design['gateway']}", timeout=10)  # replace every default route
        actions.append(f"restore default route on {pc}")             # what we did
    return actions                                                   # empty when both PCs were fine


# ---- the reset ---------------------------------------------------------------------------------------------------------
def _reverse(lab: Lab, gt: GroundTruth | None) -> list[str]:         # all reversals that apply to this ground truth
    """Apply the reversal of the faulty fault (gt) or, when gt is None, every reversal that finds something."""
    fault = gt.fault_id if gt else None                              # None means "any fault"
    actions: list[str] = []                                          # what we did, in order

    def wants(*faults: str) -> bool:                                 # does this reversal apply?
        return fault is None or fault in faults                      # everything for a sweep, else only the faults named

    def run(step, *args) -> None:                                    # run one reversal; a crash must not stop the others, the health probe judges the result
        try:                                                         # a docker or NIKA call can time out
            actions.extend(step(lab, *args))                         # remember what it did
        except Exception as exc:                                     # keep going
            actions.append(f"{step.__name__} raised {exc!r}")        # leave a trace in the report

    if wants(*LINK_FAULTS):                                          # cables first: they change the topology the other reversals rely on
        run(_remove_proxies, gt)                                     # plain cables again
    if wants("ospf_neighbor_missing"):                               # routing configuration
        run(_restore_frr, (gt.host,) if gt else tuple(OSPF_FULL_NEIGHBOURS))  # the faulty router, or all of them
    if wants("dns_service_down"):                                    # the resolver process
        run(_restart_named)                                          # start it
    if wants("host_incorrect_dns", "dns_lookup_latency"):            # the PCs' resolvers
        run(_restore_resolv)                                         # intended resolv.conf
    if wants("dns_lookup_latency"):                                  # delay on the DNS server
        run(_clear_qdisc, "dns_server")                              # default qdisc
    if wants("incast_traffic_network_limitation"):                   # delay and rate cap on the load balancer, plus any senders
        run(_stop_floods)                                            # quiet
        run(_clear_qdisc, "load_balancer")                           # default qdisc
    if wants("host_incorrect_gateway"):                              # the PCs' default routes
        run(resume_dhclient)                                         # first let the DHCP client run again (inject() froze it for this fault)
        run(_restore_gateway)                                        # then the designed gateway
    return actions                                                   # for the report


def ospf_healthy(lab: Lab) -> bool:                                  # the OSPF part of lab.probe(), without the slow user checks
    """Every router has at least its designed number of Full adjacencies (same test as Lab.probe)."""
    for router, want in OSPF_FULL_NEIGHBOURS.items():                # each router of the design
        out = lab.exec(router, "vtysh -c 'show ip ospf neighbor' | grep -c Full", timeout=15).output.strip()  # Full neighbours
        if not (out.isdigit() and int(out) >= want):                 # fewer than designed
            return False                                             # not converged yet
    return True                                                      # all routers have their neighbours


def _quick_ok(lab: Lab) -> bool:                                     # the cheap items of lab.probe()
    """Plain cables, OSPF converged, named and nginx running: what must hold before the slow user checks are worth running."""
    return (not lab.proxies()                                        # no hidden cable proxy left
            and ospf_healthy(lab)                                    # routing converged
            and "named" in lab.exec("dns_server", "pgrep -a named || true", timeout=10).output  # resolver running
            and "nginx" in lab.exec("load_balancer", "pgrep -a nginx || true", timeout=10).output)  # web front running


# The slow user checks run only once the cheap items pass, so the time to heal is measured to a few seconds.
def _wait_healthy(lab: Lab, timeout_s: float) -> tuple[bool, dict[str, bool]]:  # poll the health probe
    """Poll until lab.probe() is all True or `timeout_s` has passed; returns (healthy, last probe).

    A look that could not run (lab.ExecFailure) is neither healthy nor a verdict: polling goes on, and when the last look
    cannot run either the answer is (False, {"lab_exec": False})."""
    deadline = time.monotonic() + timeout_s                          # stop polling here
    while True:                                                      # at least one look
        try:                                                         # a docker exec can fail or hang while the lab recovers
            if _quick_ok(lab):                                       # the cheap items are fine
                probe = lab.probe()                                  # the full probe is the verdict
                if all(probe.values()):                              # everything healthy
                    return True, probe                               # done
        except ExecFailure:                                          # this look could not run
            pass                                                     # not healthy yet; look again until the deadline
        if time.monotonic() > deadline:                              # out of time
            try:                                                     # the last look may fail like the others
                return False, lab.probe()                            # one last full probe, to report what is still broken
            except ExecFailure:                                      # the lab cannot even be asked
                return False, {"lab_exec": False}                    # not healthy; the caller falls back to a fresh session
        time.sleep(POLL_S)                                           # look again shortly


def reset_report(lab: Lab, gt: GroundTruth | None) -> ResetReport:   # reset() with its evidence
    """Reverse the fault, restart the DHCP relays, and wait for the health probe; keeps the details for the logs."""
    start = time.monotonic()                                         # for the duration
    actions = _reverse(lab, gt)                                      # the ground-truth reversal (or a full sweep when gt is None)
    lab.restart_relays()                                             # DESIGN 3.2: a cable splice or an OSPF outage can leave the relays dead
    ok, probe = _wait_healthy(lab, HEALTHY_TIMEOUT_S)                # until every probe item is True
    if not ok and gt is not None:                                    # the targeted reversal was not enough (a leftover from some earlier step)
        actions += _reverse(lab, None)                               # sweep everything that finds something
        lab.restart_relays()                                         # and the relays again
        ok, probe = _wait_healthy(lab, SWEEP_TIMEOUT_S)              # a little longer
    return ResetReport(ok, time.monotonic() - start, tuple(actions), probe)  # the evidence


def reset(lab: Lab, gt: GroundTruth | None) -> bool:                 # public entry point of the package
    """True when the lab is healthy again after reversing `gt` (None: reverse whatever is found)."""
    return reset_report(lab, gt).ok                                  # the yes/no of the report


# ---- a fresh lab -------------------------------------------------------------------------------------------------------
def fresh_session(old_session_id: str | None) -> str:                # last resort when a reset cannot heal the lab
    """Close `old_session_id` (if any), start a new campus_lan, harden it, wait until healthy, return the new session id."""
    if old_session_id:                                               # only the session we were given, never anything else
        subprocess.run([str(NIKA_BIN), "session", "close", "--session_id", old_session_id, "-y"],  # NIKA's own close command
                       capture_output=True, text=True, timeout=600, cwd=NIKA_HOME)  # run from NIKA's checkout
    run = subprocess.run([str(NIKA_BIN), "env", "run", "campus_lan", "-s", "s"],  # the scenario the whole project uses
                         capture_output=True, text=True, timeout=900, cwd=NIKA_HOME)  # takes about a minute
    found = re.search(r"session_id=(\S+)", run.stdout)               # NIKA prints session_id=<id>
    if run.returncode != 0 or not found:                             # the lab did not start
        raise RuntimeError(f"nika env run failed (exit {run.returncode}): {(run.stdout + run.stderr)[-400:]}")  # fail loudly
    lab = Lab(found.group(1))                                        # bind to the new session
    hardened = lab.harden()                                          # DESIGN 3.2: stop DHCP renewals from undoing resolver faults
    if not all(hardened.values()):                                   # the hook is not in place
        raise RuntimeError(f"harden failed on the new session {lab.session_id}: {hardened}")  # fail loudly
    healthy, probe = _wait_healthy(lab, HEALTHY_TIMEOUT_S)           # a fresh lab should pass the probe at once
    if not healthy:                                                  # something is wrong with the new lab itself
        raise RuntimeError(f"new session {lab.session_id} is not healthy: {[k for k, v in probe.items() if not v]}")  # fail loudly
    return lab.session_id                                            # the id every later command uses
