"""Arm C: prompt, top-k parsing, mass spreading, retry and fallback, providers with fake clients, mock guard, prices."""
import itertools                                                        # fake clocks that hand out preset times
import json                                                             # the last-call record must be loggable
import sys                                                              # to make an import fail on purpose
from pathlib import Path                                                # the repository's .gitignore
from types import SimpleNamespace                                       # fake SDK responses

import numpy as np                                                      # belief vectors
import pytest                                                           # error checks and fixtures

from agent import llm                                                   # module under test
from agent import model_text as mt                                      # shared option text
from contracts import MUST_FAULTS                                       # the nine causes

REPO = Path(__file__).resolve().parent.parent                           # repository root
TICKET = """inet_ok
;; communications error to 10.200.0.2#53: connection refused
---
code=000 dns=0.000000 conn=0.000000 total=0.008149"""                   # tests/test_lab_user_check.py DNS_DOWN (real, captured 2026-10-14)
GATEWAY_OUT = """default via 10.1.1.254 dev eth0
2 packets transmitted, 2 received, 0% packet loss, time 1008ms
rtt min/avg/max/mdev = 1.856/2.863/3.870/1.007 ms
10.1.1.254 dev eth0 FAILED
10.1.1.1 dev eth0 lladdr 7e:7a:5f:90:c1:25 REACHABLE"""                 # RECON.md 5.8(c): host_incorrect_gateway fingerprint
HISTORY = [("gateway_fingerprint", "ip route show default; ping -c 2 -W 1 10.1.1.1 | tail -2; ip neigh", GATEWAY_OUT, "wrong_gateway")]  # tool, command, raw output, label


def uniform():                                                          # the "no information" belief
    return np.full(9, 1 / 9)                                            # nine equal shares


# ---- prompt -----------------------------------------------------------------------------------------------
def test_prompt_lists_all_nine_options_lettered_and_closed():           # no "none of the above" (Kadavath et al. 2022)
    msgs = llm.build_messages(TICKET, HISTORY)                          # the arm C prompt
    assert len(msgs) == 1 and msgs[0]["role"] == "user"                 # one user turn
    text = msgs[0]["content"]                                           # its text
    rows = [ln for ln in text.splitlines() if len(ln) > 3 and ln[0] in "ABCDEFGHIJ" and ln[1:3] == ". "]  # option rows
    assert [r[0] for r in rows] == list("ABCDEFGHI")                    # exactly A to I, nothing after I
    assert [r[3:] for r in rows] == list(mt.OPTION_TEXT)                # sentences in MUST_FAULTS order
    assert "none of the above" not in text.lower() and "none of the above" not in llm.SYSTEM.lower()  # no escape option anywhere


def test_prompt_carries_ticket_observation_and_the_top3_instruction():  # what the model needs to answer
    text = llm.build_messages(TICKET, HISTORY)[0]["content"]            # prompt text
    assert TICKET in text and "gateway_fingerprint" in text and GATEWAY_OUT in text  # evidence present, raw output verbatim
    assert "three most likely" in text and "JSON object only" in text   # the elicitation request
    assert "<letter>" in text and '"A":' not in text                    # placeholders only: no letter or number is suggested


def test_prompt_marks_truncated_output():                               # 40 lines kept, the rest counted
    big = "\n".join(f"row {i}" for i in range(60))                      # 60 lines
    text = llm.build_messages(TICKET, [("t", "c", big, "x")])[0]["content"]  # prompt with one long observation
    assert "row 39" in text and "row 40" not in text                    # the 40th line is the last kept
    assert "[truncated 20 lines]" in text                               # and the marker says how many were dropped


def test_prompt_for_a_permuted_order_moves_the_options():               # position-bias check (Jev docs warn about option order)
    order = tuple(range(8, -1, -1))                                     # reversed
    text = llm.build_messages(TICKET, [], order)[0]["content"]          # prompt
    assert f"A. {mt.OPTION_TEXT[8]}" in text and f"I. {mt.OPTION_TEXT[0]}" in text  # first and last swapped


def test_correction_adds_the_bad_reply_and_the_reason():                # the one retry
    first = llm.build_messages(TICKET, [])                              # original prompt
    again = llm.add_correction(first, "banana", "the reply is not valid JSON")  # prompt of the retry
    assert [m["role"] for m in again] == ["user", "assistant", "user"]  # alternating turns
    assert again[1]["content"] == "banana" and "not valid JSON" in again[2]["content"]  # what was said, why it failed
    assert llm.add_correction(first, "", "x")[1]["content"] == "(empty reply)"  # an empty assistant block is never sent


# ---- parsing ----------------------------------------------------------------------------------------------
def test_parse_plain_json():                                            # the intended reply
    assert llm.parse_topk('{"C": 0.6, "A": 0.25, "F": 0.1}') == {"C": 0.6, "A": 0.25, "F": 0.1}  # letters to probabilities


@pytest.mark.parametrize("reply", [                                     # one case per line, each with its reason
    '```json\n{"C": 0.6, "A": 0.25, "F": 0.1}\n```',                    # code fence
    'Here is my answer: {"C": 0.6, "A": 0.25, "F": 0.1} Hope that helps.',  # prose around the object
    '{"c": 0.6, " A": 0.25, "f": "0.1"}',                               # lower case, stray blank, numeric string
])                                                                      # forgivable format slips
def test_parse_tolerates_harmless_format_slips(reply):                  # these need no retry
    assert llm.parse_topk(reply) == {"C": 0.6, "A": 0.25, "F": 0.1}     # same answer


