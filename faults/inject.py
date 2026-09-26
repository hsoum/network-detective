"""Inject one incident into a running lab, confirm it took hold, and read what the user sees."""

from __future__ import annotations                                   # type hints may name classes defined further down
import re                                                            # read numbers out of `tc qdisc show` lines
import time                                                          # wall-clock stamps and polling pauses
from pathlib import Path                                             # location of the proxy helper next to this file
from contracts import GroundTruth                                    # the record inject() returns
from lab import Lab, UserCheck, ExecFailure, PCS, DNS_IP, OSPF_FULL_NEIGHBOURS  # lab access, its "command did not run" error, and the intended design
from faults.sampler import InstanceSpec, LINK_FAULTS                 # the incident to inject, and the faults that splice a proxy into a cable
from faults.reset import reset, ospf_healthy, resume_dhclient        # cleanup after a failed injection; the OSPF half of the health probe; the undo of freeze_dhclient

NIKA_PROXY = Path(__file__).with_name("nika_proxy.py")               # helper that NIKA's interpreter runs for cable faults
FAKE_DNS_IP = "192.0.2.1"                                            # NIKA's default wrong resolver (an unused documentation address)
EFFECTIVE_TIMEOUT_S = 90                                             # how long a fault may take to become effective after the injection command returns
POLL_S = 3.0                                                         # pause between two looks at the lab while waiting
PRE_LOOKS = 3                                                        # health probes before an injection is refused as "lab not healthy"
PRE_GAP_S = 5.0                                                      # seconds between those probes


class InjectError(RuntimeError):                                     # raised for every way an injection can fail
    """The fault could not be injected, or did not take hold; the lab has been cleaned up (best effort)."""


# ---- reading `tc qdisc show` lines (formats seen in docs/RECON.md and on the live lab) -----------------------------
def tc_delay_ms(text: str) -> float | None:                          # "delay 1s" -> 1000.0, "delay 300ms" -> 300.0
    """Delay of a netem qdisc in milliseconds, None when the text has no delay."""
    m = re.search(r"\bdelay (\d+(?:\.\d+)?)(us|ms|s)\b", text)       # number and unit as tc prints them
    return float(m.group(1)) * {"us": 0.001, "ms": 1.0, "s": 1000.0}[m.group(2)] if m else None  # converted to ms


def tc_percent(text: str, word: str) -> float | None:                # "loss 20%" -> 20.0 for word="loss"
    """Percentage that follows `word` (loss, corrupt) in a netem qdisc, None when absent."""
    m = re.search(rf"\b{word} (\d+(?:\.\d+)?)%", text)               # e.g. "loss 20%"
    return float(m.group(1)) if m else None                          # the number


def tc_rate_kbit(text: str) -> float | None:                         # "rate 400Kbit" -> 400.0
    """Rate of a tbf qdisc in kbit/s, None when absent."""
    m = re.search(r"\brate (\d+(?:\.\d+)?)([KMG]?)bit\b", text)      # tc prints K, M or G in front of "bit"
    return float(m.group(1)) * {"": 0.001, "K": 1.0, "M": 1000.0, "G": 1e6}[m.group(2)] if m else None  # converted to kbit


# ---- is the fault really there? (one small check per fault) -------------------------------------------------------
def _sh(lab: Lab, host: str, command: str) -> str:                   # run a command in a lab host and keep only its output
    """Output of one command on one host."""
    return lab.exec(host, command, timeout=30).output                # lab.exec times the call; we need the text


def _check_named_dead(lab: Lab, spec: InstanceSpec) -> bool:         # dns_service_down
    """The resolver process is gone."""
    out = _sh(lab, "dns_server", "pgrep -a named || echo NONE")      # pgrep prints nothing when it finds nothing, so the echo prints NONE
    return "NONE" in out and "named" not in out                      # pgrep itself said so; a command that did not run proves nothing


def _check_wrong_resolver(lab: Lab, spec: InstanceSpec) -> bool:     # host_incorrect_dns
    """The ticket PC's resolv.conf names the fake resolver and no longer the real one."""
    text = _sh(lab, spec.host, "cat /etc/resolv.conf")               # what the PC would query
    return FAKE_DNS_IP in text and DNS_IP not in text                # planted by NIKA, and the real one is gone


