"""Arm C through the Claude Code command line (`claude -p`): a vendor model on the user's subscription, no API key.

The question, the options, the parser and the retry are those of arm C (`agent.local.LocalVerbalProvider`); only the
transport changes. Limits, logged with every row: the command line adds its own scaffolding tokens to each call, and
the sampling temperature cannot be set.
"""
from __future__ import annotations                                        # type hints may use newer syntax
import json                                                               # the command line replies in JSON
import subprocess                                                         # runs the command line
from pathlib import Path                                                  # the empty working folder
from agent import local                                                   # arm C on a chat transport, and its error type

CLI = "claude"                                                            # the Claude Code command
WORKDIR = Path.home() / "nd-local" / "claude-cwd"                         # empty folder: no project instructions are picked up
ROLE_NAMES = {"user": "USER", "assistant": "ASSISTANT"}                   # headings used when a correction exchange is flattened


def flatten(messages: list[dict]) -> tuple[str, str]:                     # chat messages -> (system prompt, text for standard input)
    """One question is sent as it is; a correction exchange is written out in order under role headings."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")  # the arm C system prompt
    turns = [m for m in messages if m["role"] != "system"]               # the conversation itself
    if len(turns) == 1:                                                   # the usual case: one question
        return system, turns[0]["content"]                                # sent unchanged
    return system, "\n\n".join(f"{ROLE_NAMES[m['role']]}:\n{m['content']}" for m in turns)  # bad reply and correction, in order


def cli_transport(base_url: str, payload: dict, timeout: float, run=subprocess.run) -> dict:  # same call shape as local.post_chat
    """Ask the model once through `claude -p` and return the reply in chat-completion shape; any failure is a LocalError."""
    system, prompt = flatten(payload["messages"])                         # what the model reads
    WORKDIR.mkdir(parents=True, exist_ok=True)                            # the empty folder must exist
    cmd = [CLI, "-p", "--model", payload["model"], "--system-prompt", system, "--tools", "", "--setting-sources", "",  # bare call: our prompt, no tools, no settings
           "--strict-mcp-config", "--disable-slash-commands", "--output-format", "json"]  # no MCP servers, no skills, JSON reply
    try:                                                                  # the exchange
        done = run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=str(WORKDIR))  # question on standard input
    except (OSError, subprocess.TimeoutExpired) as err:                   # command missing or too slow
        raise local.LocalError(f"cannot run {CLI}: {err}") from err       # infrastructure problem: do not hide it
    if done.returncode != 0:                                              # the command failed
        raise local.LocalError(f"{CLI} exited with {done.returncode}: {done.stderr[:300]}")  # say why
    try:                                                                  # the output should be one JSON object
        body = json.loads(done.stdout)                                    # decoded reply
    except ValueError as err:                                             # something else was printed
        raise local.LocalError(f"the reply from {CLI} is not JSON: {done.stdout[:200]!r}") from err  # keep the start
    if body.get("is_error"):                                              # rate limit, refused model, ...
        raise local.LocalError(f"{CLI} reported an error: {str(body.get('result'))[:300]}")  # never becomes a belief
    usage = body.get("usage") or {}                                       # token counts of the call
    tokens_in = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))  # everything the model read
    return {"choices": [{"message": {"content": body.get("result") or ""}}],  # the reply text, where arm C looks for it
            "usage": {"prompt_tokens": tokens_in, "completion_tokens": int(usage.get("output_tokens") or 0)}}  # counts under the chat names


class ClaudeCliProvider(local.LocalVerbalProvider):                       # arm C on a vendor model, reached through the command line
    """Same prompt, parser and retry as arm C on a local model; the provider column reads claude-cli:<model>."""

    name = "claude-cli"                                                   # provider name used in results rows

    def __init__(self, model: str, timeout: float = 180.0, **kw):         # model id, seconds per call
        kw.setdefault("transport", cli_transport)                         # the command line, unless a test passes another transport
        super().__init__(model, base_url="", timeout=timeout, **kw)       # no server address is needed
        self.sampling = "claude -p defaults (sampling not settable, no seed)"  # what was actually requested