@pytest.mark.parametrize("reply", [                                     # one case per line, each with its reason
    "",                                                                 # empty reply (refusal, token limit)
    "I think it is the DNS server.",                                    # no JSON at all
    '{"A": 0.6, "B": 0.3',                                              # truncated JSON
    '{"A": 0.6,, "B": 0.3}',                                            # malformed JSON
    '["A", "B", "C"]',                                                  # JSON but not an object
    "{}",                                                               # no letters
    '{"Z": 0.5, "A": 0.3}',                                             # a letter that is not an option
    '{"AB": 0.5}',                                                      # two letters in one key
    '{"A": 0.5, "a": 0.2}',                                             # the same option twice
    '{"A": 1.5}',                                                       # probability above 1
    '{"A": 60, "B": 25, "C": 10}',                                      # percentages: not guessed at
    '{"A": -0.1, "B": 0.5}',                                            # negative
    '{"A": NaN}',                                                       # not finite
    '{"A": true}',                                                      # a boolean is not a probability
    '{"A": "high"}',                                                    # text instead of a number
    '{"A": null}',                                                      # missing value
    '{"A": 0, "B": 0, "C": 0}',                                         # no mass at all
])                                                                      # each of these must be refused
def test_parse_refuses_unusable_replies(reply):                         # the caller retries once, then falls back
    with pytest.raises(llm.ParseError):                                 # message is shown to the model on the retry
        llm.parse_topk(reply)                                           # the call under test


def test_parse_accepts_fewer_or_more_than_three_letters():              # asked for three, harmless if not
    assert llm.parse_topk('{"B": 0.7}') == {"B": 0.7}                   # one letter
    assert len(llm.parse_topk('{"A": 0.3, "B": 0.2, "C": 0.2, "D": 0.1}')) == 4  # four letters


# ---- mass spreading ---------------------------------------------------------------------------------------
def test_leftover_mass_is_spread_evenly_over_the_other_letters():       # Tian et al. adaptation
    b = llm.belief_from_topk({"C": 0.6, "A": 0.25, "F": 0.1})           # top-3 sums to 0.95
    rest = 0.05 / 6                                                     # six unnamed letters share 0.05
    assert b[2] == pytest.approx(0.6) and b[0] == pytest.approx(0.25) and b[5] == pytest.approx(0.1)  # named letters keep their numbers
    for i in (1, 3, 4, 6, 7, 8):                                        # B D E G H I
        assert b[i] == pytest.approx(rest)                              # equal shares
    assert b.sum() == pytest.approx(1.0)                                # a distribution


def test_top3_summing_to_one_leaves_zero_for_the_others():              # nothing left to spread
    b = llm.belief_from_topk({"A": 0.5, "B": 0.3, "C": 0.2})            # sums to exactly 1
    assert b[:3] == pytest.approx([0.5, 0.3, 0.2]) and (b[3:] == 0).all()  # others get nothing


def test_top3_summing_above_one_is_renormalised():                      # model says 0.7 + 0.5 + 0.3
    b = llm.belief_from_topk({"A": 0.7, "B": 0.5, "C": 0.3})            # sums to 1.5
    assert b[:3] == pytest.approx([0.7 / 1.5, 0.5 / 1.5, 0.3 / 1.5])    # ratios kept
    assert (b[3:] == 0).all() and b.sum() == pytest.approx(1.0)         # nothing spread, still a distribution


def test_single_letter_spreads_the_rest_over_eight():                   # fewer than three letters
    b = llm.belief_from_topk({"B": 0.5})                                # one letter
    assert b[1] == pytest.approx(0.5) and b[0] == pytest.approx(0.5 / 8)  # eight others share the rest


def test_all_nine_named_is_just_renormalised():                         # no unnamed option to spread over
    b = llm.belief_from_topk({c: 0.2 for c in "ABCDEFGHI"})             # sums to 1.8
    assert b == pytest.approx(np.full(9, 1 / 9))                        # equal after renormalising


def test_letters_map_back_to_causes_through_the_option_order():         # reversed order: letter A is the last Must fault
    b = llm.belief_from_topk({"A": 1.0}, order=tuple(range(8, -1, -1)))  # certain of the first-shown option
    assert b[8] == 1.0 and b.sum() == 1.0                               # that option is MUST_FAULTS[8]
    assert MUST_FAULTS[int(np.argmax(b))] == "incast_traffic_network_limitation"  # by name


# ---- retry, fallback, counters ----------------------------------------------------------------------------
class Scripted(llm.LLMProvider):                                        # arm C skeleton with canned replies
    name = "scripted"                                                   # not a real provider

    def __init__(self, replies, **kw):                                  # replies: list of (text, tokens_in, tokens_out)
        super().__init__("scripted-1", **kw)                            # name and counters
        self.replies, self.seen = list(replies), []                     # script and the prompts received

    def _complete(self, messages):                                      # instead of an HTTP call
        self.seen.append(messages)                                      # remember what was sent
        return self.replies.pop(0)                                      # next canned reply


def test_good_reply_costs_one_call():                                   # the normal path
    p = Scripted([('{"A": 0.8, "B": 0.1}', 500, 12)])                   # one valid reply
    b, t_in, t_out, lat = p.belief(TICKET, HISTORY)                     # the ModelArm contract
    assert isinstance(b, np.ndarray) and b.shape == (9,) and b.sum() == pytest.approx(1.0)  # belief over the nine causes
    assert (t_in, t_out) == (500, 12) and isinstance(t_in, int) and isinstance(lat, float)  # token and latency fields
    assert (p.calls, p.api_calls, p.retries, p.parse_failures) == (1, 1, 0, 0)  # counters


