"""Arm D: Jev request payload, response parsing, retries, size guard, loopback HTTP, factory. No external network."""
import http.server                                                      # tiny local server standing in for the API host
import json                                                             # request bodies
import threading                                                        # server runs beside the test

import numpy as np                                                      # belief vectors
import pytest                                                           # error checks and fixtures

from agent import jev                                                   # module under test
from agent import llm                                                   # arm C, for parity checks
from agent import model_text as mt                                      # shared option text
from contracts import MUST_FAULTS                                       # the nine causes

TICKET = """inet_ok
;; communications error to 10.200.0.2#53: connection refused
---
code=000 dns=0.000000 conn=0.000000 total=0.008149"""                   # tests/test_lab_user_check.py DNS_DOWN (real, captured 2026-10-14)
TC_INCAST = """qdisc netem 1: root refcnt 2 limit 1000 delay 300ms seed 2843775029282543658
 Sent 831596 bytes 617 pkt (dropped 0, overlimits 0 requeues 0)
 backlog 0b 0p requeues 0
qdisc tbf 10: parent 1:1 rate 256Kbit burst 128Kb lat 0us
 Sent 831596 bytes 617 pkt (dropped 0, overlimits 399 requeues 0)
 backlog 0b 0p requeues 0"""                                            # RECON.md 5.10(c): load_balancer under the incast fault
HISTORY = [("tc_services", "tc -s qdisc show dev eth0 | head -6", TC_INCAST, "lb_shaping")]  # tool, command, raw output, label
KEYS = list("ABCDEFGHI")                                                # option keys sent by default


def body(probs=None, tin=426, tout=73, model="jev-1.13.0", keys=KEYS):  # a response in the documented shape
    probs = probs or {"A": 0.88, "B": 0.12}                             # missing options are filled with zeros below
    full = {k: probs.get(k, 0.0) for k in keys}                         # the docs' examples list every option, zeros included
    best = max(full, key=full.get)                                      # highest-probability option
    answer = {"type": "choice", "choice": best, "confidence": 0.81, "probabilities": full}  # one choice answer
    return {"model": model, "answers": {jev.QUESTION_ID: answer}, "usage": {"input_tokens": tin, "output_tokens": tout}}  # same fields as docs.typesafe.ai/api


class FakeTime:                                                         # clock and sleep that move together
    def __init__(self):                                                 # starts at an arbitrary time
        self.now, self.sleeps = 100.0, []                               # current time and the waits requested

    def clock(self):                                                    # like time.perf_counter
        return self.now                                                 # no real time passes

    def sleep(self, seconds):                                           # like time.sleep
        self.sleeps.append(seconds)                                     # remember the wait
        self.now += seconds                                             # and let time pass


class Wire:                                                             # scripted transport: records requests, plays outcomes
    def __init__(self, steps, fake=None, cost=0.1):                     # steps: (status, body, headers) tuples or exceptions
        self.steps, self.calls, self.fake, self.cost = list(steps), [], fake, cost  # script and log

    def __call__(self, url, headers, payload, timeout):                 # same signature as jev.post_json
        self.calls.append((url, headers, payload, timeout))             # for assertions
        if self.fake:                                                   # each exchange takes `cost` seconds
            self.fake.now += self.cost                                  # advance the fake clock
        step = self.steps.pop(0)                                        # next outcome
        if isinstance(step, Exception):                                 # a network error
            raise step                                                  # as urllib would
        return step                                                     # (status, body, headers)


def provider(steps, **kw):                                              # JevProvider wired to fake time and a scripted wire
    fake = FakeTime()                                                   # clock and sleep
    wire = Wire(steps, fake)                                            # transport
    p = jev.JevProvider("SECRET-KEY", transport=wire, sleep=fake.sleep, clock=fake.clock, **kw)  # no network possible
    return p, wire, fake                                                # the three objects tests look at


# ---- request ----------------------------------------------------------------------------------------------
def test_request_payload_shape_follows_the_documented_api():            # docs.typesafe.ai/api: state, model, questions
    req = jev.build_request(TICKET, HISTORY)                            # TypeSafe route
    assert set(req) == {"state", "model", "questions"}                  # no extra top-level fields
    assert isinstance(req["state"], str) and req["model"] == "jev-1.13.0"  # text state, pinned model
    assert list(req["questions"]) == [jev.QUESTION_ID]                  # exactly one question
    q = req["questions"][jev.QUESTION_ID]                               # its definition
    assert set(q) == {"type", "instructions", "criteria"}               # the three fields a choice question takes
    assert q["type"] == "choice" and q["instructions"] == mt.QUESTION   # a choice, with the shared question text
    assert list(q["criteria"]) == KEYS                                  # nine options A to I in order, nothing else
    assert all(isinstance(v, str) and v for v in q["criteria"].values())  # each option has a description
    json.dumps(req)                                                     # serialisable as is


