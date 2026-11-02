"""Arm C: a general language model gives a verbalised top-3 belief (Tian et al. 2023); providers, price table, mock."""

from __future__ import annotations                                      # type hints may use newer syntax
import argparse                                                         # command line of the dry-run tool at the bottom
import json                                                             # model replies are JSON; the mock writes the same JSON
import math                                                             # finiteness check on parsed probabilities
import os                                                               # environment variables hold the API keys
import re                                                               # code-fence stripping and dated model-id suffixes
import time                                                             # latency is measured around every model call
import zlib                                                             # stable checksum that seeds the mock's noise
from pathlib import Path                                                # location of the git-ignored .env file

import numpy as np                                                      # belief vectors

from agent import model_text as mt                                      # option sentences and observation formatter shared with arm D
from contracts import MUST_FAULTS                                       # the nine causes, in belief-vector order

N = mt.N_OPTIONS                                                        # length of every belief vector
TOP_K = 3                                                               # letters the model is asked to rank (Tian et al. 2023, "verbalised top-k")
REPO_ROOT = Path(__file__).resolve().parent.parent                      # repository root, where the git-ignored .env lives
DEFAULT_EFFORT = "low"                                                  # thinking depth requested from models that have the knob; a classification needs little
DEFAULT_MAX_TOKENS = 2048                                               # output budget per call; thinking tokens count against it on always-thinking models

# ---- prices -----------------------------------------------------------------------------------------------
PRICE_DATE = "2026-10-14"                                               # day every price below was read from its source
PRICE_SOURCES = {                                                       # where each provider's prices were read
    "anthropic": "https://platform.claude.com/docs/en/about-claude/pricing",  # Anthropic base input/output price per MTok
    "openai": "https://developers.openai.com/api/docs/pricing",         # OpenAI standard tier, prompts up to 272K tokens
    "jev": "https://docs.typesafe.ai/models",                           # TypeSafe: charged per input token, output free
}
PRICES = {                                                              # (provider, model) -> (USD per million input tokens, USD per million output tokens)
    ("anthropic", "claude-fable-5-1"): (10.00, 50.00),                  # most capable tier
    ("anthropic", "claude-fable-5"): (10.00, 50.00),                    # previous Fable
    ("anthropic", "claude-opus-5-5"): (4.00, 20.00),                    # current Opus
    ("anthropic", "claude-opus-5"): (5.00, 25.00),                      # previous Opus
    ("anthropic", "claude-opus-4-8"): (5.00, 25.00),                    # Opus 4.8
    ("anthropic", "claude-opus-4-7"): (5.00, 25.00),                    # Opus 4.7
    ("anthropic", "claude-opus-4-6"): (5.00, 25.00),                    # Opus 4.6: still accepts temperature
    ("anthropic", "claude-sonnet-5-5"): (2.00, 10.00),                  # current Sonnet
    ("anthropic", "claude-sonnet-5"): (2.00, 10.00),                    # previous Sonnet; the introductory price became the standard price
    ("anthropic", "claude-sonnet-4-6"): (3.00, 15.00),                  # Sonnet 4.6: still accepts temperature
    ("anthropic", "claude-haiku-5-5"): (0.10, 0.50),                    # current Haiku, prompts up to 100K tokens (0.50 / 2.50 above that)
    ("anthropic", "claude-haiku-4-5"): (1.00, 5.00),                    # Haiku 4.5: still accepts temperature
    ("openai", "gpt-6-astra"): (10.00, 50.00),                          # OpenAI flagship
    ("openai", "gpt-6.1-sol"): (2.00, 10.00),                           # OpenAI balanced
    ("openai", "gpt-6-sol"): (2.00, 10.00),                             # previous balanced; accepts reasoning effort "none"
    ("openai", "gpt-6-luna"): (0.10, 0.50),                             # OpenAI cheapest; accepts reasoning effort "none"
    ("openai", "gpt-4.1"): (2.00, 8.00),                                # non-reasoning: accepts temperature
    ("openai", "gpt-4.1-mini"): (0.40, 1.60),                           # non-reasoning: accepts temperature
    ("openai", "gpt-4.1-nano"): (0.10, 0.40),                           # non-reasoning: accepts temperature
    ("jev", "jev-1.13.0"): (0.042, 0.0),                                # Jev 1.13: input $42 per billion tokens, output free
    ("jev", "jev-latest"): (0.042, 0.0),                                # alias that moves with releases; same price today
    ("jev", "typesafe/jev"): (0.042, 0.0),                              # the Cloudflare Workers AI name of the same model
}


def price_per_mtok(provider: str, model: str) -> tuple[float, float]:   # (input, output) USD per million tokens
    """Look up a price; an unknown model raises instead of costing zero."""
    key = (provider, re.sub(r"-\d{8}$", "", model))                     # drop a dated-snapshot suffix such as -20251001
    if key not in PRICES:                                               # never guess a price
        raise KeyError(f"no price for {key}; add it to agent.llm.PRICES with its source and date")  # tell the reader what to do
    return PRICES[key]                                                  # (input, output) USD per million tokens