def test_retry_once_then_succeed_sums_tokens_and_latency():             # failure on the first reply only
    clock = iter([0.0, 0.25, 1.0, 1.5])                                 # start/end of two model calls
    p = Scripted([("not json", 500, 8), ('{"C": 0.9}', 640, 11)], clock=lambda: next(clock))  # bad then good
    b, t_in, t_out, lat = p.belief(TICKET, HISTORY)                     # the call under test
    assert (t_in, t_out) == (1140, 19)                                  # both attempts are billed
    assert lat == pytest.approx(0.75)                                   # 0.25 s + 0.5 s inside the calls
    assert b[2] == pytest.approx(0.9)                                   # the second reply was used
    assert (p.calls, p.api_calls, p.retries, p.parse_failures) == (1, 2, 1, 0)  # one retry, no failure
    assert [m["role"] for m in p.seen[1]] == ["user", "assistant", "user"]  # the retry shows the bad reply
    assert p.seen[1][1]["content"] == "not json" and "no JSON object" in p.seen[1][2]["content"]  # and why it failed


def test_two_bad_replies_fall_back_to_uniform_and_are_counted():        # the failure is counted, not hidden
    p = Scripted([("nope", 500, 5), ('{"Z": 1}', 640, 6)])              # two unusable replies
    b, t_in, t_out, _ = p.belief(TICKET, HISTORY)                       # the call under test
    assert b == pytest.approx(uniform())                                # no information
    assert (t_in, t_out) == (1140, 11)                                  # both attempts billed
    assert (p.calls, p.api_calls, p.retries, p.parse_failures) == (1, 2, 1, 1)  # one failure counted
    assert p.stats()["parse_failures"] == 1 and p.stats()["tokens_in"] == 1140  # visible in stats()


def test_api_errors_are_not_parse_failures():                           # a dead network must not become a uniform belief
    class Down(Scripted):                                               # provider whose call always fails
        def _complete(self, messages):                                  # instead of an HTTP call
            raise ConnectionError("network down")                       # infrastructure error
    p = Down([])                                                        # nothing scripted
    with pytest.raises(ConnectionError):                                # propagates
        p.belief(TICKET, HISTORY)                                       # the call under test
    assert p.parse_failures == 0 and p.calls == 0                       # nothing recorded


def test_stats_accumulate_over_calls():                                 # totals for the run log
    p = Scripted([('{"A": 1}', 10, 1), ('{"B": 1}', 20, 2)], clock=itertools.count().__next__)  # two good replies
    p.belief(TICKET, []); p.belief(TICKET, HISTORY)                     # two beliefs
    s = p.stats()                                                       # totals
    assert (s["calls"], s["tokens_in"], s["tokens_out"]) == (2, 30, 3)  # summed
    assert s["provider"] == "scripted" and s["model"] == "scripted-1"   # who answered


# ---- Anthropic provider (fake client) ---------------------------------------------------------------------
class FakeClient:                                                       # stands in for anthropic.Anthropic / openai.OpenAI
    def __init__(self, replies):                                        # replies: responses or exceptions, in order
        self.calls, self.replies = [], list(replies)                    # kwargs seen and script
        self.messages = SimpleNamespace(create=self._create)            # anthropic-style entry point
        self.responses = SimpleNamespace(create=self._create)           # openai-style entry point

    def _create(self, **kwargs):                                        # records the request, plays the next reply
        self.calls.append(kwargs)                                       # for assertions
        r = self.replies.pop(0)                                         # next scripted outcome
        if isinstance(r, Exception):                                    # an API error
            raise r                                                     # as the SDK would
        return r                                                        # a response


def anth(text, tin=100, tout=20, create=None, read=None):               # shape of an Anthropic Message (anthropic 1.9.0)
    content = [SimpleNamespace(type="thinking", thinking="hmm"), SimpleNamespace(type="text", text=text)]  # a thinking block comes first
    usage = SimpleNamespace(input_tokens=tin, output_tokens=tout, cache_creation_input_tokens=create, cache_read_input_tokens=read)  # usage fields
    return SimpleNamespace(content=content, usage=usage, stop_reason="end_turn")  # the parts we read


class Rejected(Exception):                                              # an SDK BadRequestError, reduced to what we read
    status_code = 400                                                   # HTTP status carried by APIStatusError


def test_anthropic_request_for_a_model_that_accepts_temperature():      # legacy Sonnet: pinned decoding
    c = FakeClient([anth('{"A": 0.9}')])                                # one good reply
    p = llm.AnthropicProvider("claude-sonnet-4-6", client=c)            # fake client, no network
    p.belief(TICKET, HISTORY)                                           # one belief
    kw = c.calls[0]                                                     # the request
    assert kw["model"] == "claude-sonnet-4-6" and kw["system"] == llm.SYSTEM and kw["max_tokens"] == llm.DEFAULT_MAX_TOKENS  # required parts
    assert kw["messages"] == llm.build_messages(TICKET, HISTORY)        # the arm C prompt
    assert kw["extra_body"] == {"temperature": 0}                       # anthropic 1.x has no temperature argument: it goes in the body
    assert kw["output_config"] == {"effort": "low"}                     # shallow thinking where the knob exists
    assert "temperature" not in kw and p.sampling == "temperature=0"    # not as a keyword argument (the SDK would reject it)


def test_anthropic_request_for_a_model_that_rejects_temperature():      # current Sonnet: any non-default value is a 400
    c = FakeClient([anth('{"A": 0.9}')])                                # one good reply
    p = llm.AnthropicProvider("claude-sonnet-5-5", client=c)            # fake client
    p.belief(TICKET, [])                                                # one belief
    assert "extra_body" not in c.calls[0] and "temperature" not in c.calls[0]  # nothing sent
    assert c.calls[0]["output_config"] == {"effort": "low"} and "provider default" in p.sampling  # effort sent, decoding unpinned and logged as such


def test_anthropic_model_without_effort_knob():                         # Haiku 4.5 has no effort parameter
    c = FakeClient([anth('{"A": 0.9}')])                                # one good reply
    llm.AnthropicProvider("claude-haiku-4-5", client=c).belief(TICKET, [])  # one belief
    assert "output_config" not in c.calls[0] and c.calls[0]["extra_body"] == {"temperature": 0}  # no effort, temperature pinned


