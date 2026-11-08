"""Local-model arms C and D: verbal and log-probability providers, belief cache, factory, agent cost, E4 wiring. Offline: every transport is a fake."""
import json                                                                                             # cache lines and payloads are JSON
import math                                                                                             # exp() of log-probabilities

import numpy as np                                                                                      # belief vectors
import pytest                                                                                           # fixtures, raises

from agent import llm                                                                                   # shared prompt, parser, tag guard
from agent import local                                                                                 # module under test
from agent import model_text as mt                                                                      # option text shared with the prompts
from agent.arms import ModelArm                                                                         # arms C and D
from agent.runner import run_incident                                                                   # the place where the agent's own cost is computed
from contracts import MUST_FAULTS                                                                       # the nine causes
from cost.model import CostModel                                                                        # cost model with a price list
from experiments.e4_replay import main as e4_main, run_e4                                               # E4 under test
from agent_synth import CONSTANTS, ExtendedResult, FakeProvider, ScriptedEnv, TOOLS, build_world, make_model  # synthetic world

N = len(MUST_FAULTS)                                                                                    # nine causes
LETTERS = "ABCDEFGHI"                                                                                   # option letters
TICKET = "inet_ok\n;; communications error to 10.200.0.2#53: connection refused\n---\ncode=000 dns=0.000000"  # a ticket text
HISTORY = [("tc_services", "tc -s qdisc show dev eth0", "qdisc netem 1: root delay 300ms", "lb_shaping")]  # tool, command, raw output, label
PERM = (2, 0, 1, 3, 4, 5, 6, 7, 8)                                                                      # letter A shows cause 2, B cause 0, C cause 1


# ---- fakes ------------------------------------------------------------------------------------------------
def chat(content, prompt_tokens=100, completion_tokens=20):                                             # reply text, usage -> OpenAI-style response
    """An OpenAI-compatible chat completion carrying `content` and a usage block."""
    body = {"choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]}  # one choice
    if prompt_tokens is not None:                                                                       # usage may be absent on some servers
        body["usage"] = {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}        # token counts
    return body                                                                                         # the dict a server would send


def logprob_reply(entries, prompt_tokens=100):                                                          # [(token, logprob)] -> OpenAI-style logprobs response
    """A chat completion whose first answer token carries the given top_logprobs."""
    top = [{"token": t, "logprob": lp, "bytes": None} for t, lp in entries]                             # alternatives for the first token
    first = {"token": entries[0][0], "logprob": entries[0][1], "bytes": None, "top_logprobs": top}      # the first generated token
    return {"choices": [{"index": 0, "message": {"role": "assistant", "content": entries[0][0]}, "logprobs": {"content": [first]}}],  # reply
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 1}}                          # usage


class Wire:                                                                                             # scripted transport
    """Records (base_url, payload, timeout) of every call and plays the scripted replies in order (the last one repeats)."""

    def __init__(self, *replies):                                                                       # replies: dicts or exceptions
        self.replies, self.calls = list(replies), []                                                    # script and log

    def __call__(self, base_url, payload, timeout):                                                     # same signature as agent.local.post_chat
        self.calls.append((base_url, payload, timeout))                                                 # remember the call
        step = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]                        # the last reply repeats
        if isinstance(step, Exception):                                                                 # a scripted failure
            raise step                                                                                  # as urllib would
        return step                                                                                     # the response dict


class Ticker:                                                                                           # fake clock
    """Every reading is `step` seconds after the previous one, so one start/stop pair around a call measures `step`."""

    def __init__(self, step=0.5):                                                                       # seconds per reading
        self.t, self.step = 0.0, step                                                                   # current reading, increment

    def __call__(self):                                                                                 # no arguments -> next reading
        self.t += self.step                                                                             # time passes
        return self.t                                                                                   # seconds


def verbal(wire, **kw):                                                                                 # transport -> LocalVerbalProvider on a ticking clock
    """A verbal provider on a fake transport and a fake clock."""
    return local.LocalVerbalProvider("qwen-test", transport=wire, clock=Ticker(), **kw)                 # arm C substitute


def typed(wire, **kw):                                                                                  # transport -> LocalTypedProvider on a ticking clock
    """A typed (log-probability) provider on a fake transport and a fake clock."""
    return local.LocalTypedProvider("qwen-test", transport=wire, clock=Ticker(), **kw)                  # arm D substitute


GOOD = '{"A": 0.6, "B": 0.3, "C": 0.1}'                                                                 # a usable verbalised top-3
TOP = [(" A", -0.5), ("A", -1.5), ("B", -2.0), ("C", -3.0), ("the", -0.1), ("a", -0.2), ("J", -0.3), ("AB", -4.0)]  # tokens of a first answer token


# ---- arm C substitute: verbal -------------------------------------------------------------------------------
def test_verbal_sends_the_chat_payload_and_the_arm_c_prompt():                                          # request shape and prompt
    wire = Wire(chat(GOOD))                                                                             # one good reply
    p = verbal(wire, seed=7, max_tokens=300, timeout=9.0, base_url="http://box:1/v1")                   # explicit settings
    p.order = PERM                                                                                      # fixed option order for this call
    p.belief(TICKET, HISTORY)                                                                           # one belief
    base, payload, timeout = wire.calls[0]                                                              # what was sent
    assert base == "http://box:1/v1" and timeout == 9.0                                                 # target and timeout passed on
    assert payload["model"] == "qwen-test" and payload["temperature"] == 0 and payload["seed"] == 7     # pinned decoding
    assert payload["max_tokens"] == 300 and payload["stream"] is False                                  # budget, no streaming
    expected = llm.build_messages(TICKET, HISTORY, PERM)                                                # the shared arm C prompt
    assert payload["messages"][-len(expected):] == expected                                             # same words as the other arm C providers


def test_verbal_belief_is_the_arm_c_belief_in_the_shown_order():                                        # parsing and order mapping
    p = verbal(Wire(chat(GOOD)))                                                                        # one good reply
    p.order = PERM                                                                                      # letter A shows cause 2
    belief, t_in, t_out, latency = p.belief(TICKET, HISTORY)                                            # one belief
    want = llm.belief_from_topk(llm.parse_topk(GOOD), PERM)                                             # the reference computation
    assert belief == pytest.approx(want) and belief.shape == (N,) and belief.sum() == pytest.approx(1.0)  # a distribution
    assert belief[2] == pytest.approx(0.6) and belief[0] == pytest.approx(0.3) and belief[1] == pytest.approx(0.1)  # A, B, C mapped through the order
    assert (t_in, t_out) == (100, 20) and latency == pytest.approx(0.5)                                 # usage and one timed call