def test_cloudflare_route_wraps_the_same_input():                       # developers.cloudflare.com/ai/models/typesafe/jev
    req = jev.build_request(TICKET, HISTORY, route="cloudflare")        # Workers AI REST route
    assert set(req) == {"model", "input"} and req["model"] == "typesafe/jev"  # envelope per the docs' curl example
    assert set(req["input"]) == {"state", "questions"}                  # schema-input.json: additionalProperties false
    assert req["input"] == {k: v for k, v in jev.build_request(TICKET, HISTORY).items() if k != "model"}  # identical content


def test_jev_sees_exactly_the_evidence_and_options_arm_c_sees():        # one variable at a time
    req = jev.build_request(TICKET, HISTORY)                            # arm D request
    prompt = llm.build_messages(TICKET, HISTORY)[0]["content"]          # arm C prompt
    assert req["state"] == mt.state_text(TICKET, HISTORY)               # the state is the shared evidence text
    assert req["state"] in prompt                                       # and arm C's prompt contains it verbatim
    rows = [ln for ln in prompt.splitlines() if len(ln) > 3 and ln[0] in "ABCDEFGHI" and ln[1:3] == ". "]  # arm C option rows
    crit = req["questions"][jev.QUESTION_ID]["criteria"]                # arm D options
    assert [f"{k}. {v}" for k, v in crit.items()] == rows               # same letters, same sentences
    assert req["questions"][jev.QUESTION_ID]["instructions"] in prompt  # same question words
    assert "none of the above" not in json.dumps(req).lower()           # closed set here too


def test_fault_id_keys_and_permuted_order():                            # sensitivity runs the docs recommend (option order, descriptive keys)
    named = jev.build_request(TICKET, [], option_keys="names")["questions"][jev.QUESTION_ID]["criteria"]  # keys are fault ids
    assert list(named) == list(MUST_FAULTS)                             # in MUST_FAULTS order
    order = tuple(range(8, -1, -1))                                     # reversed
    rev = jev.build_request(TICKET, [], order=order)["questions"][jev.QUESTION_ID]["criteria"]  # letters, reversed content
    assert list(rev) == KEYS and rev["A"] == mt.OPTION_TEXT[8] and rev["I"] == mt.OPTION_TEXT[0]  # letters stay A..I, sentences move


def test_state_object_variant_has_named_fields_and_no_label():          # Jev's documentation prefers structured state
    st = jev.build_request(TICKET, HISTORY, state_format="object")["state"]  # structured evidence
    assert set(st) == {"network", "ticket", "observations"}             # one named field per part
    assert st["observations"] == [{"tool": "tc_services", "command": "tc -s qdisc show dev eth0 | head -6", "output": TC_INCAST}]  # same content, no label
    assert jev.build_request(TICKET, [], state_format="object")["state"]["observations"] == []  # empty history is an empty list


def test_request_rejects_unknown_options():                             # typo guards
    for kw in ({"state_format": "xml"}, {"route": "aws"}, {"option_keys": "numbers"}):  # one bad argument each
        with pytest.raises(ValueError):                                 # all refused
            jev.build_request(TICKET, [], **kw)                         # the call under test


# ---- response ---------------------------------------------------------------------------------------------
def test_parse_documented_response():                                   # shape of docs.typesafe.ai/api "Choice answer"
    b, t_in, t_out, seen, missing = jev.parse_response(body({"A": 0.88, "B": 0.12}, tin=318, tout=34))  # parsed
    assert b == pytest.approx([0.88, 0.12, 0, 0, 0, 0, 0, 0, 0])        # exact zeros stay zeros: Jev reports them
    assert (t_in, t_out, seen, missing) == (318, 34, "jev-1.13.0", 0)   # usage fields, version, nothing missing


