"""A command that could not run is a failed measurement, never an observation: run_tool raises MeasurementError instead of a label."""
import gzip                                                          # read the recorded bank
import json                                                          # one JSON object per recorded line
from pathlib import Path                                             # locate the recorded bank

import pytest                                                        # exception checks and parametrised cases

import lab as labmod                                                 # ExecResult, ExecFailure and the failure detector
from tools import catalog, parsers, run                              # modules under test
from test_tools_parsers import (CURL_CONNECT_FAIL, DIG_TIMEOUT, HEALTHY, NAMED_DOWN, PING_UNREACHABLE,  # real recorded outputs, sectioned
                                ROUTE_NO_ADDRESS, ROUTES_MISSING_DIST)  # real outputs where one host printed nothing

PC = "pc_1_1_1_1"                                                    # ticket PC used throughout
BANK = Path(__file__).resolve().parent.parent / "results" / "bank"   # the recorded E1 bank (read only)
DAEMON_ERROR = "Error response from daemon: container 3f2a9c1d77aa is not running\n"  # what docker exec prints when the container is stopped (exit 1)
NO_CONTAINER = "Error response from daemon: No such container: kathara_x_pc_1_1_1_1\n"  # the container is gone (exit 1)
OCI_ERROR = 'OCI runtime exec failed: exec failed: unable to start container process: exec: "sh": executable file not found in $PATH: unknown\n'  # exit 126
DAEMON_DOWN = "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?\n"  # the docker service is stopped (exit 1)


class FailLab:                                                        # a stand-in for lab.Lab whose answers the test scripts
    """Every host answers with its healthy output, except the hosts scripted in `bad`: host -> (output, exit code, timed out)."""

    def __init__(self, tool: str, bad: dict | None = None, tx: tuple[int, ...] = (1000, 1450)):  # the tool under test, scripted failures, counter readings
        self.good = parsers.sections(HEALTHY[tool])                   # host -> its real healthy text
        self.bad, self.tx, self.calls = bad or {}, list(tx), []       # scripted failures, counter readings in order, hosts asked

    def exec(self, host, command, timeout=30):                       # same signature as lab.Lab.exec
        self.calls.append(host)                                      # remember who was asked
        if host in self.bad:                                         # a scripted failure
            output, code, timed_out = self.bad[host]                  # what docker gave back
            return labmod.ExecResult(host, command, output, 0.2, code, timed_out)  # the record Lab.exec returns
        return labmod.ExecResult(host, command, self.good[host] + "\n", 0.2, 0, False)  # the healthy answer

    def tx_bytes(self, host, iface="eth0"):                          # same signature as lab.Lab.tx_bytes
        return self.tx.pop(0)                                        # the next scripted counter reading


def first_host(tool: str) -> str:                                    # the host a single scripted failure goes to
    return catalog.vantage_hosts(tool, PC)[0]                        # the first vantage host of the tool


@pytest.mark.parametrize("tool", catalog.TOOL_NAMES)                 # every tool, whatever its parser does with odd text
@pytest.mark.parametrize("text", [DAEMON_ERROR, NO_CONTAINER, OCI_ERROR, DAEMON_DOWN])  # the docker error texts
def test_docker_error_text_is_a_failed_measurement(tool, text):      # docker could not run the command at all
    lab = FailLab(tool, {first_host(tool): (text, 1, False)})         # the first host answers with docker's own error
    with pytest.raises(run.MeasurementError) as err:                 # no label, no ToolResult
        run.run_tool(lab, tool, PC)                                  # run the tool
    assert err.value.tool == tool and err.value.host == first_host(tool)  # says which tool and which host
    assert err.value.exit_code == 1 and err.value.timed_out is False  # keeps the exit status
    assert text.strip()[-40:] in err.value.output_tail               # keeps the end of what was printed
    assert err.value.command == catalog.command_for(tool, PC)         # keeps the command


@pytest.mark.parametrize("tool", catalog.TOOL_NAMES)                 # every tool
def test_missing_binary_is_a_failed_measurement(tool):               # the shell in the container did not find the program
    word = catalog.command_for(tool, PC).split()[0]                   # the program name
    lab = FailLab(tool, {first_host(tool): (f"sh: 1: {word}: not found\n", 127, False)})  # dash's message, exit 127
    with pytest.raises(run.MeasurementError) as err:                 # no label
        run.run_tool(lab, tool, PC)                                  # run the tool
    assert err.value.exit_code == 127                                # the exit status is kept