def cost_usd(provider: str, model: str, tokens_in: int, tokens_out: int) -> float:  # USD for one call or one incident
    """Money for the given token counts at the dated price (thinking tokens are already inside tokens_out)."""
    p_in, p_out = price_per_mtok(provider, model)                       # USD per million tokens
    return (tokens_in * p_in + tokens_out * p_out) / 1e6                # tokens times price, scaled from per-million


def price_entry(provider: str, model: str) -> dict:                     # block for cost/constants providers.<provider>
    """One model's dated price in the shape cost/constants_v1.json keeps under providers.<provider> (paste it into the next constants file)."""
    p_in, p_out = price_per_mtok(provider, model)                       # USD per million tokens
    return {"usd_per_mtok_in": p_in, "usd_per_mtok_out": p_out, "price_date": PRICE_DATE, "source": f"{PRICE_SOURCES[provider]} (model {model})"}  # same four keys as the constants file


# ---- results guard ----------------------------------------------------------------------------------------
class MockNotAllowed(RuntimeError):                                     # raised by the results guard
    """A results row would carry provider 'mock' without allow_mock=True."""


def results_tag(provider, allow_mock: bool = False) -> str:             # text for the provider column of a results row
    """The 'provider:model' text a results row may carry; a mock needs allow_mock=True and is then tagged 'mock:'."""
    if getattr(provider, "is_mock", False):                             # a mock, or a provider fed by a simulated transport
        if not allow_mock:                                              # a mock may never label real results
            raise MockNotAllowed("provider 'mock' cannot be written to a results row; pass allow_mock=True only for dry runs")  # stop the write
        return f"mock:{provider.model}"                                 # still clearly marked when allowed
    return f"{provider.name}:{provider.model}"                          # e.g. anthropic:claude-sonnet-5-5


def check_provider_column(value: str, allow_mock: bool = False) -> str:  # same rule for a plain string about to be written
    """Validate a provider string read from somewhere else (a CSV writer, a config file)."""
    if str(value).strip().lower().startswith("mock") and not allow_mock:  # catches "mock" and "mock:mock-1"
        raise MockNotAllowed(f"provider {value!r} cannot be written to a results row; pass allow_mock=True only for dry runs")  # stop the write
    return str(value)                                                   # unchanged when allowed


class MissingKey(RuntimeError):                                         # raised by the factory
    """No usable API key or model id in the environment."""


class MissingSDK(RuntimeError):                                         # raised when a vendor SDK is absent
    """The vendor SDK is not installed."""


# ---- prompt -----------------------------------------------------------------------------------------------
SYSTEM = " ".join([                                                     # system prompt of arm C: the task, nothing about calibration
    "You are an experienced network engineer.",                         # persona kept minimal
    "You are shown a ticket from a user of a small campus network, the tests run so far and nine possible causes.",  # what follows
    "Exactly one of the nine is the cause. You answer with JSON only.",  # single-fault assumption and output rule
])
ANSWER_FORMAT = [                                                       # how to answer: verbalised top-3, with placeholders so that no letter or number is suggested
    "Give the three most likely causes and, for each, the probability that it is the cause.",  # what to give
    "Probabilities are numbers between 0 and 1. Reply with a JSON object only, with no other text and no code fence.",  # format rule
    'Its keys are three option letters and its values their probabilities: {"<letter>": <probability>, "<letter>": <probability>, "<letter>": <probability>}',  # shape
]
CORRECTION = "That reply could not be used ({reason}). Reply again with the JSON object only: three option letters from A to I, each with a probability between 0 and 1."  # sent once on a parse failure


def build_messages(ticket, history, order=None) -> list[dict]:          # the prompt of one belief call
    """The single user message of arm C: evidence, question, lettered options (no 'none of the above'), answer format."""
    body = [mt.state_text(ticket, history), ""]                         # ticket and observations, shared with arm D
    body += ["QUESTION", mt.QUESTION, "", "OPTIONS", *mt.option_lines(order), ""]  # nine lettered options, closed set
    body += ANSWER_FORMAT                                               # how to answer
    return [{"role": "user", "content": "\n".join(body)}]               # one user turn


def add_correction(messages: list[dict], bad_reply: str, reason: str) -> list[dict]:  # prompt of the one retry
    """The conversation so far plus the unusable reply and a short request to answer again."""
    return messages + [                                                 # the original prompt first
        {"role": "assistant", "content": bad_reply or "(empty reply)"},  # what the model said, never an empty block
        {"role": "user", "content": CORRECTION.format(reason=reason)},  # why it was refused
    ]


# ---- parsing ----------------------------------------------------------------------------------------------
class ParseError(ValueError):                                           # raised by parse_topk and its helpers
    """A model reply could not be turned into a top-k answer."""