def test_parse_renormalises_rounded_probabilities():                    # two-decimal rounding makes sums like 0.99
    b = jev.parse_response(body({"A": 0.61, "B": 0.35, "C": 0.04 - 0.01}))[0]  # sums to 0.99
    assert b.sum() == pytest.approx(1.0) and b[0] == pytest.approx(0.61 / 0.99)  # a proper distribution


def test_parse_maps_keys_back_through_the_order():                      # letter A shows cause order[0]
    order = tuple(range(8, -1, -1))                                     # reversed
    b = jev.parse_response(body({"A": 1.0}), order=order)[0]            # certain of the first-shown option
    assert MUST_FAULTS[int(np.argmax(b))] == "incast_traffic_network_limitation"  # that is the last Must fault
    named = jev.parse_response(body({"host_incorrect_dns": 1.0}, keys=list(MUST_FAULTS)), option_keys="names")[0]  # fault-id keys
    assert named[1] == 1.0                                              # second Must fault


def test_parse_counts_options_the_api_left_out():                       # documented as never happening; counted if it does
    full = body({"A": 0.7, "B": 0.3})                                   # start from a complete answer
    del full["answers"][jev.QUESTION_ID]["probabilities"]["I"]          # the API drops an option
    b, *_, missing = jev.parse_response(full)                           # parsed
    assert missing == 1 and b.sum() == pytest.approx(1.0) and b[8] == 0.0  # treated as zero


def test_parse_unwraps_the_cloudflare_envelope():                       # Cloudflare REST wraps results (observed on an error reply)
    wrapped = {"result": body({"A": 1.0}), "success": True, "errors": [], "messages": []}  # standard Cloudflare envelope
    assert jev.parse_response(wrapped)[0][0] == 1.0                     # unwrapped


@pytest.mark.parametrize("bad", [                                       # one structurally wrong body per line
    {},                                                                 # nothing
    {"answers": {}, "usage": {}, "model": "m"},                         # our question missing
    "not a dict",                                                       # wrong type
    {"model": "m", "answers": {"root_cause": {"type": "score", "score": 1, "probabilities": {}}}, "usage": {"input_tokens": 1, "output_tokens": 1}},  # wrong answer type
    {"model": "m", "answers": {"root_cause": {"type": "choice", "choice": "A"}}, "usage": {"input_tokens": 1, "output_tokens": 1}},  # no probabilities
])                                                                      # structurally wrong bodies
def test_parse_refuses_bodies_that_do_not_match_the_docs(bad):          # raise, never invent a belief
    with pytest.raises(jev.JevError):                                   # a clear error
        jev.parse_response(bad)                                         # the call under test


def test_parse_refuses_values_outside_the_schema():                     # schema-output.json: numbers in [0, 1]
    for bad in (1.2, -0.1, "high", True):                               # too big, negative, text, bool
        broken = body({"A": 1.0})                                       # a good answer
        broken["answers"][jev.QUESTION_ID]["probabilities"]["A"] = bad  # with one bad value
        with pytest.raises(jev.JevError):                               # refused
            jev.parse_response(broken)                                  # the call under test
    with pytest.raises(jev.JevError, match="no probability mass"):      # all zeros cannot be normalised
        jev.parse_response(body({"A": 0.0}))                            # the call under test
    stray = body()                                                      # an answer naming an option we never offered
    stray["answers"][jev.QUESTION_ID]["probabilities"]["Z"] = 0.1       # outside the closed set
    with pytest.raises(jev.JevError, match="did not send"):             # refused, not guessed
        jev.parse_response(stray)                                       # the call under test


# ---- provider ---------------------------------------------------------------------------------------------
def test_provider_success_returns_the_four_values_and_uses_the_documented_call():  # ModelArm contract
    p, wire, fake = provider([(200, body({"A": 0.7, "B": 0.3}, tin=530, tout=34), {})])  # one good exchange
    b, t_in, t_out, lat = p.belief(TICKET, HISTORY)                     # the call under test
    assert b.shape == (9,) and b.sum() == pytest.approx(1.0) and b[0] == pytest.approx(0.7)  # belief over the nine causes
    assert (t_in, t_out) == (530, 34) and isinstance(t_in, int) and isinstance(t_out, int)  # usage fields from the response
    assert lat == pytest.approx(0.1) and isinstance(lat, float)         # latency measured around the exchange (fake clock)
    url, headers, payload, timeout = wire.calls[0]                      # what was sent
    assert url == "https://api.typesafe.ai/v1/systemone" and payload == jev.build_request(TICKET, HISTORY)  # endpoint and body
    assert headers["Authorization"] == "Bearer SECRET-KEY" and headers["Content-Type"] == "application/json"  # documented auth
    assert (p.calls, p.api_calls, p.model_seen) == (1, 1, "jev-1.13.0")  # counters and the version that answered
    assert p.name == "jev" and p.model == "jev-1.13.0"                  # identity recorded with results


