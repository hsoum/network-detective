"""Arms C and D on a local model (no API key): verbal and log-probability providers, a belief cache, and the factory."""

from __future__ import annotations                                      # type hints may use newer syntax
import hashlib                                                          # the cache key is a hash of the question
import json                                                             # request bodies, replies and cache lines are JSON
import math                                                             # exp() turns a log-probability into a probability
import time                                                             # latency is measured around every model call
import urllib.error                                                     # HTTP error statuses arrive as exceptions in the standard library
import urllib.request                                                   # plain HTTP client: no dependency beyond the standard library
from pathlib import Path                                                # location of the cache file

import numpy as np                                                      # belief vectors

from agent import llm                                                   # shared prompt, parser, base class and environment helpers
from agent import model_text as mt                                      # option sentences and evidence text shared with the other providers

N = mt.N_OPTIONS                                                        # length of every belief vector
DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"                          # Ollama's OpenAI-compatible address on this machine
DEFAULT_TIMEOUT = 120.0                                                 # seconds per request; a local model on a CPU can be slow
DEFAULT_SEED = 0                                                        # decoding seed sent with every request
DEFAULT_TOP_LOGPROBS = 20                                               # alternatives asked for the first answer token
TYPED_INSTRUCTION = "Reply with one option letter from A to I and nothing else."  # how arm D's local substitute is asked to answer
TYPED_SYSTEM = " ".join([                                               # system prompt of the one-letter form: the same task as arm C
    "You are an experienced network engineer.",                         # persona kept minimal, as in arm C
    "You are shown a ticket from a user of a small campus network, the tests run so far and nine possible causes.",  # what follows
    "Exactly one of the nine is the cause. You answer with one option letter only.",  # single-fault assumption and output rule
])


class LocalError(RuntimeError):                                         # raised for every failure of a local model call
    """The local server failed, or its reply cannot be turned into a belief (no silent uniform fallback)."""


# ---- transport --------------------------------------------------------------------------------------------
def post_chat(base_url: str, payload: dict, timeout: float = DEFAULT_TIMEOUT) -> dict:  # real HTTP call
    """POST {base_url}/chat/completions (OpenAI-compatible) and return the decoded JSON reply; any failure is a LocalError."""
    url = base_url.rstrip("/") + "/chat/completions"                    # the one route that is used
    request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")  # no key is sent
    try:                                                                # the exchange
        with urllib.request.urlopen(request, timeout=timeout) as response:  # open the connection
            raw = response.read()                                       # the whole body
    except urllib.error.HTTPError as err:                               # 4xx and 5xx statuses
        detail = err.read()[:300].decode("utf-8", "replace")            # the start of the error body
        raise LocalError(f"HTTP {err.code} from {url}: {detail}") from err  # say where and why
    except OSError as err:                                              # refused connection, DNS failure, timeout
        raise LocalError(f"cannot reach the local server at {url}: {err}") from err  # infrastructure problem: do not hide it
    try:                                                                # the body should be JSON
        return json.loads(raw.decode("utf-8"))                          # decoded reply
    except ValueError as err:                                           # an HTML page or an empty body
        raise LocalError(f"the reply from {url} is not JSON: {raw[:200]!r}") from err  # keep the start for the message


def _first_choice(body) -> dict:                                        # reply body -> its first choice
    choices = body.get("choices") if isinstance(body, dict) else None   # OpenAI-style list of choices
    if not choices or not isinstance(choices[0], dict):                 # nothing usable
        raise LocalError(f"the reply has no choices: {str(body)[:200]}")  # tell the reader what came back
    return choices[0]                                                   # the one choice that was asked for


def _usage(body: dict) -> tuple[int, int]:                              # reply body -> (tokens in, tokens out)
    usage = body.get("usage") or {}                                     # servers may leave the block out
    return int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)  # missing counts are zero, not an error