def _json_object(text: str) -> dict:                                    # reply text -> the JSON object inside it
    s = (text or "").strip()                                            # surrounding whitespace is not part of the answer
    if not s:                                                           # nothing came back (refusal, token limit, empty text block)
        raise ParseError("the reply is empty")                          # message is shown to the model on the retry
    s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", s)                      # drop a Markdown code fence if the model added one
    try:                                                                # the clean case: the whole reply is JSON
        obj = json.loads(s)                                             # strict JSON parser
    except json.JSONDecodeError:                                        # prose around the JSON, or broken JSON
        start, end = s.find("{"), s.rfind("}")                          # outermost braces
        if start < 0 or end <= start:                                   # no object at all
            raise ParseError("the reply contains no JSON object") from None  # nothing to salvage
        try:                                                            # second chance on the braces only
            obj = json.loads(s[start:end + 1])                          # strict again
        except json.JSONDecodeError as err:                             # still broken
            raise ParseError(f"the reply is not valid JSON ({err.msg})") from None  # cannot be repaired
    if not isinstance(obj, dict):                                       # a list or a bare number
        raise ParseError("the JSON is not an object of letter: probability pairs")  # wrong shape
    return obj                                                          # {"C": 0.6, "A": 0.25, ...}


def _probability(letter: str, value) -> float:                          # one JSON value -> probability in [0, 1]
    if isinstance(value, bool):                                         # True would silently become 1.0
        raise ParseError(f"the value for option {letter} is not a number")  # reject
    try:                                                                # numbers and numeric strings such as "0.6"
        x = float(value)                                                # conversion
    except (TypeError, ValueError):                                     # lists, None, text
        raise ParseError(f"the value for option {letter} is not a number") from None  # reject
    if not math.isfinite(x) or x < 0.0 or x > 1.0 + 1e-9:               # NaN, negative, or a percentage such as 60
        raise ParseError(f"probability {value} for option {letter} is outside 0 to 1")  # no guessing about percentages
    return min(x, 1.0)                                                  # tolerate 1.0000000001 from float printing


def parse_topk(text: str) -> dict[str, float]:                          # reply -> {letter: probability}
    """Parse the verbalised top-k reply; any violation raises ParseError (the caller retries once, then falls back)."""
    probs = {}                                                          # letter -> probability
    for key, value in _json_object(text).items():                       # every pair the model gave
        letter = str(key).strip().upper()                               # "a " counts as A
        if len(letter) != 1 or letter not in mt.LETTERS:                # not one of the nine options (a substring such as AB would pass a plain `in`)
            raise ParseError(f"{key!r} is not one of the option letters A to I")  # includes multi-letter keys
        if letter in probs:                                             # "A" and "a" both present
            raise ParseError(f"option {letter} is given twice")         # ambiguous
        probs[letter] = _probability(letter, value)                     # validated probability
    if not probs:                                                       # {} or only invalid pairs
        raise ParseError("no option letters were given")                # nothing to use
    if sum(probs.values()) <= 0.0:                                      # every probability is zero
        raise ParseError("all probabilities are zero")                  # carries no information
    return probs                                                        # at most nine pairs, each in [0, 1]


def belief_from_topk(probs: dict[str, float], order=None) -> np.ndarray:  # letters -> belief over MUST_FAULTS
    """Unnamed options share the left-over mass evenly (Tian et al.), then the vector is renormalised."""
    order = mt.check_order(order)                                       # which cause each letter shows
    by_letter = np.zeros(N)                                             # probability per letter position
    named = np.zeros(N, dtype=bool)                                     # which positions the model gave
    for letter, p in probs.items():                                     # copy the model's numbers
        pos = mt.LETTERS.index(letter)                                  # A -> 0, B -> 1, ...
        by_letter[pos], named[pos] = p, True                            # value and mark
    leftover = max(0.0, 1.0 - by_letter.sum())                          # mass the model did not assign (0 when its numbers sum above 1)
    if (~named).any():                                                  # at least one option unnamed
        by_letter[~named] = leftover / (~named).sum()                   # spread evenly over the unnamed options
    by_letter = by_letter / by_letter.sum()                             # renormalise (needed when the named values summed above 1)
    belief = np.zeros(N)                                                # belief over MUST_FAULTS order
    belief[list(order)] = by_letter                                     # letter position -> cause index
    return belief                                                       # sums to 1