def test_provider_retries_rate_limits_with_backoff_and_counts_the_wait():  # docs: back off and retry on 429 / 529
    rate_limited = (429, {"detail": {"error_type": "rate_limit_error", "message": "slow down"}}, {"retry-after": "2"})  # asks for a 2 s wait
    overloaded = (529, {"detail": {"error_type": "overloaded", "message": "busy"}}, {})  # no Retry-After
    p, wire, fake = provider([rate_limited, overloaded, (200, body({"A": 1.0}), {})])  # two refusals, then success
    b, t_in, t_out, lat = p.belief(TICKET, HISTORY)                     # the call under test
    assert fake.sleeps == [2.0, 2.0]                                    # Retry-After honoured, then our own back-off (1 s doubled once)
    assert p.api_calls == 3 and b[0] == 1.0                             # three requests for one belief
    assert lat == pytest.approx(0.3 + 4.0)                              # three exchanges plus both waits: a live agent would wait that long


def test_provider_gives_up_after_the_retries_and_says_why():            # three attempts in total
    p, wire, fake = provider([(529, {"detail": {"error_type": "overloaded", "message": "busy"}}, {"x-typesafe-request-id": "req_9"})] * 3)  # always overloaded
    with pytest.raises(jev.JevError, match="HTTP 529: overloaded: busy.*req_9"):  # message includes the request id for support
        p.belief(TICKET, HISTORY)                                       # the call under test
    assert fake.sleeps == [1.0, 2.0] and len(wire.calls) == 3           # exponential back-off, three attempts
    assert p.calls == 0                                                 # a failed exchange is not a served belief


def test_provider_does_not_retry_authentication_errors_and_never_prints_the_key():  # 401 is final
    p, wire, fake = provider([(401, {"detail": {"error_type": "authentication_error", "message": "Cannot authenticate with the server."}}, {})])  # observed reply
    with pytest.raises(jev.JevError) as err:                            # raised at once
        p.belief(TICKET, HISTORY)                                       # the call under test
    assert "authentication_error" in str(err.value) and len(wire.calls) == 1 and fake.sleeps == []  # no retry
    assert "SECRET-KEY" not in str(err.value) and "SECRET-KEY" not in repr(p) and "SECRET-KEY" not in str(p.stats())  # key stays secret


def test_provider_retries_network_errors_then_fails_loudly():           # infrastructure problems are not hidden
    p, wire, fake = provider([TimeoutError("timed out"), (200, body({"A": 1.0}), {})])  # one timeout, then success
    assert p.belief(TICKET, [])[0][0] == 1.0 and fake.sleeps == [1.0]   # recovered after a back-off
    p2, wire2, _ = provider([ConnectionError("refused")] * 3)           # always down
    with pytest.raises(jev.JevError, match="network error after 3 attempts"):  # explicit
        p2.belief(TICKET, [])                                           # the call under test


def test_provider_refuses_a_request_larger_than_jevs_context_before_sending():  # documented 32k tokens for state plus question
    huge = [("t", "c", "\n".join("x" * 390 for _ in range(40)), "l")] * 6  # six maximal observations (~25k estimated tokens)
    p, wire, _ = provider([])                                           # no outcome scripted: nothing may be sent
    with pytest.raises(jev.ContextTooLong):                             # refused locally
        p.belief(TICKET, huge)                                          # the call under test
    assert wire.calls == []                                             # no request, no cost


def test_simulated_transport_marks_the_provider_as_a_mock():            # fake answers can never reach a results row
    p, *_ = provider([])                                                # custom transport
    assert p.is_mock and p.name == "jev"                                # flagged
    with pytest.raises(llm.MockNotAllowed):                             # the same guard as arm C
        p.result_tag()                                                  # default allow_mock=False
    assert p.result_tag(allow_mock=True) == "mock:jev-1.13.0"           # explicit and still marked
    real = jev.JevProvider("SECRET-KEY")                                # default transport = the real HTTP call
    assert not real.is_mock and real.result_tag() == "jev:jev-1.13.0"   # an ordinary tag, no flag needed