def test_missing_binary_in_the_middle_of_a_command_is_caught_by_its_text():  # nstat_pc ends with nstat, so a missing ping leaves exit 0
    text = "sh: 1: ping: not found\n" + parsers.sections(HEALTHY["nstat_pc"])[PC].split("\n", 2)[2]  # the counters without the ping summary
    with pytest.raises(run.MeasurementError):                        # no label
        run.run_tool(FailLab("nstat_pc", {PC: (text, 0, False)}), "nstat_pc", PC)  # run the tool
    with pytest.raises(run.MeasurementError):                        # bash words it differently
        run.run_tool(FailLab("dig_name", {PC: ("bash: line 1: dig: command not found\n", 0, False)}), "dig_name", PC)  # run the tool


@pytest.mark.parametrize("code", [125, 126, 127])                    # docker's own statuses: cannot run, cannot invoke, not found
def test_docker_exit_statuses_are_failed_measurements(code):         # whatever the text says
    lab = FailLab("ping_web", {PC: ("some text\n", code, False)})    # ping never exits with these
    with pytest.raises(run.MeasurementError):                        # no label
        run.run_tool(lab, "ping_web", PC)                            # run the tool


@pytest.mark.parametrize("tool", catalog.TOOL_NAMES)                 # every tool has its own limits below the docker exec budget
def test_docker_exec_timeout_is_a_failed_measurement(tool):          # the exec was killed at its budget and printed nothing
    lab = FailLab(tool, {first_host(tool): ("", -1, True)})           # what Lab.exec returns after subprocess.TimeoutExpired
    with pytest.raises(run.MeasurementError) as err:                 # no label
        run.run_tool(lab, tool, PC)                                  # run the tool
    assert err.value.timed_out is True and err.value.exit_code == -1  # the timeout is visible to the caller


def test_docker_exec_timeout_with_partial_output_is_a_failed_measurement():  # a ping killed before its summary would read as unreachable
    lab = FailLab("ping_web", {PC: ("PING 10.200.0.7 (10.200.0.7) 56(84) bytes of data.\n", -1, True)})  # killed half-way
    with pytest.raises(run.MeasurementError):                        # no label
        run.run_tool(lab, "ping_web", PC)                            # run the tool


@pytest.mark.parametrize("tool", [t for t in catalog.TOOL_NAMES if t not in catalog.SILENT_EXIT])  # tools whose command always prints something
def test_empty_output_is_a_failed_measurement(tool):                 # the old parsers read "" as ok (tc_services, link_counters_path) or as a network label
    lab = FailLab(tool, {first_host(tool): ("", 0, False)})           # nothing printed, exit 0
    with pytest.raises(run.MeasurementError):                        # no label
        run.run_tool(lab, tool, PC)                                  # run the tool


def test_a_failure_on_a_later_host_is_caught_and_stops_the_tool():   # path tools run on four routers
    lab = FailLab("link_counters_path", {"router_core_3": (DAEMON_ERROR, 1, False)})  # the third router fails
    with pytest.raises(run.MeasurementError) as err:                 # no label
        run.run_tool(lab, "link_counters_path", PC)                  # run the tool
    assert err.value.host == "router_core_3"                         # the failing host is named
    assert lab.calls == ["router_dist_1_1", "router_core_1", "router_core_3"]  # the fourth router is not asked


def test_silence_that_is_a_real_answer_keeps_its_label():            # four commands can print nothing and mean it
    r = run.run_tool(FailLab("named_status", {"dns_server": ("", 1, False)}), "named_status", PC)  # pgrep found nothing: exit 1
    assert r.label == "down" and r.output == NAMED_DOWN              # same label and text as the recorded run
    r = run.run_tool(FailLab("routes_path", {"router_dist_1_1": ("", 0, False)}), "routes_path", PC)  # vtysh prints nothing without OSPF routes
    assert r.label == "missing"                                      # as recorded under ospf_neighbor_missing
    assert parsers.parse("routes_path", ROUTES_MISSING_DIST, PC) == "missing"  # the recorded text itself
    r = run.run_tool(FailLab("route_default", {PC: ("", 0, False)}), "route_default", PC)  # no route and no address: both ip commands are silent
    assert r.label == "no_address" and r.output == ROUTE_NO_ADDRESS  # same label and text as the recorded run
    r = run.run_tool(FailLab("resolv_conf", {PC: ("", 0, False)}), "resolv_conf", PC)  # an empty resolv.conf
    assert r.label == "empty"                                        # the PC has no resolver


def test_silence_with_the_wrong_exit_status_is_a_failed_measurement():  # the same silence, but the command did not end the way it does on a real answer
    with pytest.raises(run.MeasurementError):                        # pgrep exits 1 when it finds nothing, never 0
        run.run_tool(FailLab("named_status", {"dns_server": ("", 0, False)}), "named_status", PC)  # run the tool
    with pytest.raises(run.MeasurementError):                        # the two ip commands exit 0 even when they print nothing
        run.run_tool(FailLab("route_default", {PC: ("", 1, False)}), "route_default", PC)  # run the tool