# ---- providers --------------------------------------------------------------------------------------------
class BaseProvider:                                                     # parent of every belief provider
    """What every belief provider shares: name, model id, option order, counters, the last-call record and the results tag."""

    name = "base"                                                       # provider name used in results rows
    is_mock = False                                                     # True only for MockProvider
    sampling = "n/a"                                                    # how decoding was set; the vendor classes say more, and it is logged with every call

    def __init__(self, model: str, order=None, require_order_seed: bool = False):  # model id as the vendor names it
        self.model = model                                              # recorded with every result
        self.order = mt.check_order(order)                              # option order for calls without an order_seed (MUST_FAULTS order by default)
        self.require_order_seed = require_order_seed                    # True makes belief() refuse a call without order_seed: use it for result runs
        self.calls = 0                                                  # belief() calls served
        self.api_calls = 0                                              # requests actually sent (retries count)
        self.retries = 0                                                # belief() calls whose first reply could not be parsed
        self.parse_failures = 0                                         # belief() calls that ended in the uniform fallback
        self.tokens_in = 0                                              # input tokens over all calls
        self.tokens_out = 0                                             # output tokens over all calls
        self.latency_s = 0.0                                            # seconds spent in calls
        self.last_call = {}                                             # record of the latest belief() call for the runner's log; {} before the first call

    def call_order(self, order_seed) -> tuple[tuple[int, ...], int | tuple[int, ...] | None]:  # option order of one call
        """(order, seed as logged): a permutation drawn from order_seed, or the fixed order when order_seed is None."""
        if order_seed is None and self.require_order_seed:              # a result run must randomise the order
            raise ValueError("order_seed is required here (require_order_seed=True): pass (incident_seed, step)")  # fail loudly
        return mt.draw_order(order_seed, self.order)                    # numpy Generator seeded by order_seed, or the fixed order

    def record(self, tokens_in: int, tokens_out: int, latency_s: float, api_calls: int = 1, retried: bool = False, failed: bool = False, order=None, order_seed=None) -> None:  # update counters
        """Add one finished belief() call to the totals and keep its record in last_call."""
        self.calls += 1                                                 # one more belief
        self.api_calls += api_calls                                     # requests sent for it
        self.retries += int(retried)                                    # first reply unusable
        self.parse_failures += int(failed)                              # fell back to uniform
        self.tokens_in += tokens_in                                     # input tokens
        self.tokens_out += tokens_out                                   # output tokens
        self.latency_s += latency_s                                     # seconds
        self.last_call = {                                              # what the runner logs for this call
            "order": tuple(self.order if order is None else order),     # order[k] = index in MUST_FAULTS of the fault shown with the k-th letter
            "order_seed": order_seed,                                   # the seed that drew it (None = fixed order)
            "tokens_in": tokens_in, "tokens_out": tokens_out,           # usage of this call, retry included
            "latency_s": latency_s, "api_calls": api_calls,             # seconds and requests of this call
            "retried": retried, "parse_failed": failed,                 # format problems of this call
            "sampling": self.sampling,                                  # decoding actually used
        }

    def stats(self) -> dict:                                            # totals for the run log
        """Counters of this provider; parse_failures is the number of uniform fallbacks."""
        return {                                                        # plain dict, JSON-serialisable
            "provider": self.name, "model": self.model,                 # who answered
            "sampling": self.sampling,                                  # decoding actually used
            "calls": self.calls, "api_calls": self.api_calls,           # beliefs served and requests sent
            "retries": self.retries, "parse_failures": self.parse_failures,  # format problems
            "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,  # usage totals
            "latency_s": self.latency_s,                                # seconds in calls
        }

    def result_tag(self, allow_mock: bool = False) -> str:              # provider column of a results row
        """Delegates to results_tag, which refuses the mock unless allow_mock is True."""
        return results_tag(self, allow_mock)                            # raises MockNotAllowed for the mock


class LLMProvider(BaseProvider):                                        # parent of the real arm C providers
    """Arm C skeleton: build the prompt, ask the model, parse the top-3, retry once, else uniform and count it."""

    def __init__(self, model: str, order=None, clock=time.perf_counter, require_order_seed: bool = False):  # clock is injectable for tests
        super().__init__(model, order, require_order_seed)              # name, option order and counters
        self.clock = clock                                              # seconds counter used around every call

    def _complete(self, messages: list[dict]) -> tuple[str, int, int]:  # one request: (reply text, tokens in, tokens out)
        raise NotImplementedError                                       # filled in by each vendor class

    def belief(self, ticket, history, order_seed=None):                 # the ModelArm contract, plus the optional order seed
        """Return (belief over MUST_FAULTS, tokens_in, tokens_out, latency_s). order_seed=(incident_seed, step) shuffles the options for this call; None keeps MUST_FAULTS order. Tokens and latency include the retry."""
        order, seed_logged = self.call_order(order_seed)                # the nine options in this call's order
        messages = build_messages(ticket, history, order)               # the arm C prompt, letters A to I assigned to that order
        tokens_in = tokens_out = 0                                      # totals over both attempts
        latency = 0.0                                                   # seconds spent in the model calls
        result = None                                                   # filled when a reply parses
        for attempt in range(2):                                        # first try, then at most one retry
            start = self.clock()                                        # start of the call
            text, t_in, t_out = self._complete(messages)                # the vendor call (errors propagate: they are not parse failures)
            latency += self.clock() - start                             # time around the call only
            tokens_in, tokens_out = tokens_in + t_in, tokens_out + t_out  # usage fields from the response
            try:                                                        # turn the reply into a belief
                result = belief_from_topk(parse_topk(text), order)      # top-3 plus even spread, mapped back to MUST_FAULTS order
                break                                                   # done
            except ParseError as err:                                   # unusable reply
                if attempt == 0:                                        # a retry is still allowed
                    messages = add_correction(messages, text, str(err))  # show the model what was wrong (same option order)
        failed = result is None                                         # both replies were unusable
        if failed:                                                      # fall back to "no information"
            result = np.full(N, 1.0 / N)                                # uniform over the nine causes
        self.record(tokens_in, tokens_out, latency, api_calls=attempt + 1, retried=attempt == 1, failed=failed, order=order, order_seed=seed_logged)  # count it and keep the record
        return result, int(tokens_in), int(tokens_out), float(latency)  # the four values ModelArm expects


NO_TEMPERATURE = ("claude-opus-5", "claude-opus-4-8", "claude-opus-4-7", "claude-sonnet-5", "claude-haiku-5", "claude-fable", "claude-mythos")  # families whose API rejects temperature (docs 2026-10-14)
TAKES_EFFORT = ("claude-opus-5", "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6", "claude-sonnet-5", "claude-sonnet-4-6", "claude-haiku-5", "claude-fable", "claude-mythos")  # families that accept output_config.effort