def test_verbal_uses_the_order_seed_like_the_other_providers():                                         # order_seed is the ModelArm contract
    p = verbal(Wire(chat(GOOD)))                                                                        # one good reply
    belief, *_ = p.belief(TICKET, HISTORY, order_seed=(5, 2))                                           # shuffled options for this call
    order = p.last_call["order"]                                                                        # the permutation that was used
    assert tuple(order) == mt.draw_order((5, 2))[0]                                                     # drawn exactly as agent.model_text draws it
    assert belief == pytest.approx(llm.belief_from_topk(llm.parse_topk(GOOD), order))                   # mapped back through it


def test_verbal_retries_once_with_a_correction_and_sums_usage_and_latency():                            # one retry on a parse error
    bad = "I think it is the DNS."                                                                      # no JSON in it
    wire = Wire(chat(bad, 100, 20), chat(GOOD, 130, 25))                                                # bad first, good second
    p = verbal(wire)                                                                                    # provider
    belief, t_in, t_out, latency = p.belief(TICKET, HISTORY)                                            # one belief
    assert len(wire.calls) == 2 and (t_in, t_out) == (230, 45) and latency == pytest.approx(1.0)        # both calls counted
    try:                                                                                                # the reason the parser gives
        llm.parse_topk(bad)                                                                             # fails
    except llm.ParseError as err:                                                                       # expected
        reason = str(err)                                                                               # shown to the model
    first = llm.build_messages(TICKET, HISTORY, p.last_call["order"])                                   # first prompt
    assert wire.calls[1][1]["messages"][-3:] == llm.add_correction(first, bad, reason)[-3:]             # the retry shows the bad reply and why
    assert belief.sum() == pytest.approx(1.0)                                                           # usable result


def test_verbal_falls_back_to_uniform_and_counts_it_when_the_second_reply_is_also_unusable():       # same rule as the API arm C provider
    wire = Wire(chat("nope"), chat("still nope"))                                                       # two bad replies
    provider = verbal(wire)                                                                             # arm C on the fake server
    belief = provider.belief(TICKET, HISTORY)[0]                                                        # no error: "no information"
    assert belief == pytest.approx([1.0 / len(belief)] * len(belief))                                   # uniform over the nine causes
    assert provider.parse_failures == 1 and provider.last_call["parse_failed"] is True                  # counted and logged
    assert len(wire.calls) == 2                                                                         # exactly one retry, not more
    assert issubclass(local.LocalError, RuntimeError)                                                   # documented base class


def test_verbal_counts_zero_tokens_when_the_server_sends_no_usage():                                    # usage is optional
    p = verbal(Wire(chat(GOOD, prompt_tokens=None)))                                                    # no usage block
    _, t_in, t_out, _ = p.belief(TICKET, HISTORY)                                                       # one belief
    assert (t_in, t_out) == (0, 0)                                                                      # zero, not an error


def test_verbal_identity_sampling_tag_and_records():                                                    # labels and bookkeeping
    p = verbal(Wire(chat(GOOD)), seed=3)                                                                # seed 3
    assert p.sampling == "temperature=0, seed=3" and p.tag == "local:qwen-test"                         # documented strings
    assert p.is_mock is False and p.result_tag() == "local:qwen-test"                                   # a fake transport does not make it a mock
    assert llm.results_tag(p) == "local:qwen-test" and llm.check_provider_column(p.tag) == p.tag        # the results guard accepts it
    p.belief(TICKET, HISTORY)                                                                           # one call
    rec = p.last_call                                                                                   # record of the call
    assert rec["model"] == "qwen-test" and rec["sampling"] == p.sampling                                # who and how
    assert rec["tokens_in"] == 100 and rec["tokens_out"] == 20 and rec["latency_s"] == pytest.approx(0.5)  # usage and time
    json.dumps(rec, default=str)                                                                        # loggable
    st = p.stats()                                                                                      # totals
    assert st["calls"] == 1 and st["tokens_in"] == 100 and st["tokens_out"] == 20 and st["model"] == "qwen-test"  # counters


def test_default_transport_is_post_chat_looked_up_at_call_time(monkeypatch):                            # no transport given -> agent.local.post_chat
    wire = Wire(chat(GOOD))                                                                             # fake replacement
    monkeypatch.setattr(local, "post_chat", wire)                                                       # patch the module function
    local.LocalVerbalProvider("m", clock=Ticker()).belief(TICKET, HISTORY)                              # no transport argument
    assert wire.calls[0][0] == local.DEFAULT_BASE_URL == "http://127.0.0.1:11434/v1"                    # default Ollama address


# ---- arm D substitute: one letter, belief from log-probabilities ------------------------------------------------
def test_typed_sends_a_one_token_logprob_request_with_the_same_evidence():                              # request shape and prompt
    wire = Wire(logprob_reply(TOP))                                                                     # one reply
    p = typed(wire, seed=4, top_logprobs=20)                                                            # settings
    p.order = PERM                                                                                      # fixed order
    p.belief(TICKET, HISTORY)                                                                           # one belief
    _, payload, _ = wire.calls[0]                                                                       # what was sent
    assert payload["model"] == "qwen-test" and payload["temperature"] == 0 and payload["seed"] == 4     # pinned decoding
    assert payload["max_tokens"] == 1 and payload["logprobs"] is True and payload["top_logprobs"] == 20  # one token, with alternatives
    text = "\n".join(m["content"] for m in payload["messages"])                                         # everything the model reads
    assert mt.state_text(TICKET, HISTORY) in text                                                       # same evidence as arm C
    assert all(line in text for line in mt.option_lines(PERM))                                          # same lettered options, same order
    assert "one option letter" in text.lower()                                                          # asks for a single letter
    assert "JSON" not in text                                                                           # not the verbalised-probability format


