"""Arm C through the Claude Code command line (no API key): transport and provider, offline."""
import json                                                               # fake command-line replies are JSON
import types                                                              # stand-in for a finished process
import pytest                                                             # test runner
from agent import claude_cli, local                                       # code under test and its error type
from experiments import e4_replay                                         # the option that selects it


def fake_run(result='{"A": 0.6, "B": 0.3, "C": 0.1}', code=0, is_error=False, seen=None):  # reply text, exit code, error flag, call recorder -> fake subprocess.run
    def run(cmd, **kw):                                                   # same call shape as subprocess.run
        if seen is not None:                                              # the test wants to look at the call
            seen.append((cmd, kw))                                        # keep command and options
        body = {"result": result, "is_error": is_error, "usage": {"input_tokens": 5, "cache_creation_input_tokens": 500, "cache_read_input_tokens": 100, "output_tokens": 20}}  # shape of claude -p --output-format json
        return types.SimpleNamespace(returncode=code, stdout=json.dumps(body), stderr="boom")  # finished process
    return run                                                            # the fake


PAYLOAD = {"model": "claude-sonnet-5-5", "messages": [{"role": "system", "content": "SYS"}, {"role": "user", "content": "EVIDENCE"}]}  # one question


def test_transport_returns_chat_shape_and_counts_all_input_tokens():      # reply is reshaped like a chat completion
    body = claude_cli.cli_transport("", PAYLOAD, 30, run=fake_run())      # one fake call
    assert body["choices"][0]["message"]["content"].startswith('{"A"')    # the model's text
    assert body["usage"] == {"prompt_tokens": 605, "completion_tokens": 20}  # fresh + cache-written + cache-read input


def test_transport_sends_system_prompt_model_and_no_tools():              # the command line is a bare model call
    seen = []                                                             # recorder
    claude_cli.cli_transport("", PAYLOAD, 30, run=fake_run(seen=seen))    # one fake call
    cmd, kw = seen[0]                                                     # the command and its options
    assert cmd[cmd.index("--model") + 1] == "claude-sonnet-5-5"           # the model asked for
    assert cmd[cmd.index("--system-prompt") + 1] == "SYS"                 # our system prompt replaces the default one
    assert cmd[cmd.index("--tools") + 1] == ""                            # no tools
    assert cmd[cmd.index("--setting-sources") + 1] == ""                  # no user or project settings, so no memory files
    assert kw["input"] == "EVIDENCE" and kw["timeout"] == 30              # the question goes in on standard input


def test_transport_keeps_a_correction_exchange_in_order():                # the retry shows the bad reply and the reason
    messages = PAYLOAD["messages"] + [{"role": "assistant", "content": "BAD"}, {"role": "user", "content": "FIX"}]  # after one bad reply
    seen = []                                                             # recorder
    claude_cli.cli_transport("", {**PAYLOAD, "messages": messages}, 30, run=fake_run(seen=seen))  # one fake call
    text = seen[0][1]["input"]                                            # what the model reads
    assert text.index("EVIDENCE") < text.index("BAD") < text.index("FIX")  # same order as the conversation


@pytest.mark.parametrize("kw", [{"code": 1}, {"is_error": True}])         # a failed process, an error reply
def test_transport_failure_is_a_local_error(kw):                          # infrastructure problems are never a belief
    with pytest.raises(local.LocalError):                                 # must raise
        claude_cli.cli_transport("", PAYLOAD, 30, run=fake_run(**kw))     # one fake call


def test_transport_non_json_output_is_a_local_error():                    # the command printed something else
    run = lambda cmd, **kw: types.SimpleNamespace(returncode=0, stdout="not json", stderr="")  # broken output
    with pytest.raises(local.LocalError):                                 # must raise
        claude_cli.cli_transport("", PAYLOAD, 30, run=run)                # one fake call


def test_provider_tag_and_sampling_say_what_it_is():                      # results rows must not look like a local model or an API run
    p = claude_cli.ClaudeCliProvider("claude-sonnet-5-5")                 # nothing is sent yet
    assert p.tag == "claude-cli:claude-sonnet-5-5"                        # provider column
    assert "temperature" not in p.sampling                                # the command line cannot pin the temperature, so it is not claimed


def test_build_belief_providers_uses_the_cli_for_arm_c(tmp_path):         # the replay option
    out = e4_replay.build_belief_providers(["C"], claude_cli_model="claude-sonnet-5-5", cache_path=tmp_path / "c.jsonl")  # arm C only
    assert out["C"].tag == "claude-cli:claude-sonnet-5-5"                 # wrapped in the cache, same tag
