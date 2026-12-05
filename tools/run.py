"""Run one diagnostic tool on its vantage hosts and measure it: time, size, traffic, label (docs/DESIGN.md §4)."""

from __future__ import annotations                                   # type hints may name classes defined below
from functools import lru_cache                                      # build the tokenizer once, reuse it for every run

import tiktoken                                                      # the fixed tokenizer behind reading effort R3 (DESIGN §6.3)

from contracts import ToolResult                                     # the record handed to agent/ and cost/
from lab import ExecFailure, ExecResult, Lab, exec_failure            # one running NIKA session, its command record and its failure test
from tools import catalog, parsers                                   # what to run, and how to read the output


@lru_cache(maxsize=1)                                                # the first call builds the encoder, later calls get the same one
def _encoder() -> tiktoken.Encoding:                                 # tiktoken's cl100k_base, created once per process
    """The tiktoken cl100k_base encoder, built once per process."""
    return tiktoken.get_encoding("cl100k_base")                      # same tokenizer for every tool and every run


def count_tokens(text: str) -> int:                                  # output size in tokens, input to reading effort R3
    """Number of cl100k_base tokens in a text (the input of reading effort R3)."""
    return len(_encoder().encode(text, disallowed_special=()))       # special-token look-alikes in the text count as plain text


def section(host: str, text: str) -> str:                            # one host's output under its "== host" header, exactly as printed
    """One host's output under its '== host' header, exactly as printed."""
    tail = "" if (not text or text.endswith("\n")) else "\n"         # end the block with a newline so the next header starts a new line
    return f"== {host}\n{text}{tail}"                                # header line, then the raw text


def sent_bytes(before: int, after: int) -> int:                      # traffic one test put on the PC's eth0, from the two tx_bytes readings
    """Bytes the PC transmitted between two tx_bytes readings; 0 when a reading cannot be trusted."""
    if before <= 0 or after < before:                                # a failed read (0) or a counter that went backwards: no trustworthy delta
        return 0                                                     # report no traffic rather than a made-up figure
    return after - before                                            # bytes transmitted between the two readings


class MeasurementError(ExecFailure):                                 # raised by run_tool instead of returning a ToolResult
    """A tool could not be measured (the command did not run, or printed nothing readable): this is not an observation of the network."""

    def __init__(self, tool: str, r: ExecResult, reason: str):       # the tool, the failed call and why it counts as failed
        self.tool = tool                                             # which diagnostic tool was being run
        super().__init__(r, f"{tool}: {reason}")                     # host, command, exit status, timeout flag and output tail


def measurement_failure(tool: str, r: ExecResult) -> str:            # why one host's exec is not a measurement, "" when it is one
    """Reason this docker exec cannot be read as a result of `tool` (the command did not run, or was silent when it never is), else ''.

    What the tool itself reports about the network (dig 'timed out', curl exit 28, ping 100% loss) is a result and gives ''."""
    reason = exec_failure(r)                                         # docker exec timeout, docker's exit statuses, docker or shell error text
    if reason or r.output.strip():                                   # a failure, or a command that ran and printed something
        return reason                                                # the reason, or "" for a readable result
    if catalog.SILENT_EXIT.get(tool) == r.exit_code:                 # silence that is this command's real answer (no named process, no route, empty file)
        return ""                                                    # the parser gives it its label
    return f"empty output (exit {r.exit_code})"                      # this command always prints something when it runs


def run_tool(lab: Lab, tool: str, ticket_pc: str) -> ToolResult:     # run one tool for one ticket and return the measured ToolResult
    """Run one tool on its vantage hosts and return the measured ToolResult; raises MeasurementError when the tool could not be measured."""
    spec = catalog.BY_NAME[tool]                                     # catalogue row: vantage, budget, traffic, hops
    command = catalog.command_for(tool, ticket_pc)                   # the exact shell command for this PC
    hosts = catalog.vantage_hosts(tool, ticket_pc)                   # where it runs, in order
    before = lab.tx_bytes(ticket_pc) if spec.sends_traffic else 0    # PC's transmitted bytes just before the test (not part of the test's own time)
    pieces, seconds = [], 0.0                                        # per-host text blocks and the running time total
    for host in hosts:                                               # hosts run one after the other, never in parallel
        r = lab.exec(host, command, timeout=spec.timeout_s)          # one timed docker exec
        reason = measurement_failure(tool, r)                        # "" when the command ran and its output can be read
        if reason:                                                   # docker or the shell failed, not the network
            raise MeasurementError(tool, r, reason)                  # no label is made up; the other hosts are not asked
        pieces.append(section(host, r.output))                       # keep the output under its host header
        seconds += r.seconds                                         # the test's time is the sum of its exec wall-clocks (D1)
    after = lab.tx_bytes(ticket_pc) if spec.sends_traffic else 0     # PC's transmitted bytes just after the test
    output = "".join(pieces)                                         # all hosts, concatenated
    whole = ExecResult(",".join(hosts), command, output, seconds, r.exit_code, False)  # the whole run as one record, for the two errors below
    if spec.sends_traffic and (before <= 0 or after < before):       # a counter read failed (Lab.tx_bytes gives 0) or the counter went backwards
        raise MeasurementError(tool, whole, f"tx_bytes of {ticket_pc} unreadable ({before} then {after})")  # the traffic of this run is unknown, not zero
    try:                                                             # a parser refuses text that lacks what its labels need
        label = parsers.parse(tool, output, ticket_pc)               # the outcome label from the tool's parser
    except parsers.Unreadable as exc:                                # the command ran but did not print its usual lines
        raise MeasurementError(tool, whole, f"unreadable output: {exc}") from exc  # still not an observation of the network
    return ToolResult(tool=tool, host=",".join(hosts), output=output, seconds=seconds,  # who, what it printed, how long it took
                      lines=len(output.splitlines()), tokens=count_tokens(output),      # size for reading effort R2 and R3
                      bytes_sent=sent_bytes(before, after), hops=spec.hops,             # traffic for the user-impact price (D3)
                      label=label, abnormal=label != "ok")                              # any label but ok counts as abnormal