def test_simulated_transport_round_trips_an_oracle_through_the_real_request_code():  # what --dry-run uses
    oracle = lambda state: [6.0 if "(no output)" in str(state) else 1.0] + [1.0] * 8  # favour cause 0 once pgrep found no named process
    p = jev.JevProvider("dry-run", transport=jev.simulated_transport(oracle))  # simulated wire
    b_before = p.belief(TICKET, [])[0]                                  # no observation yet
    b_after = p.belief(TICKET, [("named_status", "pgrep -a named", "", "down")])[0]  # after the DNS check: empty output
    assert b_before == pytest.approx(np.full(9, 1 / 9), abs=0.01) and b_after[0] > 0.4  # belief moved to cause 0
    assert p.stats()["model_seen"] == "jev-1.13.0" and p.stats()["missing_probs"] == 0  # simulated response was parsed cleanly


def test_cloudflare_route_uses_its_url_and_token():                     # alternative access path (UNVERIFIED live)
    fake = FakeTime()                                                   # clock and sleep
    wire = Wire([(200, {"result": body({"A": 1.0}), "success": True}, {})], fake)  # enveloped reply
    p = jev.JevProvider("CF-TOKEN", route="cloudflare", account_id="abc123", transport=wire, sleep=fake.sleep, clock=fake.clock)  # no network
    assert p.belief(TICKET, [])[0][0] == 1.0                            # parsed through the envelope
    url, headers, payload, _ = wire.calls[0]                            # what was sent
    assert url == "https://api.cloudflare.com/client/v4/accounts/abc123/ai/run" and headers["Authorization"] == "Bearer CF-TOKEN"  # documented route
    assert payload["model"] == "typesafe/jev" and p.model == "typesafe/jev"  # the Cloudflare model name, recorded
    with pytest.raises(ValueError):                                     # the URL needs the account
        jev.JevProvider("CF-TOKEN", route="cloudflare")                 # no account id


def test_stats_include_jev_specifics():                                 # for the run log
    p, *_ = provider([(200, body({"A": 1.0}), {})])                     # one exchange
    p.belief(TICKET, [])                                                # served
    s = p.stats()                                                       # totals
    assert s["provider"] == "jev" and s["route"] == "typesafe" and s["calls"] == 1 and s["tokens_in"] == 426  # fields


# ---- per-call option order (position bias) ---------------------------------------------------------------
BIASED = {"A": 0.9, **{k: 0.0125 for k in "BCDEFGHI"}}                  # a Jev answer with a pure position bias: 0.9 on key A, the rest evenly


def test_position_biased_answer_lands_on_whichever_fault_was_shown_first():  # the mapping back is exact
    p, wire, _ = provider([(200, body(BIASED), {})] * 30)               # thirty identical biased replies
    for step in range(30):                                              # thirty steps of one incident
        b = p.belief(TICKET, HISTORY, order_seed=(1007, step))[0]       # shuffled options, keys A to I assigned to the shuffle
        order = p.last_call["order"]                                    # what the runner will log
        crit = wire.calls[-1][2]["questions"][jev.QUESTION_ID]["criteria"]  # the options this request showed
        assert list(crit) == KEYS and [crit[k] for k in KEYS] == [mt.OPTION_TEXT[i] for i in order]  # keys in order, sentences permuted
        assert b[order[0]] == pytest.approx(0.9) and np.delete(b, order[0]) == pytest.approx(np.full(8, 0.0125))  # 0.9 sits on the fault shown as A


def test_mapping_is_exact_for_a_known_permutation():                    # every key goes back to its own fault
    order = (4, 5, 2, 6, 3, 8, 7, 0, 1)                                 # key A shows fault 4, B fault 5, C fault 2, ... I fault 1
    p, wire, _ = provider([(200, body({"C": 0.6, "A": 0.25, "F": 0.1, "B": 0.05}), {})], order=order)  # the answer favours keys C, A, F, B
    b = p.belief(TICKET, HISTORY)[0]                                    # no seed: the provider's fixed order
    assert p.last_call["order"] == order                                # logged
    assert [round(float(b[f]), 4) for f in (2, 4, 8, 5)] == [0.6, 0.25, 0.1, 0.05]  # C -> fault 2, A -> fault 4, F -> fault 8, B -> fault 5
    assert wire.calls[0][2] == jev.build_request(TICKET, HISTORY, order=order)  # and the request listed the options in that order