def test_typed_belief_sums_probabilities_of_option_letters_and_maps_the_order():                        # the log-probability belief
    p = typed(Wire(logprob_reply(TOP)))                                                                 # one reply
    p.order = PERM                                                                                      # letter A shows cause 2
    belief, t_in, t_out, latency = p.belief(TICKET, HISTORY)                                            # one belief
    raw = {"A": math.exp(-0.5) + math.exp(-1.5), "B": math.exp(-2.0), "C": math.exp(-3.0)}              # " A" and "A" add up; the rest is ignored
    total = sum(raw.values())                                                                           # normaliser
    assert belief[2] == pytest.approx(raw["A"] / total) and belief[0] == pytest.approx(raw["B"] / total)  # A and B through the order
    assert belief[1] == pytest.approx(raw["C"] / total)                                                 # C through the order
    assert belief.sum() == pytest.approx(1.0) and np.count_nonzero(belief) == 3                         # absent letters get exactly zero
    assert (t_in, t_out) == (100, 1) and latency == pytest.approx(0.5)                                  # usage and time


def test_typed_ignores_lowercase_multi_letter_and_non_option_tokens():                                  # only exact uppercase option letters count
    p = typed(Wire(logprob_reply([("B", -1.0), ("b", -0.1), ("AB", -0.1), ("J", -0.1), ("Z", -0.1), ("\n", -0.1), ("1", -0.1)])))  # one real letter
    belief, *_ = p.belief(TICKET, HISTORY)                                                              # fixed order
    assert belief[1] == pytest.approx(1.0) and np.count_nonzero(belief) == 1                            # all mass on B, shown with cause 1


def test_typed_raises_local_error_without_any_option_letter():                                          # nothing usable in the top tokens
    with pytest.raises(local.LocalError, match="(?i)option|letter"):                                    # clear message
        typed(Wire(logprob_reply([("The", -0.1), ("K", -0.5), ("J", -1.0)]))).belief(TICKET, HISTORY)   # no letter A to I


@pytest.mark.parametrize("choice", [{"message": {"content": "A"}}, {"message": {"content": "A"}, "logprobs": None},  # no logprobs at all, or null
                                    {"message": {"content": "A"}, "logprobs": {"content": []}}])       # or an empty token list
def test_typed_raises_local_error_when_the_server_sent_no_logprobs(choice):                             # servers that ignore logprobs
    with pytest.raises(local.LocalError, match="(?i)logprob"):                                          # clear message
        typed(Wire({"choices": [choice], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})).belief(TICKET, HISTORY)  # try


def test_typed_identity_sampling_tag_and_raw_probabilities():                                           # labels and record
    p = typed(Wire(logprob_reply(TOP)), seed=0)                                                         # seed 0
    assert p.sampling == "temperature=0, seed=0" and p.tag == "local-logprob:qwen-test"                 # documented strings
    assert p.is_mock is False and p.result_tag() == "local-logprob:qwen-test"                           # not a mock
    assert llm.results_tag(p) == p.tag and llm.check_provider_column(p.tag) == p.tag                    # the results guard accepts it
    assert not p.tag.lower().startswith("mock") and not p.tag.startswith("local:")                      # never confused with a mock or with arm C
    p.belief(TICKET, HISTORY)                                                                           # one call
    rec = p.last_call                                                                                   # record
    assert rec["model"] == "qwen-test" and rec["sampling"] == p.sampling and rec["latency_s"] == pytest.approx(0.5)  # who, how, when
    assert rec["tokens_in"] == 100 and rec["tokens_out"] == 1                                           # usage
    per_letter = [v for v in rec.values() if isinstance(v, dict) and v and set(v) <= set(LETTERS)]      # the raw per-letter probabilities, whatever the key is called
    assert per_letter and per_letter[0]["A"] == pytest.approx(math.exp(-0.5) + math.exp(-1.5))          # before normalising
    json.dumps(rec, default=str)                                                                        # loggable
    assert p.stats()["calls"] == 1 and p.stats()["tokens_in"] == 100                                    # counters


# ---- cache ------------------------------------------------------------------------------------------------
class CountingInner:                                                                                    # a provider that counts its calls
    """A provider with the ModelArm contract; its latency changes on every call, so a replayed latency is recognisable."""

    def __init__(self, tag="local:fake"):                                                               # tag of this provider
        self.tag, self.sampling, self.calls, self.last_call = tag, "temperature=0, seed=0", 0, {}       # identity and counter
        self.is_mock = False                                                                            # a real (local) provider

    def result_tag(self, allow_mock=False):                                                             # the results column
        return self.tag                                                                                 # same as the tag

    def belief(self, ticket, history, order_seed=None):                                                 # the ModelArm contract
        self.calls += 1                                                                                 # one more call
        b = np.zeros(N)                                                                                 # a belief that depends on the evidence
        b[len(str(ticket)) % N] = 1.0                                                                   # all mass on one cause
        self.last_call = {"model": "fake", "sampling": self.sampling, "latency_s": 1.5 * self.calls, "tokens_in": 10, "tokens_out": 2}  # record
        return b, 10 * self.calls, 2, 1.5 * self.calls                                                  # belief, tokens, latency (grows)


def test_cache_miss_calls_inner_and_hit_replays_belief_tokens_and_original_latency(tmp_path):           # the cache contract
    path = tmp_path / "beliefs.jsonl"                                                                   # cache file
    inner = CountingInner()                                                                             # counts calls
    cache = local.CachedProvider(inner, path)                                                           # wrapper
    first = cache.belief(TICKET, HISTORY, order_seed=(1, 1))                                            # miss
    second = cache.belief(TICKET, HISTORY, order_seed=(1, 1))                                           # hit
    assert inner.calls == 1                                                                             # the second call never reached the inner provider
    assert second[0] == pytest.approx(first[0]) and second[1:] == first[1:]                             # same belief, tokens and ORIGINAL latency (1.5)
    assert first[3] == 1.5 and cache.stats()["hits"] == 1 and cache.stats()["misses"] == 1              # counters
    lines = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]         # one JSON line per miss
    assert len(lines) == 1                                                                              # the hit wrote nothing