def test_anthropic_unknown_model_retries_without_temperature_after_a_400():  # the capability table can go stale
    c = FakeClient([Rejected("temperature is not supported for this model"), anth('{"A": 0.9}'), anth('{"B": 0.9}')])  # 400 then two good replies
    p = llm.AnthropicProvider("claude-future-9", client=c)              # not in the tables: tries to pin
    b, t_in, t_out, _ = p.belief(TICKET, [])                            # first belief
    assert "extra_body" in c.calls[0] and "extra_body" not in c.calls[1]  # resent without the parameter
    assert (t_in, t_out) == (100, 20) and b[0] == pytest.approx(0.9)    # only the successful request is billed
    p.belief(TICKET, [])                                                # second belief
    assert "extra_body" not in c.calls[2] and not p.pin_temperature     # remembered: not even tried again


def test_anthropic_other_errors_propagate():                            # only temperature refusals are absorbed
    c = FakeClient([Rejected("max_tokens: must be greater than 0")])    # a different 400
    p = llm.AnthropicProvider("claude-future-9", client=c)              # would try to pin
    with pytest.raises(Rejected):                                       # not swallowed
        p.belief(TICKET, [])                                            # the call under test


def test_anthropic_usage_fields_and_thinking_blocks():                  # tokens come from the response
    c = FakeClient([anth('{"A": 0.9}', tin=1000, tout=300, create=50, read=25)])  # output includes thinking tokens
    b, t_in, t_out, lat = llm.AnthropicProvider("claude-sonnet-5-5", client=c).belief(TICKET, [])  # one belief
    assert (t_in, t_out) == (1075, 300)                                 # input = fresh + cache write + cache read
    assert b[0] == pytest.approx(0.9) and lat >= 0.0                    # the text block was parsed, the thinking block skipped


def test_anthropic_reply_cut_by_max_tokens_is_a_parse_failure_not_a_crash():  # empty text after a long thought
    empty = SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking="...")], usage=SimpleNamespace(input_tokens=5, output_tokens=2048, cache_creation_input_tokens=None, cache_read_input_tokens=None), stop_reason="max_tokens")  # no text block
    c = FakeClient([empty, anth('{"A": 0.9}')])                         # then a good one
    p = llm.AnthropicProvider("claude-opus-5-5", client=c)              # always-thinking model
    b, *_ = p.belief(TICKET, [])                                        # the retry rescues it
    assert b[0] == pytest.approx(0.9) and p.retries == 1                # one retry used


def test_anthropic_without_the_sdk_says_how_to_install(monkeypatch):    # lazy import, clear message
    monkeypatch.setitem(sys.modules, "anthropic", None)                 # makes `import anthropic` raise ImportError
    with pytest.raises(llm.MissingSDK, match="uv sync --extra llm"):    # actionable
        llm.AnthropicProvider("claude-sonnet-5-5", api_key="x")         # no client given


# ---- OpenAI provider (fake client) ------------------------------------------------------------------------
def oai(text, tin=100, tout=20):                                        # shape of an OpenAI Response (openai 3.22.0)
    return SimpleNamespace(output_text=text, usage=SimpleNamespace(input_tokens=tin, output_tokens=tout))  # the parts we read


def test_openai_reasoning_model_gets_effort_and_no_temperature():       # docs: remove temperature unless effort is none
    c = FakeClient([oai('{"A": 0.9}', 700, 90)])                        # one good reply
    p = llm.OpenAIProvider("gpt-6.1-sol", client=c)                     # fake client
    b, t_in, t_out, _ = p.belief(TICKET, HISTORY)                       # one belief
    kw = c.calls[0]                                                     # the request
    assert kw["model"] == "gpt-6.1-sol" and kw["instructions"] == llm.SYSTEM and kw["input"] == llm.build_messages(TICKET, HISTORY)  # prompt parts
    assert kw["reasoning"] == {"effort": "low"} and "temperature" not in kw and kw["max_output_tokens"] == llm.DEFAULT_MAX_TOKENS  # knobs
    assert (t_in, t_out) == (700, 90) and b[0] == pytest.approx(0.9)    # usage from the response


def test_openai_effort_none_allows_temperature():                       # gpt-6-luna and gpt-6-sol accept effort none
    c = FakeClient([oai('{"A": 0.9}')])                                 # one good reply
    llm.OpenAIProvider("gpt-6-luna", client=c, effort="none").belief(TICKET, [])  # one belief
    assert c.calls[0]["reasoning"] == {"effort": "none"} and c.calls[0]["temperature"] == 0  # pinned


def test_openai_non_reasoning_model_gets_temperature_and_no_reasoning():  # gpt-4.1 family
    c = FakeClient([oai('{"A": 0.9}')])                                 # one good reply
    p = llm.OpenAIProvider("gpt-4.1-mini", client=c)                    # fake client
    p.belief(TICKET, [])                                                # one belief
    assert c.calls[0]["temperature"] == 0 and "reasoning" not in c.calls[0] and p.sampling == "temperature=0"  # pinned, no reasoning knob


def test_openai_temperature_refusal_is_absorbed_once():                 # same safety net as Anthropic
    c = FakeClient([Rejected("Unsupported parameter: 'temperature'"), oai('{"A": 0.9}')])  # 400 then good
    p = llm.OpenAIProvider("gpt-4.1", client=c)                         # expects to pin
    assert p.belief(TICKET, [])[0][0] == pytest.approx(0.9)             # the resend worked
    assert "temperature" in c.calls[0] and "temperature" not in c.calls[1]  # second request has none


# ---- per-call option order (position bias) ---------------------------------------------------------------
class LetterA(llm.LLMProvider):                                         # a model with a pure position bias: always "A: 0.9", whatever the evidence
    name = "letter-a"                                                   # not a real provider

    def __init__(self, **kw):                                           # kw: order=, require_order_seed=, clock=
        super().__init__("letter-a-1", **kw)                            # name, option order and counters
        self.seen = []                                                  # prompts received

    def _complete(self, messages):                                      # instead of an HTTP call
        self.seen.append(messages)                                      # remember what was shown
        return '{"A": 0.9}', 100, 8                                     # the same answer every time