def _check_dns_delay(lab: Lab, spec: InstanceSpec) -> bool:          # dns_lookup_latency
    """A netem delay of the requested size sits on the DNS server's eth0."""
    delay = tc_delay_ms(_sh(lab, "dns_server", "tc qdisc show dev eth0"))  # delay in ms, None when no netem
    return delay is not None and abs(delay - float(spec.params["delay_ms"])) < 1.0  # same value as injected


def proxy_qdisc(lab: Lab, spec: InstanceSpec) -> str:                # what the hidden cable proxy does, as one qdisc line
    """The proxy's qdisc line when exactly one proxy exists in this lab, else an empty string."""
    if len(lab.proxies()) != 1:                                      # none (not injected) or several (a leftover): not a clean single fault
        return ""                                                    # no usable line
    r = lab.nika_python(NIKA_PROXY, "qdisc", spec.host, spec.intf, timeout=120)  # ask the helper under NIKA's interpreter
    return r.stdout.strip() if r.returncode == 0 else ""             # "none" or an error text will fail the checks below


def _check_loss(lab: Lab, spec: InstanceSpec) -> bool:               # netem_random_loss
    """The cable proxy drops the requested share of frames."""
    return tc_percent(proxy_qdisc(lab, spec), "loss") == float(spec.params["loss_pct"])  # same percentage as injected


def _check_corruption(lab: Lab, spec: InstanceSpec) -> bool:         # link_packet_corruption
    """The cable proxy corrupts the requested share of frames."""
    return tc_percent(proxy_qdisc(lab, spec), "corrupt") == float(spec.params["corruption_percentage"])  # same percentage


def _check_bottleneck(lab: Lab, spec: InstanceSpec) -> bool:         # link_capacity_bottleneck
    """The cable proxy holds a token bucket at the requested rate."""
    rate = tc_rate_kbit(proxy_qdisc(lab, spec))                      # kbit/s, None when there is no tbf
    return rate is not None and abs(rate - float(spec.params["rate"].removesuffix("kbit"))) < 1.0  # same rate as injected


def _check_ospf(lab: Lab, spec: InstanceSpec) -> bool:               # ospf_neighbor_missing
    """The router's config has commented-out network lines and the router has fewer neighbours than designed."""
    commented = _sh(lab, spec.host, "grep -c '^[[:space:]]*# network' /etc/frr/frr.conf").strip()  # NIKA comments the lines out
    full = _sh(lab, spec.host, "vtysh -c 'show ip ospf neighbor' | grep -c Full").strip()  # adjacencies right now
    return (commented.isdigit() and int(commented) > 0               # the artifact is in the file
            and full.isdigit() and int(full) < OSPF_FULL_NEIGHBOURS[spec.host])  # and the router is missing neighbours


def _check_gateway(lab: Lab, spec: InstanceSpec) -> bool:            # host_incorrect_gateway
    """The ticket PC's default route points at the .254 address that does not exist."""
    wrong = PCS[spec.host]["gateway"].rsplit(".", 1)[0] + ".254"     # NIKA's choice: last octet 254
    return f"via {wrong}" in _sh(lab, spec.host, "ip route show default")  # the default route uses it


def _check_incast(lab: Lab, spec: InstanceSpec) -> bool:             # incast_traffic_network_limitation
    """The load balancer's eth0 has a netem delay of the requested size and a token bucket below it."""
    text = _sh(lab, "load_balancer", "tc qdisc show dev eth0")       # netem root with a tbf child
    delay = tc_delay_ms(text)                                        # delay in ms, None when no netem
    return delay is not None and abs(delay - float(spec.params["delay_ms"])) < 1.0 and "tbf" in text  # delay as injected, rate cap present


CHECKS = {                                                           # fault -> the function that tells whether it is in place
    "dns_service_down": _check_named_dead,                           # named is not running
    "host_incorrect_dns": _check_wrong_resolver,                     # resolv.conf is wrong
    "dns_lookup_latency": _check_dns_delay,                          # netem delay on the resolver
    "netem_random_loss": _check_loss,                                # lossy cable proxy
    "link_packet_corruption": _check_corruption,                     # corrupting cable proxy
    "ospf_neighbor_missing": _check_ospf,                            # network lines commented out
    "host_incorrect_gateway": _check_gateway,                        # default route via .254
    "link_capacity_bottleneck": _check_bottleneck,                   # token bucket in a cable proxy
    "incast_traffic_network_limitation": _check_incast,              # delay and rate cap on the load balancer
}                                                                    # end of the table