def test_each_call_draws_its_order_from_numpy_and_logs_it():            # same seed, same order
    p, wire, _ = provider([(200, body(BIASED), {})] * 3)                # three replies
    p.belief(TICKET, HISTORY, order_seed=42)                            # an integer seed
    assert p.last_call["order"] == tuple(int(i) for i in np.random.default_rng(42).permutation(9))  # numpy's Generator, seeded by the argument
    assert p.last_call["order_seed"] == 42 and p.last_call["model_seen"] == "jev-1.13.0"  # seed and answering model are in the record
    p.belief(TICKET, [], order_seed=(5, 2))                             # a pair: (incident seed, step)
    first = p.last_call["order"]                                        # its order
    p.belief(TICKET, HISTORY, order_seed=(5, 2))                        # same seed, different evidence
    assert p.last_call["order"] == first and p.last_call["order_seed"] == (5, 2)  # the seed alone decides


def test_no_seed_means_the_fixed_order_and_result_runs_can_demand_one():  # dry runs versus result runs
    p, wire, _ = provider([(200, body(BIASED), {})])                    # one reply
    p.belief(TICKET, HISTORY)                                           # no seed
    assert p.last_call["order"] == tuple(range(9)) and p.last_call["order_seed"] is None  # MUST_FAULTS order
    assert wire.calls[0][2] == jev.build_request(TICKET, HISTORY)       # the request is the unshuffled one
    strict, wire2, _ = provider([], require_order_seed=True)            # the setting for result runs
    with pytest.raises(ValueError, match="order_seed is required"):     # refused before any request
        strict.belief(TICKET, HISTORY)                                  # the call under test
    assert wire2.calls == [] and strict.calls == 0                      # nothing was sent or recorded


def test_fault_id_keys_follow_the_permuted_order():                     # option_keys="names" with a shuffle
    order = mt.order_from_seed(5)                                       # the order for this seed
    keys = [MUST_FAULTS[i] for i in order]                              # fault ids as shown
    reply = body({keys[0]: 0.9, **{k: 0.0125 for k in keys[1:]}}, keys=keys)  # biased towards whatever was listed first
    p, wire, _ = provider([(200, reply, {})], option_keys="names")      # fault ids as keys
    b = p.belief(TICKET, [], order_seed=5)[0]                           # shuffled call
    assert list(wire.calls[0][2]["questions"][jev.QUESTION_ID]["criteria"]) == keys  # the criteria were listed in that order
    assert b[order[0]] == pytest.approx(0.9)                            # and the answer was mapped back by name


def test_last_call_logs_the_decoding_mode_jev_has_none():               # provider.sampling for arm D
    p, *_ = provider([(200, body(BIASED), {})])                         # one reply
    p.belief(TICKET, [], order_seed=1)                                  # one call
    assert p.last_call["sampling"] == p.sampling == "none (Jev has no sampling knobs)"  # nothing to pin, and the log says so
    assert set(p.last_call) == {"order", "order_seed", "tokens_in", "tokens_out", "latency_s", "api_calls", "retried", "parse_failed", "sampling", "model_seen"}  # the fields
    json.dumps(p.last_call)                                             # plain data: the runner can write it to its log


def test_simulated_jev_gives_the_same_belief_whatever_the_option_order():  # the permutation is invisible at the cause level
    oracle = lambda state: [6.0 if "(no output)" in str(state) else 1.0] + [1.0] * 8  # favour cause 0 once pgrep found no named process
    hist = [("named_status", "pgrep -a named", "", "down")]             # the DNS process is gone
    p = jev.JevProvider("dry-run", transport=jev.simulated_transport(oracle))  # simulated wire: it reads the options from each request
    base = p.belief(TICKET, hist)[0]                                    # fixed order
    for k in range(20):                                                 # twenty shuffles
        assert p.belief(TICKET, hist, order_seed=(3, k))[0] == pytest.approx(base)  # exactly the same
    assert base.argmax() == 0 and sorted(p.last_call["order"]) == list(range(9))  # dns_service_down wins in every order