def _rejects_temperature(err: Exception) -> bool:                       # did the API refuse the temperature parameter?
    """True for an HTTP 400 whose message names temperature: this model cannot be pinned."""
    return getattr(err, "status_code", None) == 400 and "temperature" in str(err).lower()  # SDK errors carry status_code


class AnthropicProvider(LLMProvider):                                   # arm C on Anthropic
    """Arm C on the Anthropic Messages API (SDK call shape checked against anthropic 1.9.0, the version in uv.lock)."""

    name = "anthropic"                                                  # provider name used in results rows

    def __init__(self, model: str, client=None, api_key: str | None = None, effort: str = DEFAULT_EFFORT, max_tokens: int = DEFAULT_MAX_TOKENS, order=None, clock=time.perf_counter, require_order_seed: bool = False):  # client is injectable for tests
        super().__init__(model, order, clock, require_order_seed)       # prompt order and clock
        self.client = client if client is not None else _anthropic_client(api_key)  # real SDK client unless a fake is given
        self.effort = effort if model.startswith(TAKES_EFFORT) else ""  # send the effort knob only where it exists
        self.pin_temperature = not model.startswith(NO_TEMPERATURE)     # newest models reject temperature with a 400
        self.max_tokens = max_tokens                                    # output budget per call

    @property                                                           # read like an attribute
    def sampling(self) -> str:                                          # what decoding was actually used
        """'temperature=0' or 'provider default': log it, because the second is not reproducible."""
        return "temperature=0" if self.pin_temperature else "provider default (model rejects temperature)"  # for the run log

    def _complete(self, messages: list[dict]) -> tuple[str, int, int]:  # one Messages API request
        kwargs = {"model": self.model, "max_tokens": self.max_tokens, "system": SYSTEM, "messages": messages}  # the required parts
        if self.effort:                                                 # models that have the effort knob
            kwargs["output_config"] = {"effort": self.effort}           # shallow thinking: the task is a classification
        if self.pin_temperature:                                        # models that still accept it
            kwargs["extra_body"] = {"temperature": 0}                   # the 1.x SDK has no temperature argument, so it goes in the body
        try:                                                            # the request
            response = self.client.messages.create(**kwargs)            # SDK call (retries 429/5xx itself)
        except Exception as err:                                        # an API refusal of temperature on a model not in NO_TEMPERATURE
            if not (self.pin_temperature and _rejects_temperature(err)):  # any other error
                raise                                                   # infrastructure problem: do not hide it
            self.pin_temperature = False                                # remember: this model cannot be pinned
            kwargs.pop("extra_body")                                    # resend without temperature
            response = self.client.messages.create(**kwargs)            # second request, no sampling parameter
        text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")  # thinking blocks are skipped
        u = response.usage                                              # token counts from the response
        t_in = u.input_tokens + (getattr(u, "cache_creation_input_tokens", 0) or 0) + (getattr(u, "cache_read_input_tokens", 0) or 0)  # all input tokens
        return text, int(t_in), int(u.output_tokens)                    # output_tokens already includes thinking tokens


def _anthropic_client(api_key: str | None):                             # real SDK client, imported only when needed
    try:                                                                # the SDK is an optional dependency
        import anthropic                                                # noqa: PLC0415 - lazy on purpose, offline tests never need it
    except ImportError as err:                                          # not installed
        raise MissingSDK("the anthropic package is not installed; run `uv sync --extra llm`") from err  # tell how to fix it
    return anthropic.Anthropic(api_key=api_key, timeout=120.0)          # api_key None means the SDK reads ANTHROPIC_API_KEY itself


OPENAI_REASONING = ("gpt-5", "gpt-6", "o1", "o3", "o4")                 # model families that take a reasoning effort


class OpenAIProvider(LLMProvider):                                      # arm C on OpenAI
    """Arm C on the OpenAI Responses API (call shape checked against openai 3.22.0, the version in uv.lock)."""

    name = "openai"                                                     # provider name used in results rows

    def __init__(self, model: str, client=None, api_key: str | None = None, effort: str = DEFAULT_EFFORT, max_tokens: int = DEFAULT_MAX_TOKENS, order=None, clock=time.perf_counter, require_order_seed: bool = False):  # client is injectable for tests
        super().__init__(model, order, clock, require_order_seed)       # prompt order and clock
        self.client = client if client is not None else _openai_client(api_key)  # real SDK client unless a fake is given
        self.reasoning = model.startswith(OPENAI_REASONING)             # reasoning families take reasoning.effort
        self.effort = effort                                            # requested reasoning depth ("none" only on models that allow it)
        self.pin_temperature = (not self.reasoning) or effort == "none"  # docs: remove temperature unless reasoning effort is none
        self.max_tokens = max_tokens                                    # output budget per call (reasoning tokens count against it)

    @property                                                           # read like an attribute
    def sampling(self) -> str:                                          # what decoding was actually used
        """'temperature=0' or 'provider default': log it, because the second is not reproducible."""
        return "temperature=0" if self.pin_temperature else "provider default (reasoning models take no temperature)"  # for the run log

    def _complete(self, messages: list[dict]) -> tuple[str, int, int]:  # one Responses API request
        kwargs = {"model": self.model, "instructions": SYSTEM, "input": messages, "max_output_tokens": self.max_tokens}  # the required parts
        if self.reasoning:                                              # reasoning families
            kwargs["reasoning"] = {"effort": self.effort}               # depth knob
        if self.pin_temperature:                                        # allowed combinations only
            kwargs["temperature"] = 0                                   # deterministic decoding where the API allows it
        try:                                                            # the request
            response = self.client.responses.create(**kwargs)           # SDK call
        except Exception as err:                                        # an API refusal of temperature on a model we expected to accept it
            if not (self.pin_temperature and _rejects_temperature(err)):  # any other error
                raise                                                   # infrastructure problem: do not hide it
            self.pin_temperature = False                                # remember: this model cannot be pinned
            kwargs.pop("temperature")                                   # resend without temperature
            response = self.client.responses.create(**kwargs)           # second request
        u = response.usage                                              # token counts from the response
        return response.output_text or "", int(u.input_tokens), int(u.output_tokens)  # output_tokens includes reasoning tokens