def artifact_present(lab: Lab, spec: InstanceSpec) -> bool:          # the question asked at injection time and again for persistence
    """True when the fault's own artifact (the thing the injection changed) is in the lab right now."""
    if spec.fault_id == "healthy":                                   # nothing was injected
        return True                                                  # nothing can be missing
    return CHECKS[spec.fault_id](lab, spec)                          # the fault's own check


# Why host_incorrect_gateway freezes the PC's DHCP client (and no other fault does): dhclient's lease handling removes the
# injected default route and adds the real one back within about a minute (seen 42-55 s after injection). NIKA's injector
# re-adds the PC's address without a lifetime, so for this fault the address cannot expire while dhclient sleeps: the PC
# behaves like a host configured by hand with a wrong gateway. Every other fault keeps the leased address (valid_lft is
# about 30 s), which would expire, so no other fault is ever frozen.
def freeze_dhclient(lab: Lab, pc: str) -> bool:                      # host_incorrect_gateway only
    """Stop (SIGSTOP) the PC's DHCP client so it cannot undo a wrong gateway; True when every dhclient process shows state T."""
    lab.exec(pc, "pkill -STOP dhclient", timeout=10)                 # freeze every dhclient process of the PC
    states = lab.exec(pc, "ps -o stat= -C dhclient", timeout=10).output.split()  # S (sleeping) normally, T when stopped
    return bool(states) and all(state.startswith("T") for state in states)  # all stopped, and there was at least one


# ---- inject ------------------------------------------------------------------------------------------------------
def _fail(lab: Lab, message: str) -> InjectError:                    # clean the lab, then build the exception to raise
    """Best-effort cleanup after a failed injection; returns the exception for the caller to raise."""
    try:                                                             # cleanup must not hide the original problem
        cleaned = reset(lab, None)                                   # reverse anything the failed attempt may have left
    except Exception as exc:                                         # the cleanup itself failed
        return InjectError(f"{message}; cleanup raised {exc!r}")     # report both
    return InjectError(f"{message}; lab {'cleaned up' if cleaned else 'STILL UNHEALTHY after cleanup'}")  # report the state we leave


def _start(lab: Lab, spec: InstanceSpec):                            # run the injection command
    """Run NIKA (or our proxy helper for the loss fault) and return the finished process."""
    if spec.fault_id == "netem_random_loss":                         # our own fault: NIKA has none that works on campus_lan
        return lab.nika_python(NIKA_PROXY, "loss", spec.host, spec.intf, spec.params["loss_pct"])  # splice a lossy cable in
    return lab.inject(spec.fault_id, **spec.params)                  # NIKA's own injector with its --set values