def test_jev_mock_logs_the_order_too():                                 # the typed-form mock
    m = jev.make_jev_mock(lambda t, h: [5, 3, 1, 1, 1, 1, 1, 1, 1])     # fixed weights
    base = m.belief(TICKET, HISTORY)[0]                                 # fixed order
    assert m.belief(TICKET, HISTORY, order_seed=(2, 2))[0] == pytest.approx(base)  # same belief
    assert m.last_call["order_seed"] == (2, 2) and sorted(m.last_call["order"]) == list(range(9))  # and the order is in the record


# ---- real HTTP code path over loopback --------------------------------------------------------------------
class Handler(http.server.BaseHTTPRequestHandler):                      # answers from a per-server route table
    def do_POST(self):                                                  # every request is a POST
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))  # request body
        self.server.seen.append((self.path, dict(self.headers.items()), raw))  # for assertions
        status, data, ctype, extra = self.server.routes.get(self.path, (502, b"<html>Bad gateway</html>", "text/html", {}))  # unknown path = proxy error page
        self.send_response(status)                                      # status line
        self.send_header("Content-Type", ctype)                         # body type
        self.send_header("Content-Length", str(len(data)))              # body size
        for k, v in extra.items():                                      # additional headers
            self.send_header(k, v)                                      # e.g. the request id
        self.end_headers()                                              # end of headers
        self.wfile.write(data)                                          # body

    def log_message(self, *args):                                       # keep pytest output clean
        pass                                                            # no access log


UNAUTHORIZED = {"detail": {"error_type": "authentication_error", "message": "Cannot authenticate with the server. Please check your API key and try again."}}  # reply observed from api.typesafe.ai with an invalid key


@pytest.fixture()                                                       # a fresh server per test
def server(monkeypatch):                                                # yields (server, base URL)
    for name in ("no_proxy", "NO_PROXY"):                               # never route loopback traffic through a proxy
        monkeypatch.setenv(name, "127.0.0.1")                           # urllib honours these
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)    # port 0 = any free port
    srv.seen = []                                                       # requests received
    srv.routes = {                                                      # path -> (status, body bytes, content type, extra headers)
        "/ok": (200, b'{"hello": "world"}', "application/json", {}),    # plain success
        "/unauthorized": (401, json.dumps(UNAUTHORIZED).encode(), "application/json", {"x-typesafe-request-id": "req_abc"}),  # the observed 401
    }
    threading.Thread(target=srv.serve_forever, daemon=True).start()     # serve in the background
    yield srv, f"http://127.0.0.1:{srv.server_address[1]}"              # to the test
    srv.shutdown()                                                      # stop serving
    srv.server_close()                                                  # release the port


def test_post_json_success_sends_json_and_decodes_the_reply(server):    # the real urllib path
    srv, url = server                                                   # the loopback server
    status, data, headers = jev.post_json(url + "/ok", {"Content-Type": "application/json", "Authorization": "Bearer k", "User-Agent": jev.USER_AGENT}, {"a": 1}, 5)  # real HTTP
    assert (status, data) == (200, {"hello": "world"}) and headers["content-type"] == "application/json"  # decoded, header names lower-cased
    path, got, raw = srv.seen[0]                                        # what the server received
    assert json.loads(raw) == {"a": 1} and got["Authorization"] == "Bearer k" and got["User-Agent"] == jev.USER_AGENT  # body and headers


def test_post_json_returns_error_statuses_instead_of_raising(server):   # HTTPError is turned into a result
    _, url = server                                                     # the loopback server
    status, data, headers = jev.post_json(url + "/unauthorized", {}, {}, 5)  # a 401
    assert status == 401 and data["detail"]["error_type"] == "authentication_error"  # decoded JSON error
    assert headers["x-typesafe-request-id"] == "req_abc"                # kept for the error message
    text = jev._error_text(status, data, headers)                       # what the user will read
    assert text.startswith("HTTP 401: authentication_error: Cannot authenticate") and "req_abc" in text  # type, message and request id
    status, data, _ = jev.post_json(url + "/gateway", {}, {}, 5)        # a non-JSON error page
    assert status == 502 and "Bad gateway" in data["raw"]               # kept as raw text


def test_post_json_network_failure_is_an_oserror(monkeypatch):          # what _send retries on
    for name in ("no_proxy", "NO_PROXY"):                               # keep the attempt on loopback
        monkeypatch.setenv(name, "127.0.0.1")                           # urllib honours these
    with pytest.raises(OSError):                                        # connection refused
        jev.post_json("http://127.0.0.1:9/never", {}, {}, 2)            # port 9 (discard) is closed on a normal machine