def _openai_client(api_key: str | None):                                # real SDK client, imported only when needed
    try:                                                                # the SDK is an optional dependency
        import openai                                                   # noqa: PLC0415 - lazy on purpose, offline tests never need it
    except ImportError as err:                                          # not installed
        raise MissingSDK("the openai package is not installed; run `uv sync --extra llm`") from err  # tell how to fix it
    return openai.OpenAI(api_key=api_key, timeout=120.0)                # api_key None means the SDK reads OPENAI_API_KEY itself


class MockProvider(BaseProvider):                                       # offline stand-in
    """Deterministic stand-in for arm C or D (dry runs and tests only; its beliefs are never results)."""

    name = "mock"                                                       # provider name; results_tag refuses it unless allow_mock=True
    is_mock = True                                                      # lets guards recognise it
    sampling = "mock (no model, seeded)"                                # nothing was sampled from a language model

    def __init__(self, oracle, sharpen: float = 1.0, noise: float = 0.0, seed: int = 0, top_k: int | None = TOP_K, latency_s: float = 0.0, order=None, model: str = "mock-1", require_order_seed: bool = False):  # oracle(ticket, history) -> 9 weights
        super().__init__(model, order, require_order_seed)              # name, option order and counters
        self.oracle = oracle                                            # function giving the belief the mock will distort
        self.sharpen = sharpen                                          # power applied to the oracle: >1 overconfident, <1 underconfident
        self.noise = noise                                              # sigma of seeded log-normal noise on the oracle (0 = none)
        self.seed = seed                                                # makes the noise reproducible
        self.top_k = top_k                                              # 3 mimics arm C's verbalised answer; None mimics arm D's full typed distribution
        self.fixed_latency_s = latency_s                                # pretend latency per call

    def belief(self, ticket, history, order_seed=None):                 # the ModelArm contract, plus the optional order seed
        """Oracle belief, noised, sharpened, then reduced to what the real arm would report, through this call's option order."""
        order, seed_logged = self.call_order(order_seed)                # the nine options in this call's order
        messages = build_messages(ticket, history, order)               # builds the real prompt, so prompt bugs show up in dry runs
        b = np.asarray(self.oracle(ticket, history), dtype=float)       # belief the mock starts from
        if b.shape != (N,) or (b < 0).any() or b.sum() <= 0:            # wrong shape or no mass
            raise ValueError(f"oracle must return {N} non-negative weights over MUST_FAULTS, got {b!r}")  # fail loudly
        b = b / b.sum()                                                 # a distribution
        if self.noise > 0:                                              # optional reproducible jitter
            digest = zlib.crc32(repr((ticket, history)).encode("utf-8"))  # same input -> same noise, in any process
            rng = np.random.default_rng([self.seed, digest])            # seeded by the call's input
            b = b * np.exp(rng.normal(0.0, self.noise, N))              # multiplicative noise keeps zeros at zero
            b = b / b.sum()                                             # distribution again
        b = b ** self.sharpen                                           # controlled sharpening
        b = b / b.sum()                                                 # distribution again
        if self.top_k is None:                                          # typed form (arm D): every option gets a rounded probability
            out = np.round(b, 2)                                        # Jev's documented examples show two decimals
            reply = json.dumps({mt.LETTERS[pos]: float(out[idx]) for pos, idx in enumerate(order)})  # for the token estimate
            result = out / out.sum() if out.sum() > 0 else np.full(N, 1.0 / N)  # keep it a distribution
        else:                                                           # verbalised form (arm C): top-k letters with two-decimal probabilities
            by_letter = b[list(order)]                                  # probability per letter position: letter pos shows cause order[pos]
            best = np.argsort(-by_letter, kind="stable")[: self.top_k]  # most likely letters
            reply = json.dumps({mt.LETTERS[pos]: round(float(by_letter[pos]), 2) for pos in best})  # what a model would write
            result = belief_from_topk(parse_topk(reply), order)         # through the real parser, mapped back to MUST_FAULTS order
        tokens_in = mt.estimate_tokens(SYSTEM + messages[0]["content"])  # rough, flagged as an estimate
        tokens_out = mt.estimate_tokens(reply)                          # rough, flagged as an estimate
        self.record(tokens_in, tokens_out, self.fixed_latency_s, order=order, order_seed=seed_logged)  # same bookkeeping as the real providers
        return result, tokens_in, tokens_out, float(self.fixed_latency_s)  # the four values ModelArm expects