def inject(lab: Lab, spec: InstanceSpec) -> GroundTruth:             # public entry point of the package
    """Inject `spec` and return once the fault is effective (at most 90 s after the command returns), with its ground truth."""
    hardened = lab.harden()                                          # stop DHCP renewals from undoing resolver faults (DESIGN 3.2)
    if not all(hardened.values()):                                   # the hook is not in place on some PC
        raise InjectError(f"harden failed: {hardened}")              # refuse: faults would heal themselves
    resume_dhclient(lab)                                             # a DHCP client left stopped by a crashed run would change how this fault behaves: let it run again
    for look in range(PRE_LOOKS):                                    # a busy machine can make one user check slow, so look again before refusing
        try:                                                         # a look that cannot run is not a healthy look
            broken = [k for k, v in lab.probe().items() if not v]    # items that are not healthy right now
        except ExecFailure as exc:                                   # docker could not run a health command
            broken = [f"lab_exec: {exc.reason} on {exc.host}"]       # refuse like an unhealthy lab, after the same retries
        if not broken:                                               # the lab is healthy
            break                                                    # go on
        if look < PRE_LOOKS - 1:                                     # not the last look
            time.sleep(PRE_GAP_S)                                    # give a transient slowness time to pass
    if broken:                                                       # an earlier incident left something behind
        raise InjectError(f"lab not healthy before injection: {broken}")  # refuse: the incident would be a mixture
    if spec.fault_id != "healthy":                                   # healthy instances break nothing
        try:                                                         # any failure below must leave a clean lab
            done = _start(lab, spec)                                 # the injection command itself
        except Exception as exc:                                     # timeout or crash while running it
            raise _fail(lab, f"{spec.fault_id}: injection command raised {exc!r}") from exc  # clean up and report
        ok = done.returncode == 0 and (spec.fault_id != "netem_random_loss" or done.stdout.strip().startswith("inserted"))  # exit status and, for our helper, its answer
        if not ok:                                                   # NIKA refused or its own verification failed
            tail = (done.stdout + done.stderr).strip()[-400:]        # the end of what it printed
            raise _fail(lab, f"{spec.fault_id}: injection failed (exit {done.returncode}): {tail}")  # clean up and report
    deadline = time.monotonic() + EFFECTIVE_TIMEOUT_S                # the fault must be effective before this
    while True:                                                      # poll until effective
        in_place = artifact_present(lab, spec)                       # the changed thing is there
        settled = spec.fault_id not in LINK_FAULTS or ospf_healthy(lab)  # after a cable splice OSPF must re-form, so the fault acts on traffic
        if in_place and settled:                                     # effective
            break                                                    # stop waiting
        if time.monotonic() > deadline:                              # out of time
            raise _fail(lab, f"{spec.fault_id}: not effective after {EFFECTIVE_TIMEOUT_S} s (artifact {in_place}, ospf settled {settled})")  # clean up and report
        time.sleep(POLL_S)                                           # look again shortly
    params = dict(spec.params)                                       # what the ground truth records: the values NIKA got
    if spec.fault_id == "host_incorrect_gateway":                    # DHCP would heal this fault by itself within a minute
        if not freeze_dhclient(lab, spec.host):                      # the client could not be stopped: the instance would not persist
            raise _fail(lab, f"{spec.fault_id}: could not stop dhclient on {spec.host}")  # clean up and report
        params["dhclient"] = "stopped"                               # tells reset() to resume it, and readers of the ground truth why the fault persists
    return GroundTruth(spec.fault_id, spec.host, spec.intf, params, spec.ticket_pc,  # what we broke and where
                       spec.instance_id, spec.seed, lab.session_id, time.time())  # which incident, which session, and when it became effective


# ---- what the user sees --------------------------------------------------------------------------------------------
def ticket(lab: Lab, pc: str, tries: int = 5, gap_s: float = 2.0) -> UserCheck | None:  # DESIGN 3.5: the user's complaint
    """First abnormal user check on `pc` out of up to `tries`, `gap_s` apart; None when every check was fine (invisible fault).

    A check that could not run raises lab.ExecFailure: it is neither a ticket nor a fine look."""
    for attempt in range(tries):                                     # up to five looks
        check = lab.user_check(pc)                                   # open web99.local the way a user would
        if not check.ok:                                             # the user would call now
            return check                                             # this is the ticket
        if attempt < tries - 1:                                      # not the last look
            time.sleep(gap_s)                                        # a user retries after a moment
    return None                                                      # nothing abnormal: no user would call


# An intermittent fault (random loss) can look fine on a second look; passing the ticket keeps the count consistent with it
# (at least 1 user for a visible incident).
def n_users(lab: Lab, seen: UserCheck | None = None) -> int:         # DESIGN 6.5: how many users the outage hurts
    """Number of PCs whose user check is not ok right now; the PC of `seen` (the ticket) counts without a second check.

    A check that could not run raises lab.ExecFailure: an unreachable PC is not counted as a hurt user."""
    hurt = {seen.pc} if seen is not None and not seen.ok else set()  # the ticket PC was abnormal a moment ago
    for pc in PCS:                                                   # one check for every other PC
        if pc not in hurt and not lab.user_check(pc).ok:             # this PC is hurt right now
            hurt.add(pc)                                             # count it
    return len(hurt)                                                 # PCs hurt
