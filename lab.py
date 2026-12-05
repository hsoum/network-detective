"""Access to one running NIKA campus_lan session: run commands in lab hosts, call NIKA, know the intended design."""

from __future__ import annotations                                   # type hints may name classes defined below
import os                                                            # NIKA_HOME override from the environment
import re                                                            # recognise docker's and the shell's own error lines
import shlex                                                         # quote values passed to the NIKA command line
import subprocess                                                    # docker and nika are external programs
import time                                                          # wall-clock timing around every command
from dataclasses import dataclass                                    # plain record for one command's result
from pathlib import Path                                             # file-system paths

NIKA_HOME = Path(os.environ.get("NIKA_HOME", Path.home() / "nika"))   # NIKA checkout, outside this repository
NIKA_BIN = NIKA_HOME / ".venv" / "bin" / "nika"                      # NIKA's command-line tool, in NIKA's own virtualenv
NIKA_PY = NIKA_HOME / ".venv" / "bin" / "python"                     # NIKA's interpreter, for helpers that import nika

# Intended design of campus_lan -s s: what an operator's inventory says the network should look like.
WEB_NAME = "web99.local"                                             # the service users complain about
WEB_IP = "10.200.0.7"                                                # load_balancer address behind web99.local
DNS_IP = "10.200.0.2"                                                # dns_server, the only resolver
PCS = {                                                              # the two user PCs and what they should use
    "pc_1_1_1_1": {"gateway": "10.1.1.1", "dist": "router_dist_1_1", "core": "router_core_1"},  # path checked by traceroute 2026-10-14
    "pc_2_1_1_1": {"gateway": "10.2.1.1", "dist": "router_dist_2_1", "core": "router_core_2"},  # mirror of pc_1 on the other side
}
CORE_TO_SERVERS = "router_core_3"                                    # core router facing the server block
SERVER_ROUTER = "server_access_router"                               # gateway of 10.200.0.0/24
PATH_LINKS = {                                                       # router-to-router links on each PC's path: (server-side host, its interface toward the PC)
    "pc_1_1_1_1": [("router_core_1", "eth2"), ("router_core_3", "eth0"), ("server_access_router", "eth7")],  # dist_1_1-core_1, core_1-core_3, core_3-sar
    "pc_2_1_1_1": [("router_core_2", "eth2"), ("router_core_3", "eth1"), ("server_access_router", "eth7")],  # dist_2_1-core_2, core_2-core_3, core_3-sar
}


OSPF_FULL_NEIGHBOURS = {                                             # Full adjacencies each router has when healthy (recon 2026-10-14)
    "router_dist_1_1": 1, "router_dist_2_1": 1,                      # one uplink each
    "router_core_1": 3, "router_core_2": 3, "router_core_3": 3,      # two ring neighbours + one downlink
    "server_access_router": 1,                                       # one uplink to core_3
}
SLOW_DNS_S = 0.3                                                     # healthy lookups take 0.004-0.022 s inside curl (RECON.md §2)
SLOW_PAGE_S = 2.0                                                    # healthy page loads take 0.84-0.93 s (RECON.md §2)
TAIL_CHARS = 400                                                     # how much of a failed command's output an error message keeps
EXEC_FAIL_CODES = (125, 126, 127)                                    # docker's own exit statuses: could not run, could not invoke, program not found
EXEC_FAIL_TEXT = re.compile(                                         # lines printed by docker or by the container's shell, never by a diagnostic command
    r"^(?:Error response from daemon"                                # the docker daemon refused: container stopped, removed, paused ...
    r"|Error: No such container"                                     # older docker wording for a removed container
    r"|OCI runtime exec failed"                                      # the container runtime could not start the shell
    r"|Cannot connect to the Docker daemon"                          # the docker service is not running
    r"|error during connect"                                         # the docker client could not reach its daemon
    r"|(?:/bin/)?(?:sh|bash|ash|dash): (?:line )?(?:\d+: )?\S+: (?:(?:command )?not found|Permission denied)\s*$)",  # the shell could not find or start a program
    re.M)                                                            # each alternative is anchored at the start of a line


def path_routers(pc: str) -> list[str]:                              # routers a request from this PC crosses, nearest first
    p = PCS[pc]                                                      # this PC's entry in the design
    return [p["dist"], p["core"], CORE_TO_SERVERS, SERVER_ROUTER]    # gateway, its core, the server-side core, the server gateway