def option_rows(prompt):                                                # the lettered option lines of an arm C prompt
    return [ln for ln in prompt.splitlines() if len(ln) > 3 and ln[0] in "ABCDEFGHI" and ln[1:3] == ". "]  # "A. sentence" ... "I. sentence"


def test_position_biased_model_puts_its_0_9_on_whichever_fault_was_shown_first():  # the mapping back is exact
    p = LetterA()                                                       # a model that always says A
    for step in range(30):                                              # thirty steps of one incident
        b = p.belief(TICKET, HISTORY, order_seed=(1007, step))[0]       # shuffled options, letters assigned to the shuffle
        first = p.last_call["order"][0]                                 # index in MUST_FAULTS of the fault shown as A
        assert b[first] == pytest.approx(0.9)                           # the 0.9 sits on that fault, not on dns_service_down
        assert np.delete(b, first) == pytest.approx(np.full(8, 0.1 / 8))  # the left-over mass is spread evenly over the other eight
        assert f"A. {mt.OPTION_TEXT[first]}" in p.seen[-1][0]["content"]  # and the prompt did show that fault's sentence as option A


def test_mapping_is_exact_for_a_known_permutation():                    # every letter goes back to its own fault
    order = (4, 5, 2, 6, 3, 8, 7, 0, 1)                                 # letter A shows fault 4, B fault 5, C fault 2, ... I fault 1
    p = Scripted([('{"C": 0.6, "A": 0.25, "F": 0.1}', 300, 20)], order=order)  # the model names the letters C, A and F
    b = p.belief(TICKET, HISTORY)[0]                                    # no seed: the provider's fixed order
    assert p.last_call["order"] == order                                # logged
    assert [round(float(b[f]), 4) for f in (2, 4, 8)] == [0.6, 0.25, 0.1]  # C -> fault 2, A -> fault 4, F -> fault 8
    assert [r[3:] for r in option_rows(p.seen[0][0]["content"])] == [mt.OPTION_TEXT[i] for i in order]  # and the prompt listed them in that order


def test_each_call_shows_the_options_in_the_logged_order_drawn_from_numpy():  # the record is the truth about what the model saw
    p = LetterA()                                                       # a model that always says A
    p.belief(TICKET, HISTORY, order_seed=42)                            # an integer seed
    order = p.last_call["order"]                                        # what the runner will log
    assert order == tuple(int(i) for i in np.random.default_rng(42).permutation(9))  # numpy's Generator, seeded by the argument
    rows = option_rows(p.seen[-1][0]["content"])                        # the option lines the model read
    assert [r[0] for r in rows] == list("ABCDEFGHI") and [r[3:] for r in rows] == [mt.OPTION_TEXT[i] for i in order]  # letters in order, sentences permuted


def test_same_seed_same_order_and_no_seed_means_the_fixed_order():      # reproducible, and independent of the evidence
    a, b = LetterA(), LetterA()                                         # two providers
    a.belief(TICKET, HISTORY, order_seed=(5, 2))                        # with evidence
    b.belief(TICKET, [], order_seed=(5, 2))                             # without evidence
    assert a.last_call["order"] == b.last_call["order"]                 # the seed alone decides
    assert a.last_call["order_seed"] == (5, 2)                          # and is logged as given
    a.belief(TICKET, HISTORY)                                           # no seed
    assert a.last_call["order"] == tuple(range(9)) and a.last_call["order_seed"] is None  # MUST_FAULTS order, as in the dry runs


def test_random_order_turns_position_bias_into_noise_across_incidents():  # why the order is shuffled
    fixed, shuffled = LetterA(), LetterA()                              # the same biased model twice
    mean_fixed = np.mean([fixed.belief(TICKET, HISTORY)[0] for _ in range(300)], axis=0)  # fixed order: A is always dns_service_down
    mean_shuffled = np.mean([shuffled.belief(TICKET, HISTORY, order_seed=(1000 + k, 1))[0] for k in range(2000)], axis=0)  # a new order per incident
    assert mean_fixed[0] == pytest.approx(0.9) and mean_fixed[1:].max() < 0.02  # the bias piles onto one fault
    assert np.abs(mean_shuffled - 1 / 9).max() < 0.03                   # shuffled: it averages out to an even 1/9 per fault


def test_result_runs_can_refuse_a_call_without_order_seed():            # forgetting the seed must not go unnoticed
    p = LetterA(require_order_seed=True)                                # the setting for result runs
    with pytest.raises(ValueError, match="order_seed is required"):     # refused
        p.belief(TICKET, HISTORY)                                       # the call under test
    assert p.calls == 0                                                 # nothing was sent or recorded
    assert p.belief(TICKET, HISTORY, order_seed=(1, 1))[0].sum() == pytest.approx(1.0)  # with a seed it works


def test_the_retry_shows_the_same_option_order():                       # the correction turn must not reshuffle
    p = Scripted([("junk", 5, 1), ('{"A": 0.9}', 6, 1)])                # a bad reply, then a good one
    b = p.belief(TICKET, HISTORY, order_seed=3)[0]                      # shuffled options
    assert p.seen[1][0] == p.seen[0][0]                                 # same first user message on the retry
    assert p.last_call["retried"] and b[p.last_call["order"][0]] == pytest.approx(0.9)  # letter A still means the same fault