def test_cache_key_depends_on_tag_ticket_history_and_order(tmp_path):                                   # anything that changes the prompt changes the key
    path = tmp_path / "beliefs.jsonl"                                                                   # shared file
    inner = CountingInner()                                                                             # counts calls
    cache = local.CachedProvider(inner, path)                                                           # wrapper
    seeds = [(1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (1, 6)]                                            # candidate order seeds
    orders = {mt.draw_order(s)[0] for s in seeds}                                                       # permutations they give
    assert len(orders) > 1                                                                              # the test needs different orders
    cache.belief(TICKET, HISTORY, order_seed=seeds[0])                                                  # call 1
    cache.belief(TICKET + " changed", HISTORY, order_seed=seeds[0])                                     # other ticket
    cache.belief(TICKET, HISTORY + HISTORY, order_seed=seeds[0])                                        # other history
    for s in seeds[1:]:                                                                                 # other order seeds (other orders)
        if mt.draw_order(s)[0] != mt.draw_order(seeds[0])[0]:                                           # only those that really change the order
            cache.belief(TICKET, HISTORY, order_seed=s)                                                 # must miss
    expected = 3 + sum(mt.draw_order(s)[0] != mt.draw_order(seeds[0])[0] for s in seeds[1:])            # distinct questions asked
    assert inner.calls == expected                                                                      # every different prompt or order was a miss
    before = inner.calls                                                                                # calls so far
    other_tag = CountingInner(tag="local-logprob:fake")                                                 # same question, another provider tag
    local.CachedProvider(other_tag, path).belief(TICKET, HISTORY, order_seed=seeds[0])                  # must not reuse arm C's answer
    assert other_tag.calls == 1 and inner.calls == before                                               # a miss for the other tag


def test_order_changes_the_cache_key(tmp_path):                                                         # two orders, two entries
    inner = CountingInner()                                                                             # counts calls
    cache = local.CachedProvider(inner, tmp_path / "c.jsonl")                                           # wrapper
    a, b = next((x, y) for x in range(20) for y in range(20) if mt.draw_order((x, 0))[0] != mt.draw_order((y, 0))[0])  # two seeds, two orders
    cache.belief(TICKET, HISTORY, order_seed=(a, 0))                                                    # first order
    cache.belief(TICKET, HISTORY, order_seed=(b, 0))                                                    # second order
    assert inner.calls == 2 and cache.stats()["misses"] == 2 and cache.stats()["hits"] == 0             # no false hit


def test_cache_reloads_an_existing_file_on_construction(tmp_path):                                      # a second run starts warm
    path = tmp_path / "beliefs.jsonl"                                                                   # cache file
    first = local.CachedProvider(CountingInner(), path)                                                 # first run
    original = first.belief(TICKET, HISTORY, order_seed=(2, 2))                                         # miss, written
    inner = CountingInner()                                                                             # fresh inner provider
    again = local.CachedProvider(inner, path)                                                           # second run, same file
    replay = again.belief(TICKET, HISTORY, order_seed=(2, 2))                                           # must hit
    assert inner.calls == 0 and replay[0] == pytest.approx(original[0]) and replay[3] == original[3]   # nothing called, same latency
    assert again.stats()["hits"] == 1 and again.stats()["misses"] == 0                                  # counters of this run


def test_cache_passes_identity_through(tmp_path):                                                       # tag, sampling, last_call, results tag
    inner = CountingInner()                                                                             # inner provider
    cache = local.CachedProvider(inner, tmp_path / "c.jsonl")                                           # wrapper
    cache.belief(TICKET, HISTORY)                                                                       # a miss fills inner.last_call
    assert cache.tag == inner.tag and cache.sampling == inner.sampling and cache.last_call == inner.last_call  # passed through
    assert cache.result_tag() == "local:fake" and cache.is_mock is False                                # the runner labels rows with it


def test_cache_wraps_a_real_local_provider_and_keeps_its_tag(tmp_path):                                 # wrapper around LocalVerbalProvider
    wire = Wire(chat(GOOD))                                                                             # one good reply
    cache = local.CachedProvider(verbal(wire), tmp_path / "c.jsonl")                                    # wrapper
    a = cache.belief(TICKET, HISTORY, order_seed=(1, 1))                                                # miss
    b = cache.belief(TICKET, HISTORY, order_seed=(1, 1))                                                # hit
    assert len(wire.calls) == 1 and a[0] == pytest.approx(b[0]) and a[3] == b[3] == pytest.approx(0.5)  # one request, same latency
    assert cache.tag == "local:qwen-test" and cache.result_tag() == "local:qwen-test"                   # tag survives the wrapper


# ---- factory ----------------------------------------------------------------------------------------------
def test_factory_builds_both_kinds_from_the_environment():                                              # ND_LOCAL_MODEL and ND_LOCAL_BASE_URL
    env = {"ND_LOCAL_MODEL": "qwen-test", "ND_LOCAL_BASE_URL": "http://box:9/v1"}                       # settings
    wire = Wire(chat(GOOD))                                                                             # fake transport for the verbal one
    c = local.make_local_provider("verbal", env=env, transport=wire)                                    # arm C substitute
    assert isinstance(c, local.LocalVerbalProvider) and c.model == "qwen-test"                          # right class and model
    c.belief(TICKET, HISTORY)                                                                           # one call
    assert wire.calls[0][0] == "http://box:9/v1"                                                        # the base URL came from the environment
    d = local.make_local_provider("typed", env=env, transport=Wire(logprob_reply(TOP)))                 # arm D substitute
    assert isinstance(d, local.LocalTypedProvider) and d.tag == "local-logprob:qwen-test"               # right class and tag


def test_factory_uses_the_default_base_url_when_none_is_set():                                          # ND_LOCAL_BASE_URL is optional
    wire = Wire(chat(GOOD))                                                                             # fake transport
    local.make_local_provider("verbal", env={"ND_LOCAL_MODEL": "m"}, transport=wire).belief(TICKET, HISTORY)  # one call
    assert wire.calls[0][0] == local.DEFAULT_BASE_URL                                                   # the default


def test_factory_needs_a_model_and_a_known_kind():                                                      # error cases
    with pytest.raises(llm.MissingKey):                                                                 # no silent default model
        local.make_local_provider("verbal", env={})                                                     # ND_LOCAL_MODEL missing
    with pytest.raises(llm.MissingKey):                                                                 # an empty value is missing too
        local.make_local_provider("typed", env={"ND_LOCAL_MODEL": "  "})                                # blank
    with pytest.raises(ValueError):                                                                     # a typo in the kind
        local.make_local_provider("bogus", env={"ND_LOCAL_MODEL": "m"})                                 # unknown kind


# ---- agent cost of a local arm: the sum of its call latencies ---------------------------------------------------
class TickCpu:                                                                                          # fake CPU clock
    """Every reading is 1 ms after the previous one."""

    def __init__(self):                                                                                 # start
        self.t = 0.0                                                                                    # current reading

    def __call__(self):                                                                                 # next reading
        self.t += 0.001                                                                                 # time passes
        return self.t                                                                                   # CPU seconds


class TaggedFake(FakeProvider):                                                                         # the shared fake, with a results tag and varying latency
    """FakeProvider whose result_tag is `tag`, answering with the given latencies one after the other."""

    def __init__(self, belief, tag, latencies, **kw):                                                   # belief, tag, per-call seconds
        super().__init__(belief, latency_s=latencies[0], **kw)                                          # base class
        self.tag, self.latencies, self.is_mock = tag, list(latencies), False                            # label and script

    def result_tag(self, allow_mock=False):                                                             # provider column
        return self.tag                                                                                 # the label

    def belief(self, ticket, history, order_seed=None):                                                 # next latency of the script
        self.latency = self.latencies[min(len(self.calls), len(self.latencies) - 1)]                    # seconds of this call
        return super().belief(ticket, history, order_seed=order_seed)                                   # record and answer


@pytest.fixture(scope="module")                                                                         # built once
def world(tmp_path_factory):                                                                            # synthetic bank, matrix, tables, calibration
    """One synthetic world for the module."""
    return build_world(tmp_path_factory.mktemp("world"))                                                # build


def priced(world, tmp_path) -> CostModel:                                                               # a model whose anthropic provider has a price and K_max = 2
    """The synthetic model with invented prices for provider 'anthropic' (as tests/test_agent_runner.py does) and two tests at most."""
    raw = json.load(open(CONSTANTS, encoding="utf-8"))                                                  # frozen constants
    raw["providers"]["anthropic"].update({"usd_per_mtok_in": 3.0, "usd_per_mtok_out": 15.0, "price_date": "2026-10-14"})  # test prices
    path = tmp_path / "constants_priced.json"                                                           # copy
    path.write_text(json.dumps(raw), encoding="utf-8")                                                  # write
    return CostModel(path, world["tables"], world["calibration"], overrides={"K_max": 2})               # build


def flat_arm_run(world, tmp_path, tag, price_key, latencies):                                           # tag, price key, latencies -> (row, provider)
    """Run one incident with a flat-belief model arm (it keeps testing until K_max=2) and return its row."""
    m = priced(world, tmp_path)                                                                         # prices exist for 'anthropic'; 'none' and local ignore them
    provider = TaggedFake(np.full(N, 1.0 / N), tag, latencies)                                          # flat belief, scripted latencies
    env = ScriptedEnv("slow", {t: "ok" for t in TOOLS}, {})                                             # all-ok labels
    meta = {"seed": 1, "instance_id": "iid", "fault_id": MUST_FAULTS[2], "ticket_pc": "pc_1_1_1_1"}     # incident identity
    res, _ = run_incident(env, ModelArm("C", provider, m, price_key), "0.9", m, meta, result_cls=ExtendedResult, cpu_clock=TickCpu())  # run
    return res, provider                                                                                # row and provider


@pytest.mark.parametrize("price_key", ["none", "anthropic"])                                            # whatever price-list key the arm carries
def test_a_local_arm_pays_the_sum_of_its_call_latencies_not_tokens_or_cpu(world, tmp_path, price_key):  # the rule for tags starting with "local"
    res, provider = flat_arm_run(world, tmp_path, "local:x", price_key, [2.0, 3.0, 4.0])                # three belief calls: ticket + 2 tests
    assert len(provider.calls) == 3 and res.provider_tag == "local:x"                                   # K_max=2 gives three calls
    assert res.cost_agent_s == pytest.approx(2.0 + 3.0 + 4.0)                                           # wall-clock seconds of the model, summed
    assert res.tokens_in == 3 * 1200 and res.tokens_out == 3 * 80                                       # tokens are still recorded, only not priced


def test_the_logprob_tag_is_also_a_local_arm(world, tmp_path):                                          # "local-logprob:..." starts with "local" too
    res, _ = flat_arm_run(world, tmp_path, "local-logprob:x", "none", [1.0, 1.5, 2.5])                  # three calls
    assert res.cost_agent_s == pytest.approx(5.0)                                                       # summed latencies


def test_a_priced_provider_is_unchanged_by_the_local_rule(world, tmp_path):                             # the token price still applies elsewhere
    res, _ = flat_arm_run(world, tmp_path, "anthropic:claude-sonnet-5-5", "anthropic", [2.0, 3.0, 4.0])  # a priced tag
    want = (3 * 1200 * 3.0 + 3 * 80 * 15.0) / 1e6 / 50.0 * 3600.0                                       # tokens x dated price, 50 USD per operator hour
    assert res.cost_agent_s == pytest.approx(want) and res.cost_agent_s != pytest.approx(9.0)            # not the latencies


def test_a_mock_tag_is_not_a_local_arm(world, tmp_path):                                                # only tags starting with "local" change the rule
    m = make_model(world, overrides={"K_max": 2})                                                       # cost model
    provider = TaggedFake(np.full(N, 1.0 / N), "mock:mock-1", [2.0])                                    # a mock label
    provider.is_mock = True                                                                             # results_tag needs allow_mock then
    env = ScriptedEnv("slow", {t: "ok" for t in TOOLS}, {})                                             # all-ok labels
    meta = {"seed": 1, "instance_id": "iid", "fault_id": MUST_FAULTS[2], "ticket_pc": "pc_1_1_1_1"}     # identity
    res, _ = run_incident(env, ModelArm("C", provider, m, "none"), "0.9", m, meta, result_cls=ExtendedResult, cpu_clock=TickCpu(), allow_mock=True)  # run
    assert res.cost_agent_s != pytest.approx(6.0) and res.cost_agent_s < 1.0                            # CPU time as before, not latencies


# ---- E4 with local providers ------------------------------------------------------------------------------
def order_fn(model):                                                                                    # stand-in for tools.arm_a.fixed_order
    """Cheapest tool first, ties by tool order."""
    return lambda cost_s: sorted(cost_s, key=lambda t: (cost_s[t], list(model.tools).index(t)))         # ascending cost


def e4(world, out, **kw):                                                                               # world, folder, options -> rows
    """Run E4 on the synthetic world with the stand-in order function."""
    model = make_model(world)                                                                           # for the order stand-in
    args = dict(bank_dir=world["bank"], matrix_csv=world["matrix"], tables_path=world["tables"], calibration_path=world["calibration"],  # inputs
                constants_path=CONSTANTS, out_dir=out, order_fn=order_fn(model), result_cls=ExtendedResult, quiet=True)  # settings
    args.update(kw)                                                                                     # per-test changes
    return run_e4(**args)                                                                               # run


def routing_wire(calls):                                                                                # list to log into -> transport that answers either kind
    """A fake server: a request with logprobs gets a one-letter answer, any other gets a verbal top-3. Valid in any option order."""
    def wire(base_url, payload, timeout):                                                               # same signature as post_chat
        calls.append((base_url, payload))                                                               # log it
        if payload.get("logprobs"):                                                                     # arm D substitute
            return logprob_reply([("A", -0.3), ("B", -1.5), ("C", -3.0)])                               # most mass on letter A
        return chat(GOOD)                                                                               # arm C substitute
    return wire                                                                                         # the transport


def test_e4_runs_arms_c_and_d_with_local_providers_and_tags_the_rows(world, tmp_path):                  # the new keyword
    calls = []                                                                                          # every request
    pc = local.LocalVerbalProvider("m", transport=routing_wire(calls), clock=Ticker(0.5))               # arm C
    pd = local.LocalTypedProvider("m", transport=routing_wire(calls), clock=Ticker(0.5))                # arm D
    rows = e4(world, tmp_path / "out", arms=("C", "D"), taus=("0.9",), n_per_instance=1, belief_providers={"C": pc, "D": pd})  # 27 incidents x 2 arms
    assert len(rows) == 27 * 2 and {r.arm for r in rows} == {"C", "D"}                                  # both arms ran on every incident
    assert {r.provider_tag for r in rows if r.arm == "C"} == {"local:m"}                                # arm C rows carry its tag
    assert {r.provider_tag for r in rows if r.arm == "D"} == {"local-logprob:m"}                        # arm D rows carry its tag
    for r in rows:                                                                                      # every row
        assert r.tokens_in > 0 and r.tokens_in % 100 == 0                                               # 100 prompt tokens per fake call
        assert r.cost_agent_s == pytest.approx(0.5 * r.tokens_in / 100)                                 # 0.5 s per call, summed: no price list involved
    table = (tmp_path / "out" / "incidents_replay.csv").read_text(encoding="utf-8")                     # the written table
    assert "local:m" in table and "local-logprob:m" in table and "mock" not in table                    # the provider column is written, never mock
    steps = [json.loads(l) for l in (tmp_path / "out" / "raw" / "steps" / "replay" / "D.jsonl").read_text(encoding="utf-8").splitlines()]  # D's step log
    logged = [s["model_call"] for s in steps if "model_call" in s]                                      # the model-call records next to the steps
    assert logged and all(c["sampling"] == "temperature=0, seed=0" for c in logged)                     # decoding is logged with every call
    assert calls and {p.get("logprobs", False) for _, p in calls} == {True, False}                      # both kinds of request were made


def test_e4_still_refuses_arms_c_and_d_without_a_provider_for_them(world, tmp_path):                    # the guard stays
    with pytest.raises(ValueError):                                                                     # no providers at all
        e4(world, tmp_path / "a", arms=("D",), taus=("0.9",), n_per_instance=1)                         # refused
    pc = local.LocalVerbalProvider("m", transport=Wire(chat(GOOD)), clock=Ticker())                     # only arm C has one
    with pytest.raises(ValueError):                                                                     # D is still missing
        e4(world, tmp_path / "b", arms=("C", "D"), taus=("0.9",), n_per_instance=1, belief_providers={"C": pc})  # refused
    with pytest.raises(ValueError):                                                                     # unknown arm names still fail
        e4(world, tmp_path / "c", arms=("Z",), taus=("0.9",), n_per_instance=1, belief_providers={"C": pc})  # refused


def cli_args(world, out, *extra):                                                                       # world, folder, extra options -> argv
    """The standard small E4 command line for arms C and D, plus extra options."""
    return ["--arms", "C,D", "--taus", "0.9", "--n", "1", "--bank", str(world["bank"]), "--matrix", str(world["matrix"]),  # run size and inputs
            "--tables", str(world["tables"]), "--calibration", str(world["calibration"]), "--constants", str(CONSTANTS),  # inputs
            "--out-dir", str(out), *extra]                                                              # output and extras


def rows_of(out):                                                                                       # folder -> list of CSV rows
    """The written incidents table as dicts."""
    import csv                                                                                          # only needed here
    return list(csv.DictReader(open(out / "incidents_replay.csv", newline="", encoding="utf-8")))       # rows


def test_cli_local_model_builds_both_providers_from_post_chat(world, tmp_path, monkeypatch):             # --local-model wiring
    calls = []                                                                                          # every request
    monkeypatch.setattr(local, "post_chat", routing_wire(calls))                                        # no network: the real call is replaced
    code = e4_main(cli_args(world, tmp_path / "o", "--local-model", "qwen-test", "--local-base-url", "http://example.test:9/v1"))  # run
    assert code == 0 and calls                                                                          # ran, and went through the patched function
    assert {b for b, _ in calls} == {"http://example.test:9/v1"}                                        # the base URL option was used
    assert {p["model"] for _, p in calls} == {"qwen-test"}                                              # the model option was used
    table = rows_of(tmp_path / "o")                                                                     # written rows
    assert {r["provider_tag"] for r in table if r["arm"] == "C"} == {"local:qwen-test"}                 # arm C tag
    assert {r["provider_tag"] for r in table if r["arm"] == "D"} == {"local-logprob:qwen-test"}         # arm D tag


def test_cli_belief_cache_makes_a_second_run_free_and_identical(world, tmp_path, monkeypatch):          # --belief-cache wiring
    calls = []                                                                                          # every request
    monkeypatch.setattr(local, "post_chat", routing_wire(calls))                                        # no network
    cache = tmp_path / "cache" / "beliefs.jsonl"                                                        # cache file (its folder may not exist yet)
    cache.parent.mkdir()                                                                                # make the folder
    extra = ("--local-model", "qwen-test", "--belief-cache", str(cache))                                # options under test
    e4_main(cli_args(world, tmp_path / "o1", *extra))                                                   # first run: all misses
    made = len(calls)                                                                                   # requests of the first run
    lines = [l for l in cache.read_text(encoding="utf-8").splitlines() if l.strip()]                    # cache lines
    assert made > 0 and len(lines) == made                                                              # one line per request
    e4_main(cli_args(world, tmp_path / "o2", *extra))                                                   # second run: all hits
    assert len(calls) == made                                                                           # no new request
    first, second = rows_of(tmp_path / "o1"), rows_of(tmp_path / "o2")                                  # both tables
    assert [r["incident_id"] for r in first] == [r["incident_id"] for r in second]                      # same incidents
    for a, b in zip(first, second):                                                                     # row by row
        assert float(a["cost_agent_s"]) == pytest.approx(float(b["cost_agent_s"]), rel=1e-9) and a["tokens_in"] == b["tokens_in"]  # same agent cost
        assert a["provider_tag"] == b["provider_tag"]                                                   # same label


def test_cli_without_a_cache_path_writes_no_cache_and_without_a_model_refuses(world, tmp_path, monkeypatch):  # defaults
    calls = []                                                                                          # every request
    monkeypatch.setattr(local, "post_chat", routing_wire(calls))                                        # no network
    e4_main(cli_args(world, tmp_path / "o", "--local-model", "qwen-test"))                              # no --belief-cache
    assert calls                                                                                        # it ran through the patched function
    assert all("raw" in p.parts for p in tmp_path.glob("**/*.jsonl"))                                   # only step logs were written, no cache file
    before = len(calls)                                                                                 # requests so far
    with pytest.raises(ValueError):                                                                     # arms C and D without --local-model
        e4_main(cli_args(world, tmp_path / "o2"))                                                       # refused
    assert len(calls) == before                                                                         # and nothing was sent


# ---- Part 2: arm D on a local Jev-compatible server (an open model such as Kev) ---------------------------------
from agent import jev                                                                                   # the Jev provider and its factory

KEV_URL = "http://127.0.0.1:8009"                                                                       # a Jev-compatible server on this machine
KEV_ENV = {"TYPESAFE_BASE_URL": KEV_URL, "ND_JEV_MODEL": "kev-test"}                                    # settings of the local case: no API key


def kev_wire(seen):                                                                                     # list to log into -> Jev-shaped transport
    """A fake Jev-compatible server: logs (url, headers, payload) and answers through the simulated Jev transport."""
    inner = jev.simulated_transport(jev._sample_weights)                                                # documented response shape, any option order

    def wire(url, headers, payload, timeout):                                                           # same signature as jev.post_json
        seen.append((url, headers, payload))                                                            # log it
        return inner(url, headers, payload, timeout)                                                    # answer
    return wire                                                                                         # the transport


@pytest.mark.parametrize("url", ["http://127.0.0.1:8009", "http://localhost:8009/", "http://[::1]:8009"])  # the three loopback spellings
def test_loopback_jev_needs_no_api_key_and_sends_no_authorization(url):                                 # local case of make_jev_provider
    seen = []                                                                                           # logged requests
    p = jev.make_jev_provider(env={"TYPESAFE_BASE_URL": url, "ND_JEV_MODEL": "kev-test"}, dotenv=False, transport=kev_wire(seen))  # no key anywhere
    p.belief(TICKET, HISTORY)                                                                           # one call
    sent_url, headers, payload = seen[0]                                                                # what was sent
    assert sent_url.endswith("/v1/systemone") and "Authorization" not in headers                        # same route, no key header
    assert payload["model"] == "kev-test"                                                               # the model comes from ND_JEV_MODEL


@pytest.mark.parametrize("url", ["http://127.0.0.1:8009", "http://localhost:8009", "http://[::1]:8009"])  # loopback hosts
def test_loopback_jev_requires_an_explicit_model(url):                                                  # no silent default to jev-1.13.0
    with pytest.raises(llm.MissingKey, match="ND_JEV_MODEL"):                                           # clear message
        jev.make_jev_provider(env={"TYPESAFE_BASE_URL": url}, dotenv=False)                             # model missing
    with pytest.raises(llm.MissingKey):                                                                 # blank counts as missing
        jev.make_jev_provider(env={"TYPESAFE_BASE_URL": url, "ND_JEV_MODEL": "  "}, dotenv=False)       # blank model


def test_loopback_jev_reports_the_local_kev_tag_and_never_the_vendor_tag(monkeypatch):                  # labels
    monkeypatch.setattr(jev, "post_json", kev_wire([]))                                                 # no network; no injected transport, so not a mock
    p = jev.make_jev_provider(env=KEV_ENV, dotenv=False)                                                # local case
    assert p.is_mock is False and p.result_tag() == "local-kev:kev-test"                                # starts with "local"
    assert llm.results_tag(p) == "local-kev:kev-test" and llm.check_provider_column(p.result_tag()) == p.result_tag()  # the results guard accepts it
    assert "jev" not in p.result_tag().split(":")[0]                                                    # cannot be mistaken for the vendor's tag
    assert "local" in p.sampling or "server" in p.sampling                                              # sampling is not claimed to be the vendor's "no knobs"


def test_non_loopback_jev_keeps_todays_tag_key_requirement_and_header():                                # nothing changes for the vendor
    env = {"TYPESAFE_API_KEY": "k", "TYPESAFE_BASE_URL": "https://staging.example/", "ND_JEV_MODEL": "jev-latest"}  # a remote host
    p = jev.make_jev_provider(env=env, dotenv=False)                                                    # as before
    assert p.result_tag() == "jev:jev-latest" and p.endpoint()[1]["Authorization"] == "Bearer k"        # vendor tag and bearer key
    with pytest.raises(llm.MissingKey):                                                                 # a remote host still needs the key
        jev.make_jev_provider(env={"TYPESAFE_BASE_URL": "https://staging.example/"}, dotenv=False)      # no key
    default = jev.make_jev_provider(env={"TYPESAFE_API_KEY": "k"}, dotenv=False)                        # default host and model
    assert default.result_tag() == "jev:jev-1.13.0"                                                     # exactly today's tag


def test_a_local_kev_arm_pays_the_sum_of_its_call_latencies(world, tmp_path, monkeypatch):              # agent cost of Part 1 applies
    monkeypatch.setattr(jev, "post_json", kev_wire([]))                                                 # no network
    m = make_model(world, overrides={"K_max": 2})                                                       # cost model, two tests at most
    p = jev.make_jev_provider(env=KEV_ENV, dotenv=False, clock=Ticker(0.5))                             # 0.5 s per call
    env = ScriptedEnv("slow", {t: "ok" for t in TOOLS}, {})                                             # all-ok labels
    meta = {"seed": 1, "instance_id": "iid", "fault_id": MUST_FAULTS[2], "ticket_pc": "pc_1_1_1_1"}     # identity
    res, _ = run_incident(env, ModelArm("D", p, m, "none"), "0.9", m, meta, result_cls=ExtendedResult, cpu_clock=TickCpu())  # run
    assert res.provider_tag == "local-kev:kev-test" and p.calls >= 1                                    # labelled and used
    assert res.cost_agent_s == pytest.approx(0.5 * p.calls)                                             # seconds of the calls, not tokens x price


def clean_env(monkeypatch):                                                                             # forget every setting that could leak into a CLI test
    """Remove the Jev and local variables from the process and stop .env from adding them."""
    for name in ("TYPESAFE_API_KEY", "TYPESAFE_BASE_URL", "ND_JEV_MODEL", "ND_LOCAL_MODEL", "ND_LOCAL_BASE_URL"):  # all that matter here
        monkeypatch.delenv(name, raising=False)                                                         # unset
    monkeypatch.setattr(llm, "read_dotenv", lambda path=None: {})                                       # an empty .env


def test_cli_jev_options_build_arm_d_on_the_local_server_and_arm_c_on_the_local_model(world, tmp_path, monkeypatch):  # both flags together
    clean_env(monkeypatch)                                                                              # isolated settings
    calls, seen = [], []                                                                                # chat requests, Jev requests
    monkeypatch.setattr(local, "post_chat", routing_wire(calls))                                        # arm C substitute: no network
    monkeypatch.setattr(jev, "post_json", kev_wire(seen))                                               # arm D: no network
    code = e4_main(cli_args(world, tmp_path / "o", "--local-model", "qwen-test", "--jev-base-url", KEV_URL, "--jev-model", "kev-test"))  # run
    assert code == 0 and calls and seen                                                                 # both servers were used
    assert all(not p.get("logprobs") for _, p in calls)                                                 # the chat server only served arm C (no logprob request)
    assert all(u.startswith(KEV_URL) and "Authorization" not in h for u, h, _ in seen)                  # Jev requests went to the local server, without a key
    table = rows_of(tmp_path / "o")                                                                     # written rows
    assert {r["provider_tag"] for r in table if r["arm"] == "C"} == {"local:qwen-test"}                 # arm C tag
    assert {r["provider_tag"] for r in table if r["arm"] == "D"} == {"local-kev:kev-test"}              # arm D tag, not the logprob tag


def test_cli_jev_cache_keeps_arm_d_apart_and_replays_it(world, tmp_path, monkeypatch):                  # --belief-cache with --jev-base-url
    clean_env(monkeypatch)                                                                              # isolated settings
    calls, seen = [], []                                                                                # chat requests, Jev requests
    monkeypatch.setattr(local, "post_chat", routing_wire(calls))                                        # no network
    monkeypatch.setattr(jev, "post_json", kev_wire(seen))                                               # no network
    cache = tmp_path / "beliefs.jsonl"                                                                  # cache file
    extra = ("--local-model", "qwen-test", "--jev-base-url", KEV_URL, "--jev-model", "kev-test", "--belief-cache", str(cache))  # options under test
    e4_main(cli_args(world, tmp_path / "o1", *extra))                                                   # first run: misses
    lines = [json.loads(l) for l in cache.read_text(encoding="utf-8").splitlines() if l.strip()]        # cache lines
    assert {l["tag"] for l in lines} == {"local:qwen-test", "local-kev:kev-test"}                       # the tag is part of every entry
    made = (len(calls), len(seen))                                                                      # requests of the first run
    e4_main(cli_args(world, tmp_path / "o2", *extra))                                                   # second run: hits
    assert (len(calls), len(seen)) == made                                                              # nothing new was sent
    assert [r["cost_agent_s"] for r in rows_of(tmp_path / "o1")] == [r["cost_agent_s"] for r in rows_of(tmp_path / "o2")]  # same agent cost


def test_cli_jev_url_alone_leaves_arm_c_without_a_provider_and_a_model_is_required(world, tmp_path, monkeypatch):  # refusals
    clean_env(monkeypatch)                                                                              # isolated settings
    seen = []                                                                                           # Jev requests
    monkeypatch.setattr(jev, "post_json", kev_wire(seen))                                               # no network
    with pytest.raises(ValueError):                                                                     # arm C has no provider
        e4_main(cli_args(world, tmp_path / "a", "--jev-base-url", KEV_URL, "--jev-model", "kev-test"))  # refused
    with pytest.raises(llm.MissingKey, match="ND_JEV_MODEL"):                                           # no default model for a local server
        e4_main(cli_args(world, tmp_path / "b", "--local-model", "qwen-test", "--jev-base-url", KEV_URL))  # no --jev-model, no ND_JEV_MODEL
    assert not seen                                                                                     # nothing was sent


def test_cli_local_model_alone_still_gives_arm_d_the_logprob_provider(world, tmp_path, monkeypatch):    # unchanged default
    clean_env(monkeypatch)                                                                              # isolated settings
    monkeypatch.setattr(local, "post_chat", routing_wire([]))                                           # no network
    e4_main(cli_args(world, tmp_path / "o", "--local-model", "qwen-test"))                              # no Jev flags
    assert {r["provider_tag"] for r in rows_of(tmp_path / "o") if r["arm"] == "D"} == {"local-logprob:qwen-test"}  # as the Part 1 tests say