# ---- providers --------------------------------------------------------------------------------------------
class _LocalBase(llm.BaseProvider):                                     # what both local providers share
    """Settings, the transport call with its timing, and the identity strings."""

    def __init__(self, model: str, base_url: str = DEFAULT_BASE_URL, seed: int = DEFAULT_SEED, timeout: float = DEFAULT_TIMEOUT, transport=None, clock=time.perf_counter, order=None, require_order_seed: bool = False):  # transport and clock are injectable for tests
        super().__init__(model, order, require_order_seed)              # model id, option order, counters
        self.base_url = base_url                                        # OpenAI-compatible root, ending in /v1
        self.seed = seed                                                # decoding seed
        self.timeout = timeout                                          # seconds per request
        self.transport = transport                                      # None means agent.local.post_chat, looked up at call time
        self.clock = clock                                              # seconds counter used around every call
        self.sampling = f"temperature=0, seed={seed}"                   # decoding actually requested; logged with every call

    @property                                                           # read like an attribute
    def tag(self) -> str:                                               # text for the provider column of a results row
        """'<name>:<model>', for example local:qwen3-8b."""
        return f"{self.name}:{self.model}"                              # same text as result_tag()

    def _send(self, payload: dict) -> tuple[dict, float]:               # one request: (reply body, seconds it took)
        send = self.transport if self.transport is not None else post_chat  # post_chat is read now, so tests can replace it
        start = self.clock()                                            # start of the call
        body = send(self.base_url, payload, self.timeout)               # the exchange (errors propagate: they are not parse failures)
        return body, self.clock() - start                               # reply and the time around the call only

    def _payload(self, messages: list[dict], max_tokens: int) -> dict:  # request body shared by both kinds
        return {"model": self.model, "messages": messages, "temperature": 0, "seed": self.seed, "max_tokens": max_tokens, "stream": False}  # pinned decoding, no streaming


class LocalVerbalProvider(_LocalBase):                                  # local substitute for arm C
    """Arm C on a local chat model: the arm C prompt, the top-3 parser, one correction retry, then LocalError."""

    name = "local"                                                      # provider name used in results rows

    def __init__(self, model: str, max_tokens: int = llm.DEFAULT_MAX_TOKENS, **kw):  # the rest goes to the base class
        super().__init__(model, **kw)                                   # shared settings
        self.max_tokens = max_tokens                                    # output budget per request

    def belief(self, ticket, history, order_seed=None):                 # the ModelArm contract, plus the optional order seed
        """Return (belief over MUST_FAULTS, tokens_in, tokens_out, latency_s); tokens and latency include the retry."""
        order, seed_logged = self.call_order(order_seed)                # the nine options in this call's order
        system = {"role": "system", "content": llm.SYSTEM}              # the arm C system prompt
        messages = llm.build_messages(ticket, history, order)           # the arm C prompt, letters A to I assigned to that order
        tokens_in = tokens_out = 0                                      # totals over both attempts
        latency = 0.0                                                   # seconds spent in the model calls
        result, reason = None, ""                                       # filled when a reply parses; last refusal reason
        for attempt in range(2):                                        # first try, then at most one retry
            body, seconds = self._send(self._payload([system] + messages, self.max_tokens))  # one request
            latency += seconds                                          # time around the call
            t_in, t_out = _usage(body)                                  # usage fields of the reply
            tokens_in, tokens_out = tokens_in + t_in, tokens_out + t_out  # both attempts count
            text = (_first_choice(body).get("message") or {}).get("content") or ""  # the reply text
            try:                                                        # turn the reply into a belief
                result = llm.belief_from_topk(llm.parse_topk(text), order)  # top-3 plus even spread, mapped back to MUST_FAULTS order
                break                                                   # done
            except llm.ParseError as err:                               # unusable reply
                reason = str(err)                                       # why, for the retry and for the error
                if attempt == 0:                                        # a retry is still allowed
                    messages = llm.add_correction(messages, text, reason)  # show the model what was wrong (same option order)
        failed = result is None                                         # both replies were unusable
        if failed:                                                      # same rule as llm.LLMProvider: fall back to "no information"
            result = np.full(len(order), 1.0 / len(order))              # uniform over the nine causes
        self.record(tokens_in, tokens_out, latency, api_calls=attempt + 1, retried=attempt == 1, failed=failed, order=order, order_seed=seed_logged)  # count it and keep the record
        self.last_call["model"] = self.model                            # who answered
        return result, int(tokens_in), int(tokens_out), float(latency)  # the four values ModelArm expects