def test_last_call_record_has_what_the_runner_logs():                   # provider.last_call
    p = LetterA()                                                       # a model that always says A
    assert p.last_call == {}                                            # nothing before the first call
    p.belief(TICKET, HISTORY, order_seed=(9, 4))                        # one call
    c = p.last_call                                                     # its record
    assert set(c) == {"order", "order_seed", "tokens_in", "tokens_out", "latency_s", "api_calls", "retried", "parse_failed", "sampling"}  # the fields
    assert c["order_seed"] == (9, 4) and sorted(c["order"]) == list(range(9)) and isinstance(c["order"], tuple)  # permutation and seed
    assert (c["tokens_in"], c["tokens_out"], c["api_calls"], c["retried"], c["parse_failed"]) == (100, 8, 1, False, False)  # usage of this call
    json.dumps(c)                                                       # plain data: the runner can write it to its log


def test_last_call_logs_the_decoding_actually_used():                   # what provider.sampling says instead of temperature 0
    p = llm.AnthropicProvider("claude-sonnet-5-5", client=FakeClient([anth('{"A": 0.9}')]))  # a model that rejects temperature
    p.belief(TICKET, [], order_seed=1)                                  # one call
    assert p.last_call["sampling"] == p.sampling == "provider default (model rejects temperature)"  # logged, not "temperature=0"
    q = llm.AnthropicProvider("claude-sonnet-4-6", client=FakeClient([anth('{"A": 0.9}')]))  # a model that accepts it
    q.belief(TICKET, [], order_seed=1)                                  # one call
    assert q.last_call["sampling"] == "temperature=0"                   # pinned
    r = llm.AnthropicProvider("claude-future-9", client=FakeClient([Rejected("temperature is not supported"), anth('{"A": 0.9}')]))  # tried, then refused
    r.belief(TICKET, [], order_seed=1)                                  # one call
    assert r.last_call["sampling"].startswith("provider default")       # the log says what was really used
    o = llm.OpenAIProvider("gpt-6.1-sol", client=FakeClient([oai('{"A": 0.9}')]))  # a reasoning model
    o.belief(TICKET, [], order_seed=1)                                  # one call
    assert o.last_call["sampling"] == "provider default (reasoning models take no temperature)"  # same idea at OpenAI
    assert llm.MockProvider(oracle).sampling.startswith("mock")         # the mock never claims a decoding mode


def test_vendor_requests_carry_the_permuted_prompt():                   # the SDK call sees the shuffled options
    anthropic_p = llm.AnthropicProvider("claude-sonnet-5-5", client=FakeClient([anth('{"A": 0.9}')]))  # Anthropic with a fake client
    openai_p = llm.OpenAIProvider("gpt-6.1-sol", client=FakeClient([oai('{"A": 0.9}')]))  # OpenAI with a fake client
    for provider, field in ((anthropic_p, "messages"), (openai_p, "input")):  # where each vendor takes the conversation
        b = provider.belief(TICKET, HISTORY, order_seed=(5, 1))[0]      # shuffled call
        order = mt.order_from_seed((5, 1))                              # the order numpy gives for that seed
        assert provider.client.calls[0][field] == llm.build_messages(TICKET, HISTORY, order)  # prompt built for that order
        assert provider.last_call["order"] == order and b[order[0]] == pytest.approx(0.9)  # and the answer was mapped back through it


def test_mock_belief_does_not_depend_on_the_option_order():             # the permutation is invisible at the cause level
    typed = llm.MockProvider(oracle, top_k=None)                        # arm D style: a full two-decimal distribution
    base = typed.belief(TICKET, HISTORY)[0]                             # fixed order
    for k in range(20):                                                 # twenty shuffles
        assert typed.belief(TICKET, HISTORY, order_seed=(3, k))[0] == pytest.approx(base)  # exactly the same
    top3 = llm.MockProvider(oracle)                                     # arm C style: top-3 plus even spread
    base3 = top3.belief(TICKET, HISTORY)[0]                             # fixed order
    for k in range(20):                                                 # twenty shuffles
        b = top3.belief(TICKET, HISTORY, order_seed=(3, k))[0]          # shuffled
        assert b.argmax() == base3.argmax() == 0 and b == pytest.approx(base3, abs=0.02)  # only tie-breaking among equal causes moves, by rounding
    certain = llm.MockProvider(lambda t, h: np.eye(9)[5] + 1e-9)        # an oracle sure of fault 5
    for k in range(10):                                                 # ten shuffles
        assert certain.belief(TICKET, HISTORY, order_seed=k)[0].argmax() == 5  # the letters change, the fault does not
    assert sorted(certain.last_call["order"]) == list(range(9)) and certain.last_call["order_seed"] == 9  # the mock logs the order too


# ---- mock and the results guard ---------------------------------------------------------------------------
def oracle(ticket, history):                                            # a belief that favours the first cause once a test has run
    w = np.ones(9)                                                      # flat start
    if history:                                                         # after one observation
        w[0] = 6.0                                                      # dns_service_down
    return w                                                            # unnormalised weights are allowed


def test_mock_is_deterministic_and_returns_the_four_values():           # seeded, no clock, no network
    a = llm.MockProvider(oracle, noise=0.3, seed=11).belief(TICKET, HISTORY)  # first run
    b = llm.MockProvider(oracle, noise=0.3, seed=11).belief(TICKET, HISTORY)  # second run, new object
    assert a[0] == pytest.approx(b[0]) and a[1:] == b[1:]               # identical
    belief, t_in, t_out, lat = a                                        # the contract
    assert belief.shape == (9,) and belief.sum() == pytest.approx(1.0) and isinstance(t_in, int) and isinstance(t_out, int) and isinstance(lat, float)  # types
    assert t_in > 100 and t_out > 0                                     # sizes come from the real prompt and reply
    c = llm.MockProvider(oracle, noise=0.3, seed=12).belief(TICKET, HISTORY)  # another seed
    assert not np.allclose(a[0], c[0])                                  # noise differs with the seed