# ---- environment and factory --------------------------------------------------------------------------------
def read_dotenv(path=None) -> dict[str, str]:                           # git-ignored file -> {KEY: value}
    """Parse KEY=VALUE lines of the repo-root .env; {} when the file does not exist. Values are never printed."""
    path = Path(path) if path else REPO_ROOT / ".env"                   # our .env, never ~/nika/.env
    if not path.is_file():                                              # no file, no keys
        return {}                                                       # nothing to add
    out = {}                                                            # parsed pairs
    for raw in path.read_text(encoding="utf-8").splitlines():           # one pair per line
        line = raw.strip()                                              # no surrounding blanks
        if not line or line.startswith("#") or "=" not in line:         # blank, comment or junk
            continue                                                    # skip
        if line.startswith("export "):                                  # shell-style line
            line = line[len("export "):]                                # drop the keyword
        key, value = line.split("=", 1)                                 # split on the first '='
        value = value.strip()                                           # no surrounding blanks
        if value[:1] in ("'", '"') and value[-1:] == value[:1] and len(value) >= 2:  # quoted value
            value = value[1:-1]                                         # drop the quotes
        elif " #" in value:                                             # unquoted trailing comment
            value = value.split(" #", 1)[0].strip()                     # drop it
        out[key.strip()] = value                                        # keep
    return out                                                          # may be empty


def effective_env(env=None, dotenv: bool = True) -> dict[str, str]:     # variables the factories read
    """The shell environment, plus .env values for variables the shell does not set (the shell wins)."""
    base = dict(os.environ if env is None else env)                     # copy, never mutate os.environ
    if dotenv and env is None:                                          # only the real environment is topped up from the file
        for key, value in read_dotenv().items():                        # file values
            base.setdefault(key, value)                                 # the shell wins
    return base                                                         # plain dict