@pytest.mark.parametrize("tool,output,code,label", [                 # (tool, real recorded output, the command's own exit status, label)
    ("dig_name", DIG_TIMEOUT, 9, "timeout"),                         # dig gave up after its own 3 s: exit 9
    ("dig_server", DIG_TIMEOUT, 9, "timeout"),                       # same text shape for the direct query
    ("curl_web", CURL_CONNECT_FAIL, 7, "connect_fail"),              # curl could not connect: exit 7
    ("curl_web", "== pc_1_1_1_1\ninet_ok\ncode=000 dns=0.004 conn=0.000000 total=15.001\n", 28, "connect_fail"),  # curl hit its own --max-time: exit 28
    ("ping_web", PING_UNREACHABLE, 1, "unreachable"),                # 100% loss: ping exits 1
    ("ping_gateway", "== pc_1_1_1_1\nping: connect: Network is unreachable\n", 2, "fail"),  # ping's own error: exit 2
])
def test_network_timeouts_reported_by_the_tool_keep_their_labels(tool, output, code, label):  # the network failed, the measurement did not
    text = parsers.sections(output)[PC] + "\n"                        # the raw text of the PC
    r = run.run_tool(FailLab(tool, {PC: (text, code, False)}), tool, PC)  # run the tool
    assert r.label == label and r.abnormal is True                   # the label the parser always gave
    assert r.output == output                                        # and the text is passed on unchanged


def test_unreadable_traffic_counter_is_a_failed_measurement():       # Lab.tx_bytes returns 0 when the read failed
    with pytest.raises(run.MeasurementError):                        # the first reading failed
        run.run_tool(FailLab("ping_web", tx=(0, 1450)), "ping_web", PC)  # run the tool
    with pytest.raises(run.MeasurementError):                        # the second reading failed
        run.run_tool(FailLab("ping_web", tx=(1000, 0)), "ping_web", PC)  # run the tool
    r = run.run_tool(FailLab("ping_web", tx=(1000, 1000)), "ping_web", PC)  # a counter that did not move is a real zero
    assert r.bytes_sent == 0 and r.label == "ok"                     # e.g. a PC without an address sends nothing


def test_measurement_error_is_a_lab_exec_failure_with_a_readable_message():  # callers can catch either class
    with pytest.raises(labmod.ExecFailure) as err:                   # the parent class
        run.run_tool(FailLab("tc_services", {"dns_server": (DAEMON_ERROR, 1, False)}), "tc_services", PC)  # run the tool
    assert "tc_services" in str(err.value) and "dns_server" in str(err.value) and "exit 1" in str(err.value)  # tool, host, status


@pytest.mark.parametrize("tool", catalog.TOOL_NAMES)                 # the parsers alone, without run_tool
@pytest.mark.parametrize("text", ["", "garbage that no tool prints\n", DAEMON_ERROR])  # nothing, nonsense, docker's error
def test_no_parser_reads_empty_or_unparseable_text_as_ok(tool, text):  # "ok" needs evidence
    output = "".join(run.section(h, text) for h in catalog.vantage_hosts(tool, PC))  # the text under every host header
    try:                                                             # a parser may answer or refuse
        label = parsers.parse(tool, output, PC)                      # the label, if it gives one
    except parsers.Unreadable:                                       # refusing is fine
        return                                                       # nothing more to check
    assert label != "ok" and label in catalog.LABELS[tool]           # never ok, and still a label of the fixed set


@pytest.mark.parametrize("tool", ["tc_services", "link_counters_path", "nstat_pc", "curl_web"])  # label sets without a catch-all label
def test_parsers_without_a_catch_all_refuse_empty_text(tool):        # they cannot say "other", so they say nothing
    with pytest.raises(parsers.Unreadable):                          # no label
        parsers.parse(tool, "", PC)                                  # nothing to read


def test_one_unreadable_host_is_enough_to_refuse():                  # ok needs every host
    blocks = parsers.sections(HEALTHY["tc_services"])                # the two healthy service hosts
    with pytest.raises(parsers.Unreadable):                          # the load balancer printed nothing
        parsers.parse("tc_services", run.section("dns_server", blocks["dns_server"]) + run.section("load_balancer", ""), PC)  # half an output
    links = parsers.sections(HEALTHY["link_counters_path"])          # four healthy routers
    partial = "".join(run.section(h, t) for h, t in links.items() if h != "router_core_3")  # one router missing
    with pytest.raises(parsers.Unreadable):                          # three routers cannot vouch for the fourth
        parsers.parse("link_counters_path", partial, PC)             # three quarters of an output
    ping_only = parsers.sections(HEALTHY["nstat_pc"])[PC].split("IpInHdrErrors")[0]  # the ping summary without the nstat counters
    with pytest.raises(parsers.Unreadable):                          # a clean ping says nothing about checksum errors
        parsers.parse("nstat_pc", run.section(PC, ping_only), PC)    # half an output