def test_mock_sharpening_is_controlled():                               # >1 overconfident, <1 underconfident
    flat = llm.MockProvider(oracle, sharpen=0.5).belief(TICKET, HISTORY)[0]  # tempered
    base = llm.MockProvider(oracle, sharpen=1.0).belief(TICKET, HISTORY)[0]  # as the oracle says
    sharp = llm.MockProvider(oracle, sharpen=3.0).belief(TICKET, HISTORY)[0]  # sharpened
    assert flat.max() < base.max() < sharp.max()                        # monotone in the power


def test_mock_speaks_through_the_real_parser_so_it_has_arm_c_shape():   # top-3 plus even spread
    b = llm.MockProvider(oracle).belief(TICKET, HISTORY)[0]             # a belief
    unnamed = np.sort(b)[:6]                                            # six smallest values
    assert np.ptp(unnamed) < 0.01                                       # the six unnamed letters share the leftover (within rounding)


def test_mock_typed_form_is_a_rounded_full_distribution():              # how arm D's mock reports
    b = llm.MockProvider(oracle, top_k=None).belief(TICKET, HISTORY)[0]  # typed form
    assert b.sum() == pytest.approx(1.0) and b.argmax() == 0            # a distribution favouring the first cause


def test_mock_rejects_a_bad_oracle():                                   # fail loudly
    with pytest.raises(ValueError):                                     # wrong length
        llm.MockProvider(lambda t, h: [1, 2, 3]).belief(TICKET, [])     # three weights instead of nine


def test_mock_cannot_label_a_results_row_without_allow_mock():          # the guard
    m = llm.MockProvider(oracle)                                        # a mock
    with pytest.raises(llm.MockNotAllowed):                             # refused
        m.result_tag()                                                  # default allow_mock=False
    with pytest.raises(llm.MockNotAllowed):                             # refused through the free function too
        llm.results_tag(m)                                              # same rule
    assert m.result_tag(allow_mock=True) == "mock:mock-1"               # allowed only when asked, and still marked as mock
    with pytest.raises(llm.MockNotAllowed):                             # plain strings are checked as well
        llm.check_provider_column("mock")                               # a CSV writer would call this
    with pytest.raises(llm.MockNotAllowed):                             # including the tagged form
        llm.check_provider_column("mock:mock-1")                        # same rule
    assert llm.check_provider_column("anthropic:claude-sonnet-5-5") == "anthropic:claude-sonnet-5-5"  # real providers pass
    assert llm.check_provider_column("mock", allow_mock=True) == "mock"  # explicit flag


def test_real_providers_have_ordinary_tags():                           # what a results row carries
    p = llm.AnthropicProvider("claude-sonnet-5-5", client=FakeClient([]))  # fake client
    assert p.result_tag() == "anthropic:claude-sonnet-5-5" and not p.is_mock  # no flag needed
    assert llm.OpenAIProvider("gpt-6.1-sol", client=FakeClient([])).result_tag() == "openai:gpt-6.1-sol"  # same for OpenAI


# ---- factory, environment, .gitignore ---------------------------------------------------------------------
def test_factory_without_keys_refuses_unless_mock_is_allowed():         # results can never silently come from the mock
    with pytest.raises(llm.MissingKey, match="allow_mock"):             # tells how to dry-run
        llm.make_llm_provider(env={}, dotenv=False)                     # no keys
    with pytest.raises(ValueError):                                     # the mock needs an oracle
        llm.make_llm_provider(env={}, dotenv=False, allow_mock=True)    # no oracle given
    m = llm.make_llm_provider(env={}, dotenv=False, allow_mock=True, oracle=oracle)  # explicit dry run
    assert m.is_mock and m.name == "mock"                               # a mock


def test_the_same_call_works_with_and_without_keys():                   # the dry-run code needs no edit when keys arrive
    kw = dict(allow_mock=True, oracle=oracle, mock_options={"sharpen": 2.0, "seed": 1}, dotenv=False)  # what a dry-run script passes
    mock = llm.make_llm_provider(env={}, **kw)                          # no keys
    assert mock.is_mock and mock.sharpen == 2.0 and mock.seed == 1      # options reached the mock
    real = llm.make_llm_provider(env={"ANTHROPIC_API_KEY": "k", "ND_LLM_MODEL": "claude-sonnet-5-5"}, client=FakeClient([]), **kw)  # keys arrive
    assert isinstance(real, llm.AnthropicProvider) and not real.is_mock  # a real provider, mock options ignored


def test_factory_picks_the_vendor_from_the_keys():                      # "switch to the real APIs when keys appear"
    env = {"ANTHROPIC_API_KEY": "sk-ant-x", "ND_LLM_MODEL": "claude-sonnet-5-5", "ND_LLM_EFFORT": "medium"}  # only Anthropic
    p = llm.make_llm_provider(env=env, dotenv=False, client=FakeClient([]))  # fake client, no network
    assert isinstance(p, llm.AnthropicProvider) and p.effort == "medium"  # Anthropic, effort from the environment
    both = {**env, "OPENAI_API_KEY": "sk-x"}                            # both keys present
    assert isinstance(llm.make_llm_provider(env=both, dotenv=False, client=FakeClient([])), llm.AnthropicProvider)  # Anthropic wins by default
    both["ND_LLM_PROVIDER"] = "openai"                                  # explicit choice
    assert isinstance(llm.make_llm_provider(env=both, dotenv=False, client=FakeClient([])), llm.OpenAIProvider)  # honoured
    only_openai = {"OPENAI_API_KEY": "sk-x", "ND_LLM_MODEL": "gpt-6.1-sol"}  # only OpenAI
    assert isinstance(llm.make_llm_provider(env=only_openai, dotenv=False, client=FakeClient([])), llm.OpenAIProvider)  # picked automatically