class LocalTypedProvider(_LocalBase):                                   # local substitute for arm D
    """Arm D on a local chat model: it answers one option letter and the belief is read from the first token's log-probabilities."""

    name = "local-logprob"                                              # provider name used in results rows

    def __init__(self, model: str, top_logprobs: int = DEFAULT_TOP_LOGPROBS, **kw):  # the rest goes to the base class
        super().__init__(model, **kw)                                   # shared settings
        self.top_logprobs = top_logprobs                                # alternatives asked for the first token

    def _messages(self, ticket, history, order) -> list[dict]:          # the one-letter prompt: same evidence and options as arm C
        body = [mt.state_text(ticket, history), ""]                     # ticket and observations, shared with arm C
        body += ["QUESTION", mt.QUESTION, "", "OPTIONS", *mt.option_lines(order), "", TYPED_INSTRUCTION]  # question, lettered options, answer rule
        return [{"role": "system", "content": TYPED_SYSTEM}, {"role": "user", "content": "\n".join(body)}]  # system and user turn

    def belief(self, ticket, history, order_seed=None):                 # the ModelArm contract, plus the optional order seed
        """Return (belief over MUST_FAULTS, tokens_in, tokens_out, latency_s); the belief is the normalised probability of each option letter."""
        order, seed_logged = self.call_order(order_seed)                # the nine options in this call's order
        payload = self._payload(self._messages(ticket, history, order), 1)  # one answer token
        payload.update({"logprobs": True, "top_logprobs": self.top_logprobs})  # ask for the alternatives of that token
        body, latency = self._send(payload)                             # one request
        t_in, t_out = _usage(body)                                      # usage fields of the reply
        content = (_first_choice(body).get("logprobs") or {}).get("content") or []  # per-token log-probabilities
        if not content:                                                 # the server ignored logprobs
            raise LocalError(f"the server sent no logprobs for model {self.model}; this server cannot serve the log-probability form")  # say what is missing
        first = content[0]                                              # the first generated token
        alternatives = first.get("top_logprobs") or [first]             # its alternatives, or at least itself
        raw = {}                                                        # letter -> probability, before normalising
        for alt in alternatives:                                        # every alternative the server listed
            letter = str(alt.get("token", "")).strip()                  # " A" and "A" are the same letter
            if len(letter) == 1 and letter in mt.LETTERS and alt.get("logprob") is not None:  # exact uppercase option letters only
                raw[letter] = raw.get(letter, 0.0) + math.exp(float(alt["logprob"]))  # tokens of the same letter add up
        if not raw or sum(raw.values()) <= 0.0:                         # nothing usable among the alternatives
            raise LocalError(f"none of the top tokens is an option letter A to I (model {self.model}); the model did not answer with a letter")  # no uniform fallback
        by_letter = np.zeros(N)                                         # probability per letter position
        for letter, p in raw.items():                                   # copy the letter probabilities
            by_letter[mt.LETTERS.index(letter)] = p                     # A -> 0, B -> 1, ...
        belief = np.zeros(N)                                            # belief over MUST_FAULTS order
        belief[list(order)] = by_letter / by_letter.sum()               # normalise over the letters seen, map letter position -> cause index
        self.record(t_in, t_out, latency, order=order, order_seed=seed_logged)  # count it and keep the record
        self.last_call["model"] = self.model                            # who answered
        self.last_call["letter_probs"] = dict(raw)                      # the raw probability of each letter, before normalising
        return belief, int(t_in), int(t_out), float(latency)            # the four values ModelArm expects