@dataclass(frozen=True)                                              # what one user experiences when opening web99.local
class UserCheck:
    pc: str                                                          # PC the check ran on
    label: str                                                       # ok | no_address | dns_fail | connect_fail | dns_slow | slow
    ok: bool                                                         # label == "ok": the definition of "service works" (verify, DESIGN §5)
    dig_ms: float                                                    # dig's reported query time, -1 when dig got no answer
    http_code: str                                                   # curl's status code, "000" when no HTTP answer
    t_dns: float                                                     # curl: seconds to resolve the name
    t_connect: float                                                 # curl: seconds until the TCP connection was up
    t_total: float                                                   # curl: seconds for the whole 263 KB page
    seconds: float                                                   # wall-clock time of the whole check
    output: str                                                      # raw output, for the logs


def classify_user_check(out: str) -> tuple[str, float, str, float, float, float]:  # raw user-check output -> label and numbers
    has_addr = "inet_ok" in out                                      # the PC still holds an IPv4 address on eth0
    answered = WEB_IP in out.split("---")[0] if "---" in out else False  # dig's answer section names the load balancer
    dig_ms = -1.0                                                    # no query time unless dig printed one
    for line in out.splitlines():                                    # scan dig's statistics lines
        if "Query time:" in line:                                    # e.g. ";; Query time: 1002 msec"
            dig_ms = float(line.split("Query time:")[1].split()[0])  # the number before "msec"
    vals = {}                                                        # curl's -w fields
    for tok in out.split():                                          # tokens like code=200 dns=0.007
        if "=" in tok:                                               # key=value pairs only
            k, v = tok.split("=", 1)                                 # split once
            vals[k] = v                                              # keep as text for now
    code = vals.get("code", "000")                                   # HTTP status, 000 when curl failed
    t_dns, t_conn, t_tot = (float(vals.get(k, 0) or 0) for k in ("dns", "conn", "total"))  # curl timings in seconds
    if not has_addr:                                                 # lease lost: nothing can work
        label = "no_address"
    elif not answered and code == "000":                             # no name, no page
        label = "dns_fail"
    elif code != "200":                                              # name resolved but the page did not come
        label = "connect_fail"
    elif t_dns >= SLOW_DNS_S:                                        # page came, but the lookup was slow
        label = "dns_slow"
    elif t_tot >= SLOW_PAGE_S:                                       # page came, but slowly
        label = "slow"
    else:                                                            # name and page both fine
        label = "ok"
    return label, dig_ms, code, t_dns, t_conn, t_tot                 # everything UserCheck needs besides timing


@dataclass(frozen=True)                                              # one command run inside one lab host
class ExecResult:
    host: str                                                        # lab host name, e.g. "pc_1_1_1_1"
    command: str                                                     # shell command as run
    output: str                                                      # stdout and stderr together, as an operator would see them
    seconds: float                                                   # wall-clock time around docker exec (the agent's real access path, D1)
    exit_code: int                                                   # shell exit status; -1 when the timeout fired
    timed_out: bool                                                  # True when the command was killed at the timeout


def exec_failure(r: ExecResult) -> str:                              # why this command did not run, "" when it did
    """Reason a docker exec counts as not run (timeout, docker's exit statuses, docker or shell error text), else an empty string.

    A command that ran and failed for its own reasons (dig exit 9, curl exit 28, ping exit 1, pgrep exit 1) is not a failure here."""
    if r.timed_out:                                                  # killed at the docker exec budget, which is above every command's own time limit
        return "docker exec timed out"                               # whatever it printed so far is not a complete answer
    if r.exit_code in EXEC_FAIL_CODES:                               # docker or the shell could not start the program
        return f"docker exec could not run the command (exit {r.exit_code})"  # 125, 126 or 127
    found = EXEC_FAIL_TEXT.search(r.output)                          # docker's or the shell's own error line
    return f"docker or shell error: {found.group(0).strip()[:80]}" if found else ""  # the line itself, or "" for a command that ran


class ExecFailure(RuntimeError):                                     # raised when a command could not be run in a lab host
    """A command did not run in its lab host (docker error, missing program, exec timeout): there is no result to read."""

    def __init__(self, r: ExecResult, reason: str):                  # the failed call and why it counts as failed
        self.host, self.command, self.exit_code, self.timed_out = r.host, r.command, r.exit_code, r.timed_out  # where, what, how it ended
        self.reason, self.output_tail = reason, r.output[-TAIL_CHARS:]  # why, and the end of what was printed
        super().__init__(f"{reason} on {r.host} (exit {r.exit_code}, timed out {r.timed_out}): {r.command!r} printed {self.output_tail!r}")  # one readable line