def test_real_provider_end_to_end_over_loopback(server):                # JevProvider + post_json + parse_response together
    srv, url = server                                                   # the loopback server
    srv.routes["/v1/systemone"] = (200, json.dumps(body({"C": 0.9, "A": 0.1})).encode(), "application/json", {})  # a documented-shape reply
    p = jev.JevProvider("k", base_url=url + "/")                        # real transport, local host (trailing slash tolerated)
    b, t_in, t_out, lat = p.belief(TICKET, HISTORY)                     # a real HTTP exchange on loopback
    assert b[2] == pytest.approx(0.9) and (t_in, t_out) == (426, 73) and lat > 0  # parsed and timed
    assert not p.is_mock                                                # the real transport was used
    path, got, raw = srv.seen[0]                                        # what the server received
    assert path == "/v1/systemone" and json.loads(raw) == jev.build_request(TICKET, HISTORY) and got["Authorization"] == "Bearer k"  # endpoint, body, auth


# ---- factory and mock -------------------------------------------------------------------------------------
def test_factory_uses_typesafe_key_then_cloudflare_then_refuses():      # "switch to the real API when the key appears"
    p = jev.make_jev_provider(env={"TYPESAFE_API_KEY": "k", "ND_JEV_MODEL": "jev-latest", "TYPESAFE_BASE_URL": "https://staging.example/"}, dotenv=False)  # documented variables
    assert (p.route, p.model, p.base_url) == ("typesafe", "jev-latest", "https://staging.example") and not p.is_mock  # TypeSafe route, overrides honoured
    cf = jev.make_jev_provider(env={"CLOUDFLARE_API_TOKEN": "t", "CLOUDFLARE_ACCOUNT_ID": "a"}, dotenv=False)  # alternative path
    assert cf.route == "cloudflare" and cf.account_id == "a"            # Cloudflare route
    both = jev.make_jev_provider(env={"TYPESAFE_API_KEY": "k", "CLOUDFLARE_API_TOKEN": "t", "CLOUDFLARE_ACCOUNT_ID": "a"}, dotenv=False)  # both present
    assert both.route == "typesafe"                                     # TypeSafe wins
    assert jev.make_jev_provider(env={"TYPESAFE_API_KEY": "k"}, dotenv=False).model == "jev-1.13.0"  # pinned by default, not the moving alias
    with pytest.raises(llm.MissingKey, match="TYPESAFE_API_KEY"):       # no key, no mock allowed
        jev.make_jev_provider(env={}, dotenv=False)                     # results can never silently come from the mock
    with pytest.raises(ValueError):                                     # the mock needs an oracle
        jev.make_jev_provider(env={}, dotenv=False, allow_mock=True)    # none given


def test_jev_factory_same_call_works_with_and_without_keys():           # the dry-run code needs no edit when the key arrives
    kw = dict(allow_mock=True, oracle=lambda t, h: [1] * 9, mock_options={"sharpen": 2.0}, dotenv=False)  # what a dry-run script passes
    mock = jev.make_jev_provider(env={}, **kw)                          # no key
    assert mock.is_mock and mock.sharpen == 2.0                         # option reached the mock
    real = jev.make_jev_provider(env={"TYPESAFE_API_KEY": "k"}, **kw)   # key arrives
    assert isinstance(real, jev.JevProvider) and not real.is_mock       # a real provider, mock options ignored


def test_jev_mock_reports_a_full_two_decimal_distribution():            # arm D's offline stand-in
    oracle = lambda ticket, history: [5, 3, 1, 1, 1, 1, 1, 1, 1]        # fixed weights
    m = jev.make_jev_provider(env={}, dotenv=False, allow_mock=True, oracle=oracle)  # explicit dry run
    b, t_in, t_out, lat = m.belief(TICKET, HISTORY)                     # the ModelArm contract
    assert m.is_mock and m.name == "mock" and b.sum() == pytest.approx(1.0)  # a mock, a distribution
    assert (b > 0).all() and np.allclose(b, np.round(b / b.sum(), 2), atol=0.01)  # every option has mass, reported to two decimals
    assert isinstance(t_in, int) and isinstance(t_out, int) and isinstance(lat, float)  # same field types as the real provider
    with pytest.raises(llm.MockNotAllowed):                             # never a results row
        m.result_tag()                                                  # default allow_mock=False