# ---- cache ------------------------------------------------------------------------------------------------
class CachedProvider:                                                   # wraps any belief provider
    """Replays stored beliefs from a JSON-lines file; a hit returns the stored belief, tokens and the ORIGINAL latency, and sends nothing."""

    def __init__(self, inner, path):                                    # provider to wrap, cache file
        self.inner = inner                                              # the provider that answers misses
        self.path = Path(path)                                          # JSON-lines file, one line per miss
        self.hits = self.misses = 0                                     # counters of this run
        self.last_call: dict = {}                                       # record of the latest call
        self.entries: dict = {}                                         # key -> stored answer
        if self.path.is_file():                                         # a second run starts warm
            for line in self.path.read_text(encoding="utf-8").splitlines():  # one entry per line
                if line.strip():                                        # skip blank lines
                    entry = json.loads(line)                            # a damaged line raises: a silent skip would hide lost answers
                    self.entries[entry["key"]] = entry                  # later lines win

    @property                                                           # read like an attribute
    def tag(self) -> str:                                               # provider column of a results row
        """The wrapped provider's results tag (a mock keeps its 'mock:' mark)."""
        return self.inner.result_tag(allow_mock=True)                   # part of every cache key

    @property                                                           # read like an attribute
    def sampling(self) -> str:                                          # decoding of the wrapped provider
        return self.inner.sampling                                      # passed through

    @property                                                           # read like an attribute
    def is_mock(self) -> bool:                                          # mock flag of the wrapped provider
        return bool(getattr(self.inner, "is_mock", False))              # passed through

    def result_tag(self, allow_mock: bool = False) -> str:              # provider column of a results row
        return self.inner.result_tag(allow_mock=allow_mock)             # the guard of the wrapped provider applies

    def __getattr__(self, name):                                        # everything else (model, name, ...) comes from the wrapped provider
        if name == "inner":                                             # not set yet (during construction): avoid endless recursion
            raise AttributeError(name)                                  # plain attribute error
        return getattr(self.inner, name)                                # passed through

    def key(self, ticket, history, order_seed=None) -> str:             # question -> cache key
        """Hash of provider tag, ticket, history and the option order of this call."""
        order = mt.draw_order(order_seed, getattr(self.inner, "order", None))[0]  # the order the inner provider would use
        text = json.dumps([self.tag, str(ticket), [list(e) for e in history or []], list(order)], default=str, ensure_ascii=False)  # everything that changes the prompt
        return hashlib.sha256(text.encode("utf-8")).hexdigest()         # fixed-length key

    def belief(self, ticket, history, order_seed=None):                 # the ModelArm contract
        """A stored answer when the same question was asked before, else ask the wrapped provider and store the answer."""
        key = self.key(ticket, history, order_seed)                     # which question
        if key in self.entries:                                         # asked before
            e = self.entries[key]                                       # the stored answer
            self.hits += 1                                              # count it
            self.last_call = dict(e.get("last_call") or {})             # the record of the original call
            return np.asarray(e["belief"], dtype=float), int(e["tokens_in"]), int(e["tokens_out"]), float(e["latency_s"])  # nothing is sent
        b, t_in, t_out, latency = self.inner.belief(ticket, history, order_seed=order_seed)  # ask the real provider
        self.misses += 1                                                # count it
        self.last_call = getattr(self.inner, "last_call", {})           # the record of this call
        entry = {"key": key, "tag": self.tag, "belief": [float(x) for x in b], "tokens_in": int(t_in), "tokens_out": int(t_out), "latency_s": float(latency), "last_call": self.last_call}  # what is stored
        self.entries[key] = entry                                       # available at once
        self.path.parent.mkdir(parents=True, exist_ok=True)             # the folder may not exist yet
        with open(self.path, "a", encoding="utf-8") as f:               # append one line per miss
            f.write(json.dumps(entry, default=str, ensure_ascii=False) + "\n")  # JSON line
        return b, t_in, t_out, latency                                  # as the wrapped provider answered

    def stats(self) -> dict:                                            # totals for the run log
        """The wrapped provider's counters plus the cache's hits and misses."""
        out = dict(self.inner.stats()) if hasattr(self.inner, "stats") else {}  # shared counters
        out.update({"hits": self.hits, "misses": self.misses})          # this run's cache counters
        return out                                                      # plain dict


# ---- factory ----------------------------------------------------------------------------------------------
def make_local_provider(kind: str, env=None, transport=None, **kwargs):  # "verbal" or "typed" -> provider
    """A LocalVerbalProvider (arm C) or LocalTypedProvider (arm D) from ND_LOCAL_MODEL and the optional ND_LOCAL_BASE_URL; kwargs go to the provider."""
    if kind not in ("verbal", "typed"):                                 # typo guard
        raise ValueError(f"kind must be 'verbal' or 'typed', got {kind!r}")  # tell the caller
    e = llm.effective_env(env)                                          # shell plus .env when env is None
    model = e.get("ND_LOCAL_MODEL", "").strip()                         # the model is an experimental variable
    if not model:                                                       # no silent default
        raise llm.MissingKey("ND_LOCAL_MODEL is not set; name the local model explicitly (for example the name Ollama lists)")  # stop
    base = e.get("ND_LOCAL_BASE_URL", "").strip() or DEFAULT_BASE_URL   # optional server address
    cls = LocalVerbalProvider if kind == "verbal" else LocalTypedProvider  # which form
    return cls(model, base_url=base, transport=transport, **kwargs)     # built, nothing is sent yet