def test_exec_failure_detector():                                    # lab.exec_failure: "" for a command that ran, a reason otherwise
    ok = labmod.ExecResult(PC, "x", "64 bytes from 10.1.1.1\n", 0.1, 1, False)  # a command that ran and failed for its own reasons
    assert labmod.exec_failure(ok) == ""                             # exit 1 alone is not an infrastructure failure
    assert labmod.exec_failure(labmod.ExecResult(PC, "x", "", 0.1, -1, True))  # timeout
    assert labmod.exec_failure(labmod.ExecResult(PC, "x", "", 0.1, 127, False))  # not found
    assert labmod.exec_failure(labmod.ExecResult(PC, "x", DAEMON_ERROR, 0.1, 1, False))  # docker's text
    assert labmod.exec_failure(labmod.ExecResult(PC, "x", "sh: 1: curl: not found\n", 0.1, 0, False))  # the shell's text
    for text in ("ping: connect: Network is unreachable\n", ";; no servers could be reached\n", "cat: /etc/resolv.conf: No such file or directory\n",  # network errors
                 "% Unknown command.\n", "ospfd is not running\n", "curl: (6) Could not resolve host: web99.local\n"):  # and errors of the service itself
        assert labmod.exec_failure(labmod.ExecResult(PC, "x", text, 0.1, 1, False)) == "", text  # stay network results


def audit_bank(bank_dir: Path = BANK) -> dict:                       # read-only: what the new rules say about every recorded run
    """Re-parse every recorded run with the current parsers and look for failed measurements; nothing is written."""
    pcs = {}                                                         # instance id -> ticket PC
    for line in open(bank_dir / "instances.jsonl", encoding="utf-8"):  # one instance per line
        rec = json.loads(line)                                       # the instance record
        pcs[rec["instance_id"]] = rec["ticket_pc"]                   # the parser needs the ticket PC
    out = {"total": 0, "relabelled": [], "unreadable": [], "empty": [], "error_signature": [], "silent_real_answers": {}, "slowest_share_of_budget": 0.0}  # the report
    with gzip.open(bank_dir / "runs.jsonl.gz", "rt", encoding="utf-8") as f:  # one run per line
        for line in f:                                               # every recorded run
            row = json.loads(line)                                   # the run
            who = (row["instance_id"], row["tool"], row["rep"], row["label"])  # how a finding is reported
            out["total"] += 1                                        # count it
            try:                                                     # the new parsers may refuse
                if parsers.parse(row["tool"], row["output"], pcs[row["instance_id"]]) != row["label"]:  # a different label than stored
                    out["relabelled"].append(who)                    # would change the tables
            except parsers.Unreadable:                               # refused
                out["unreadable"].append(who)                        # would be a failed measurement today
            blocks = parsers.sections(row["output"])                 # host -> text
            for host in blocks:                                      # every host of the run
                fake = labmod.ExecResult(host, "", blocks[host], 0.0, 0, False)  # exit statuses were not recorded
                if labmod.exec_failure(fake):                        # docker or shell error text
                    out["error_signature"].append(who)               # a failed command stored as a run
                if not blocks[host].strip():                         # the host printed nothing
                    if row["tool"] in catalog.SILENT_EXIT:           # a command that may be silent
                        out["silent_real_answers"][row["tool"]] = out["silent_real_answers"].get(row["tool"], 0) + 1  # counted, not a finding
                    else:                                            # a command that always prints
                        out["empty"].append(who)                     # a failed command stored as a run
            if not row["output"].strip():                            # not even a host header
                out["empty"].append(who)                             # nothing was recorded
            out["slowest_share_of_budget"] = max(out["slowest_share_of_budget"], row["seconds"] / catalog.BY_NAME[row["tool"]].timeout_s)  # 1.0 would be a docker exec timeout
    return out                                                       # counts and the offending runs


@pytest.mark.skipif(not (BANK / "runs.jsonl.gz").exists(), reason="no recorded bank in this checkout")  # the bank is data, not code
def test_recorded_bank_is_unaffected_by_the_new_rules():             # the tables calibrated from the bank stay valid
    report = audit_bank()                                            # read only
    print({k: (len(v) if isinstance(v, list) else v) for k, v in report.items()})  # the counts, shown with pytest -s
    assert report["total"] > 0                                       # the bank was read
    assert report["relabelled"] == []                                # every stored label is what the parsers give today
    assert report["unreadable"] == []                                # no stored run is refused today
    assert report["empty"] == []                                     # no stored run is silence from a command that always prints
    assert report["error_signature"] == []                           # no stored run is a docker or shell error
    assert report["slowest_share_of_budget"] < 1.0                   # no stored run reached its docker exec budget