class Lab:
    """One running NIKA session. Commands go through `docker exec` (≈0.15 s) rather than `nika exec` (≈1.2 s)."""

    def __init__(self, session_id: str):                             # bind to an existing session (started with `nika env run`)
        self.session_id = session_id                                 # NIKA session id, e.g. "20261014-151230-d319d0"
        self.lab_name = ""                                           # Kathará lab name, filled by _load_containers
        self.containers = self._load_containers()                    # lab host name -> docker container name

    # ---- NIKA ---------------------------------------------------------------------------------
    def nika(self, *args: str, timeout: float = 300) -> subprocess.CompletedProcess:  # run the NIKA CLI for this session
        cmd = [str(NIKA_BIN), *args]                                 # nika subcommand and its options
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=NIKA_HOME)  # NIKA expects to run from its checkout

    def inject(self, fault_id: str, **params: str) -> subprocess.CompletedProcess:  # inject one NIKA fault with --set overrides
        args = ["failure", "inject", fault_id, "--session_id", self.session_id]  # NIKA's injection command, bound to this session
        for key, value in params.items():                            # each parameter becomes --set key=value
            args += ["--set", f"{key}={value}"]                      # NIKA validates names and types itself
        return self.nika(*args)                                      # silent on success; exit 2 on a bad parameter

    def nika_python(self, script: Path, *args: str, timeout: float = 300) -> subprocess.CompletedProcess:  # helper that imports nika
        cmd = [str(NIKA_PY), str(script), self.session_id, *args]    # helpers take the session id first
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=NIKA_HOME)  # run from NIKA's checkout

    def _load_containers(self) -> dict[str, str]:                    # parse `nika session containers` once per session
        out = self.nika("session", "containers", "--session_id", self.session_id, timeout=60).stdout  # table: ID NAME IMAGE STATUS NAMES
        table = {}                                                   # host -> container
        for line in out.splitlines():                                # one container per data row
            if line.startswith("session_id=") and "lab=" in line:    # header: "session_id=... lab=campus_lan__..."
                self.lab_name = line.split("lab=")[1].split()[0]     # the name NIKA's proxies carry as a label
            cols = line.split()                                      # whitespace-separated columns
            if len(cols) == 5 and cols[4].startswith("kathara_"):    # data rows end with the docker name
                table[cols[1]] = cols[4]                             # NAME column -> NAMES column
        if not table:                                                # nothing parsed: wrong id or session not running
            raise RuntimeError(f"no containers found for session {self.session_id}")  # fail loudly, never guess
        return table                                                 # e.g. {"pc_1_1_1_1": "kathara_..._pc_1_1_1_1_m87N..."}

    # ---- commands -----------------------------------------------------------------------------
    def exec(self, host: str, command: str, timeout: float = 30) -> ExecResult:  # run one shell command in one lab host, timed
        container = self.containers[host]                            # KeyError means a host name typo: fail loudly
        start = time.perf_counter()                                  # start the clock just before docker exec
        try:                                                         # a hung command must not hang the experiment
            p = subprocess.run(["docker", "exec", container, "sh", "-c", command],  # same shell as an operator's session
                               capture_output=True, text=True, timeout=timeout)     # collect output, enforce the timeout
            output, code, timed_out = p.stdout + p.stderr, p.returncode, False      # normal completion
        except subprocess.TimeoutExpired as e:                       # the command ran past its budget
            partial = (e.stdout or b"") if isinstance(e.stdout, bytes) else (e.stdout or "")  # whatever it printed so far
            output = partial.decode(errors="ignore") if isinstance(partial, bytes) else partial  # as text
            code, timed_out = -1, True                               # mark it; the parser decides what a timeout means
        seconds = time.perf_counter() - start                        # wall-clock time of the whole call
        return ExecResult(host, command, output, seconds, code, timed_out)  # the record every tool, fault and repair builds on

    def tx_bytes(self, host: str, iface: str = "eth0") -> int:       # bytes this host has sent on one interface since boot
        r = self.exec(host, f"cat /sys/class/net/{shlex.quote(iface)}/statistics/tx_bytes", timeout=10)  # kernel counter
        try:                                                         # the counter is a plain integer
            return int(r.output.strip())                             # bytes
        except ValueError:                                           # interface missing or command failed
            return 0                                                 # 0 marks an unreadable counter (a PC's real counter is never 0); run_tool refuses to measure with it

    # ---- what the user sees, and whether the network is healthy -------------------------------
    def user_check(self, pc: str) -> UserCheck:                      # open web99.local the way a user would, from one PC; ExecFailure when the check could not run
        cmd = ("ip -4 -br addr show dev eth0 | grep -q '\\.' && echo inet_ok; "   # does the PC still have an address?
               f"dig +tries=1 +time=3 +noall +answer +stats {WEB_NAME} 2>&1; echo ---; "   # name lookup: answer + query time
               "curl -s -o /dev/null -w 'code=%{http_code} dns=%{time_namelookup} conn=%{time_connect} total=%{time_total}' "
               f"--max-time 15 http://{WEB_NAME}/")                  # the page itself, with curl's phase timings
        r = self.exec(pc, cmd, timeout=25)                           # one docker exec for the whole check
        reason = exec_failure(r) or ("" if "---" in r.output and "code=" in r.output else "user check printed no result")  # the echo and curl's -w line are always printed when the check runs
        if reason:                                                   # the check did not run: that is not something the user saw
            raise ExecFailure(r, reason)                             # no label, so no ticket and no verification result is made up
        label, dig_ms, code, t_dns, t_conn, t_tot = classify_user_check(r.output)  # label it
        return UserCheck(pc, label, label == "ok", dig_ms, code, t_dns, t_conn, t_tot, r.seconds, r.output)  # full record

    def proxies(self) -> list[str]:                                  # NIKA cable proxies currently spliced into this lab
        p = subprocess.run(["docker", "ps", "--filter", f"label=nika.lab_name={self.lab_name}",  # only this lab's
                            "--filter", "label=nika.fault_proxy", "--format", "{{.Names}}"],    # only proxy containers
                           capture_output=True, text=True, timeout=30)  # docker CLI call
        return [n for n in p.stdout.split() if n]                    # container names, empty list when the cables are plain

    def _ran(self, host: str, command: str, timeout: float) -> str:  # output of a health command that must have run
        r = self.exec(host, command, timeout=timeout)                # one docker exec
        reason = exec_failure(r)                                     # "" when the command ran
        if reason:                                                   # could not look: neither healthy nor broken
            raise ExecFailure(r, reason)                             # the caller decides whether to look again
        return r.output                                              # what the command printed

    def probe(self) -> dict[str, bool]:                              # health of every part the design cares about (DESIGN §5); ExecFailure when a look could not run
        items = {}                                                   # item name -> healthy?
        for pc in PCS:                                               # both users can open the page
            items[f"user:{pc}"] = self.user_check(pc).ok             # name + page within limits
        for router, want in OSPF_FULL_NEIGHBOURS.items():            # every router has its normal adjacencies
            full = self._ran(router, "vtysh -c 'show ip ospf neighbor' | grep -c Full", 15).strip()  # count Full neighbours
            items[f"ospf:{router}"] = full.isdigit() and int(full) >= want  # at least the design count
        items["named"] = "named" in self._ran("dns_server", "pgrep -a named || true", 10)  # resolver running
        items["nginx"] = "nginx" in self._ran("load_balancer", "pgrep -a nginx || true", 10)  # web front running
        items["cables"] = not self.proxies()                         # no hidden fault proxy left on any link
        return items                                                 # caller compares two probes to find new failures

    def restart_relays(self) -> None:                                # restart dhcrelay on both distribution routers (DESIGN §3.2)
        for pc in PCS:                                               # one distribution router per PC
            self.exec(PCS[pc]["dist"], "pkill dhcrelay; sleep 0.3; (dhcrelay -i br0 -i eth0 10.200.0.8 >/dev/null 2>&1 &); sleep 0.3; pgrep dhcrelay >/dev/null && echo up", timeout=15)  # same command NIKA's startup uses

    # ---- testbed hardening (docs/DESIGN.md §3.2) ------------------------------------------------
    def harden(self) -> dict[str, bool]:                             # stop DHCP renewals from undoing DNS faults on the PCs
        hook = "/etc/dhcp/dhclient-enter-hooks.d/nd-keep-resolv"     # dhclient-script sources every file in this folder
        body = "make_resolv_conf() { :; }"                           # replace the function that rewrites /etc/resolv.conf with a no-op
        done = {}                                                    # PC -> hook installed
        for pc in PCS:                                               # both user PCs
            r = self.exec(pc, f"mkdir -p /etc/dhcp/dhclient-enter-hooks.d && printf '%s\\n' {shlex.quote(body)} > {hook} && cat {hook}")  # write and read back
            done[pc] = body in r.output                              # True when the file holds the no-op
        return done                                                  # caller refuses to run experiments unless all True