def key_status(env=None, dotenv: bool = True) -> dict[str, bool]:       # which variables are set (never their values)
    """True/False per relevant variable; safe to print."""
    e = effective_env(env, dotenv)                                      # shell plus .env
    names = ["ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ND_LLM_MODEL", "ND_LLM_PROVIDER", "ND_LLM_EFFORT", "TYPESAFE_API_KEY", "ND_JEV_MODEL", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"]  # all variables this package reads
    return {name: bool(e.get(name)) for name in names}                  # presence only


def make_llm_provider(env=None, *, allow_mock: bool = False, oracle=None, mock_options=None, dotenv: bool = True, client=None, **kwargs):  # arm C provider from the environment
    """Anthropic if ANTHROPIC_API_KEY is set, else OpenAI if OPENAI_API_KEY is set, else the mock (only if allow_mock); kwargs go to the real provider, mock_options to the mock."""
    e = effective_env(env, dotenv)                                      # shell plus .env
    choice = e.get("ND_LLM_PROVIDER", "").strip().lower()               # explicit choice wins
    if choice not in ("", "anthropic", "openai", "mock"):               # typo guard
        raise ValueError(f"ND_LLM_PROVIDER must be anthropic, openai or mock, got {choice!r}")  # tell the user
    if not choice:                                                      # automatic choice
        choice = "anthropic" if e.get("ANTHROPIC_API_KEY") else "openai" if e.get("OPENAI_API_KEY") else "mock"  # first key found
    if choice == "mock":                                                # dry-run path
        if not allow_mock:                                              # results must never come from the mock
            raise MissingKey("no ANTHROPIC_API_KEY or OPENAI_API_KEY found; set one (see agent/MODEL_ARMS.md) or pass allow_mock=True for a dry run")  # stop
        if oracle is None:                                              # the mock needs something to distort
            raise ValueError("the mock provider needs an oracle belief function")  # tell the caller
        return MockProvider(oracle, **(mock_options or {}))             # deterministic stand-in
    key_name = "ANTHROPIC_API_KEY" if choice == "anthropic" else "OPENAI_API_KEY"  # variable of the chosen vendor
    if not e.get(key_name):                                             # chosen vendor without a key
        raise MissingKey(f"ND_LLM_PROVIDER={choice} but {key_name} is not set")  # stop
    model = e.get("ND_LLM_MODEL", "").strip()                           # the model is an experimental variable
    if not model:                                                       # no silent default
        raise MissingKey("ND_LLM_MODEL is not set; name the model explicitly (e.g. claude-sonnet-5-5)")  # stop
    cls = AnthropicProvider if choice == "anthropic" else OpenAIProvider  # vendor class
    effort = e.get("ND_LLM_EFFORT", "").strip() or DEFAULT_EFFORT       # thinking depth
    return cls(model, client=client, api_key=e[key_name], effort=effort, **kwargs)  # key passed explicitly, so a .env-only key works


# ---- cost estimate -------------------------------------------------------------------------------------------
def incident_tokens(calls: int, base_tokens: int, obs_tokens: int, out_tokens: int) -> tuple[int, int]:  # (input, output) tokens of one incident
    """Call k (0-based) re-sends the base prompt plus k observations, so input grows with the square of the number of calls."""
    t_in = calls * base_tokens + obs_tokens * calls * (calls - 1) // 2  # base every call, plus 0+1+...+(calls-1) observations
    return t_in, calls * out_tokens                                     # output is the same small answer every call


def cost_table(calls: int, base_tokens: int, obs_tokens: int, out_tokens: int, incidents: int = 100) -> list[tuple[str, str, float]]:  # (provider, model, USD) rows
    """USD for `incidents` incidents at every price in PRICES, cheapest first."""
    t_in, t_out = incident_tokens(calls, base_tokens, obs_tokens, out_tokens)  # tokens of one incident
    rows = [(prov, model, incidents * cost_usd(prov, model, t_in, t_out)) for (prov, model) in PRICES]  # one row per priced model
    return sorted(rows, key=lambda r: r[2])                             # cheapest first


# ---- command line: key status, prompt preview, mock dry run, cost table -------------------------------------------
def _sample_oracle(ticket, history):                                    # a toy belief for the dry run: favours DNS faults once named_status is dead
    w = np.ones(N)                                                      # start flat
    if any(h[0] == "named_status" and h[3] == "down" for h in history):  # the DNS process is gone
        w[0] = 12.0                                                     # dns_service_down
    elif "connection refused" in str(ticket):                           # the ticket already points at the resolver
        w[[0, 1]] = 4.0                                                 # dns_service_down and host_incorrect_dns
    return w                                                            # unnormalised weights are fine


def main(argv=None) -> int:                                             # entry point of `python -m agent.llm`
    """Print key status, the prompt preview, a mock dry run or the cost table."""
    ap = argparse.ArgumentParser(description="Arm C tools (no network): key status, prompt preview, mock dry run, cost table")  # parser
    ap.add_argument("--status", action="store_true", help="show which keys and settings are present (never their values)")  # option
    ap.add_argument("--prompt", action="store_true", help="print the arm C prompt for the sample incident")  # option
    ap.add_argument("--dry-run", action="store_true", help="run the mock provider on the sample incident, step by step")  # option
    ap.add_argument("--cost", action="store_true", help="print the cost of 100 incidents at every dated price")  # option
    ap.add_argument("--price-entry", nargs=2, metavar=("PROVIDER", "MODEL"), help="print the providers.<provider> block for cost/constants (e.g. anthropic claude-sonnet-5-5)")  # option
    ap.add_argument("--calls", type=int, default=5, help="belief calls per incident for --cost")  # option
    ap.add_argument("--base-tokens", type=int, default=900, help="tokens of the fixed prompt part for --cost")  # option
    ap.add_argument("--obs-tokens", type=int, default=250, help="tokens added by each observation for --cost")  # option
    ap.add_argument("--out-tokens", type=int, default=40, help="output tokens per call for --cost")  # option
    args = ap.parse_args(argv)                                          # read the command line
    if args.status:                                                     # key presence
        for name, present in key_status().items():                      # one line per variable
            print(f"{name:24s} {'set' if present else 'not set'}")      # never the value
    if args.prompt:                                                     # prompt preview
        print(SYSTEM + "\n")                                            # system prompt
        print(build_messages(mt.SAMPLE_TICKET, mt.SAMPLE_HISTORY)[0]["content"])  # user message
    if args.dry_run:                                                    # mock run over the growing history
        provider = MockProvider(_sample_oracle, sharpen=1.5, seed=7)    # deterministic mock
        for k in range(len(mt.SAMPLE_HISTORY) + 1):                     # after the ticket, then after each observation
            b, t_in, t_out, lat = provider.belief(mt.SAMPLE_TICKET, mt.SAMPLE_HISTORY[:k], order_seed=(0, k))  # same call ModelArm makes
            print(f"step {k}: tokens {t_in}/{t_out}, latency {lat:.2f}s, option order {provider.last_call['order']}")  # sizes
            for fault, p in sorted(zip(MUST_FAULTS, b), key=lambda x: -x[1])[:3]:  # top three causes
                print(f"    {fault:36s} {p:.3f}")                       # belief
        print("stats:", provider.stats())                               # counters
        try:                                                            # the guard
            provider.result_tag()                                       # must refuse
        except MockNotAllowed as err:                                   # expected
            print("results guard:", err)                                # shows the refusal
    if args.price_entry:                                                # block for the constants file
        print(json.dumps({args.price_entry[0]: price_entry(*args.price_entry)}, indent=2))  # ready to paste under "providers"
    if args.cost:                                                       # price table
        print(f"prices dated {PRICE_DATE}; USD for 100 incidents, {args.calls} belief calls each")  # header
        for prov, model, usd in cost_table(args.calls, args.base_tokens, args.obs_tokens, args.out_tokens):  # cheapest first
            print(f"{prov:10s} {model:22s} {usd:9.4f}")                 # one row per model
    return 0                                                            # success


if __name__ == "__main__":                                              # run as a script
    raise SystemExit(main())                                            # exit code from main
