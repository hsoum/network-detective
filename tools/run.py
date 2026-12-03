"""Run one diagnostic tool on its vantage hosts and measure it: time, size, traffic, label (docs/DESIGN.md §4)."""

from __future__ import annotations                                   # type hints may name classes defined below
from functools import lru_cache                                      # build the tokenizer once, reuse it for every run

import tiktoken                                                      # the fixed tokenizer behind reading effort R3 (DESIGN §6.3)

from contracts import ToolResult                                     # the record handed to agent/ and cost/
from lab import Lab                                                  # one running NIKA session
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


def run_tool(lab: Lab, tool: str, ticket_pc: str) -> ToolResult:     # run one tool for one ticket and return the measured ToolResult
    """Run one tool on its vantage hosts and return the measured ToolResult."""
    spec = catalog.BY_NAME[tool]                                     # catalogue row: vantage, budget, traffic, hops
    command = catalog.command_for(tool, ticket_pc)                   # the exact shell command for this PC
    hosts = catalog.vantage_hosts(tool, ticket_pc)                   # where it runs, in order
    before = lab.tx_bytes(ticket_pc) if spec.sends_traffic else 0    # PC's transmitted bytes just before the test (not part of the test's own time)
    pieces, seconds = [], 0.0                                        # per-host text blocks and the running time total
    for host in hosts:                                               # hosts run one after the other, never in parallel
        r = lab.exec(host, command, timeout=spec.timeout_s)          # one timed docker exec
        pieces.append(section(host, r.output))                       # keep the output under its host header
        seconds += r.seconds                                         # the test's time is the sum of its exec wall-clocks (D1)
    after = lab.tx_bytes(ticket_pc) if spec.sends_traffic else 0     # PC's transmitted bytes just after the test
    output = "".join(pieces)                                         # all hosts, concatenated
    label = parsers.parse(tool, output, ticket_pc)                   # the outcome label from the tool's parser
    return ToolResult(tool=tool, host=",".join(hosts), output=output, seconds=seconds,  # who, what it printed, how long it took
                      lines=len(output.splitlines()), tokens=count_tokens(output),      # size for reading effort R2 and R3
                      bytes_sent=sent_bytes(before, after), hops=spec.hops,             # traffic for the user-impact price (D3)
                      label=label, abnormal=label != "ok")                              # any label but ok counts as abnormal