def test_factory_demands_an_explicit_model_and_a_matching_key():        # the model is an experimental variable
    with pytest.raises(llm.MissingKey, match="ND_LLM_MODEL"):           # no silent default
        llm.make_llm_provider(env={"ANTHROPIC_API_KEY": "k"}, dotenv=False, client=FakeClient([]))  # key but no model
    with pytest.raises(llm.MissingKey, match="OPENAI_API_KEY"):         # chosen vendor without its key
        llm.make_llm_provider(env={"ND_LLM_PROVIDER": "openai", "ANTHROPIC_API_KEY": "k", "ND_LLM_MODEL": "m"}, dotenv=False, client=FakeClient([]))  # mismatch
    with pytest.raises(ValueError):                                     # typo guard
        llm.make_llm_provider(env={"ND_LLM_PROVIDER": "claude"}, dotenv=False)  # not a provider name


def test_dotenv_parsing_and_precedence(tmp_path, monkeypatch):          # a repo-root .env works, the shell wins
    f = tmp_path / ".env"                                               # a throw-away file
    f.write_text("# comment\nANTHROPIC_API_KEY='sk-ant-file'\nexport ND_LLM_MODEL=claude-haiku-4-5 # trailing\n\nbad line\nOPENAI_API_KEY=\"sk-oa\"\n")  # mixed styles
    assert llm.read_dotenv(f) == {"ANTHROPIC_API_KEY": "sk-ant-file", "ND_LLM_MODEL": "claude-haiku-4-5", "OPENAI_API_KEY": "sk-oa"}  # parsed
    assert llm.read_dotenv(tmp_path / "missing") == {}                  # no file, no keys
    monkeypatch.setattr(llm, "REPO_ROOT", tmp_path)                     # point the loader at the throw-away folder
    monkeypatch.setenv("ND_LLM_MODEL", "from-shell")                    # the shell sets one of the variables
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ND_LLM_PROVIDER", "ND_LLM_EFFORT"):  # clear anything a developer's shell may set
        monkeypatch.delenv(name, raising=False)                         # so the test sees only the file and ND_LLM_MODEL
    e = llm.effective_env()                                             # shell plus file
    assert e["ANTHROPIC_API_KEY"] == "sk-ant-file" and e["ND_LLM_MODEL"] == "from-shell"  # file fills gaps, shell wins
    p = llm.make_llm_provider(client=FakeClient([]))                    # factory reads the same view
    assert p.model == "from-shell"                                      # shell value used, key from the file


def test_key_status_never_contains_values():                            # safe to print
    st = llm.key_status(env={"ANTHROPIC_API_KEY": "sk-ant-secret"}, dotenv=False)  # one key set
    assert st["ANTHROPIC_API_KEY"] is True and st["OPENAI_API_KEY"] is False  # booleans only
    assert "sk-ant-secret" not in repr(st)                              # the secret is nowhere


def test_gitignore_keeps_env_files_out_of_git():                        # keys must never be committed
    lines = (REPO / ".gitignore").read_text().splitlines()              # the repository's ignore file
    assert ".env" in [ln.strip() for ln in lines]                       # .env is ignored at any depth


# ---- prices and cost --------------------------------------------------------------------------------------
def test_price_table_is_dated_sourced_and_sane():                       # cost/model.py relies on it
    assert llm.PRICE_DATE == "2026-10-14" and set(p for p, _ in llm.PRICES) <= set(llm.PRICE_SOURCES)  # every provider has a source
    for url in llm.PRICE_SOURCES.values():                              # each source is a link
        assert url.startswith("https://")                               # checkable
    for (prov, model), (p_in, p_out) in llm.PRICES.items():             # every entry
        assert p_in > 0 and p_out >= 0, (prov, model)                   # input costs something, output may be free (Jev)


def test_cost_arithmetic():                                             # tokens times price per million
    assert llm.cost_usd("anthropic", "claude-haiku-5-5", 1_000_000, 1_000_000) == pytest.approx(0.60)  # 0.10 + 0.50
    assert llm.cost_usd("anthropic", "claude-sonnet-5-5", 7000, 200) == pytest.approx(7000 * 2 / 1e6 + 200 * 10 / 1e6)  # 0.014 + 0.002
    assert llm.cost_usd("jev", "jev-1.13.0", 1_000_000, 5_000_000) == pytest.approx(0.042)  # output is free
    assert llm.price_per_mtok("anthropic", "claude-haiku-4-5-20251001") == (1.0, 5.0)  # dated snapshot id resolves to the alias
    with pytest.raises(KeyError, match="no price"):                     # unknown models never cost zero
        llm.price_per_mtok("anthropic", "claude-unknown-1")             # the call under test


def test_price_entry_has_the_shape_of_the_cost_constants_file():        # cost/constants_v1.json providers.<name>
    e = llm.price_entry("anthropic", "claude-sonnet-5-5")               # one model's block
    src = "https://platform.claude.com/docs/en/about-claude/pricing (model claude-sonnet-5-5)"  # source plus the model the numbers belong to
    assert e == {"usd_per_mtok_in": 2.0, "usd_per_mtok_out": 10.0, "price_date": "2026-10-14", "source": src}  # the four keys agent_cost reads
    assert llm.price_entry("jev", "jev-1.13.0")["usd_per_mtok_out"] == 0.0  # Jev's output is free
    with pytest.raises(KeyError):                                       # unknown models never get an entry
        llm.price_entry("anthropic", "claude-unknown-1")                # the call under test


def test_incident_token_arithmetic():                                   # input grows with the square of the number of calls
    assert llm.incident_tokens(5, 900, 250, 40) == (5 * 900 + 250 * 10, 5 * 40)  # 4500 + 2500 in, 200 out
    assert llm.incident_tokens(1, 900, 250, 40) == (900, 40)            # one call, no observations yet
    rows = llm.cost_table(5, 900, 250, 40)                              # 100 incidents at every price
    assert [r[2] for r in rows] == sorted(r[2] for r in rows) and len(rows) == len(llm.PRICES)  # cheapest first, all models
