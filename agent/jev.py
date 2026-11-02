"""Arm D: TypeSafe AI's Jev answers one typed choice question over the nine causes (API notes in agent/JEV_API.md)."""

from __future__ import annotations                                      # type hints may use newer syntax
import argparse                                                         # command line of the dry-run tool at the bottom
import json                                                             # request and response bodies are JSON
import time                                                             # latency is measured around the whole exchange
import urllib.error                                                     # HTTP error statuses arrive as exceptions in the standard library
import urllib.parse                                                     # host of the base URL, to recognise a server on this machine
import urllib.request                                                   # plain HTTPS client: no dependency beyond the standard library

import numpy as np                                                      # belief vectors

from agent import model_text as mt                                      # option sentences and observation formatter shared with arm C
from agent.llm import BaseProvider, MissingKey, MockProvider, effective_env, key_status, price_entry  # shared bookkeeping, mock and environment helpers
from contracts import MUST_FAULTS                                       # the nine causes, in belief-vector order

N = mt.N_OPTIONS                                                        # length of every belief vector
DEFAULT_BASE_URL = "https://api.typesafe.ai"                            # TypeSafe's API host (docs.typesafe.ai/api)
PATH = "/v1/systemone"                                                  # the one evaluation endpoint
DEFAULT_MODEL = "jev-1.13.0"                                            # pinned id; the alias jev-latest moves with releases (docs.typesafe.ai/models)
CLOUDFLARE_URL = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/run"  # Workers AI REST route (UNVERIFIED, see JEV_API.md)
CLOUDFLARE_MODEL = "typesafe/jev"                                       # the model name on Cloudflare
QUESTION_ID = "root_cause"                                              # our name for the one question; the API never shows it to the model
STATE_TOKEN_LIMIT = 32_000                                              # documented: tokens of state plus the longest question (docs.typesafe.ai/models)
GUARD_FRACTION = 0.6                                                    # refuse above this share of the limit, because our token estimate (4 characters per token) is rough
RETRY_STATUS = {429, 500, 502, 503, 504, 529}                           # rate limit, overload and transient server errors (docs: back off and retry)
USER_AGENT = "network-detective/1.0 (ESILV course project)"             # identifies us to the API


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")                      # hosts that mean 'a server on this machine'


def is_loopback(base_url: str) -> bool:                                 # base URL -> is the server on this machine?
    """True for http://127.0.0.1:..., http://localhost:... and http://[::1]:...; anything else is a remote host."""
    return (urllib.parse.urlparse(base_url).hostname or "").lower() in LOOPBACK_HOSTS  # hostname drops the port and the brackets


class JevError(RuntimeError):                                           # raised for every failure of the Jev exchange
    """The Jev API returned an error or something that does not match its documented shape."""


class ContextTooLong(JevError):                                         # the evidence would not fit in Jev's context
    """The request is too large for Jev's documented context; the caller decides what to drop."""


# ---- request ----------------------------------------------------------------------------------------------
def _observation_object(entry) -> dict:                                 # one history tuple -> one JSON object
    tool, command, output = mt.observation_fields(entry)                # validated fields; the label is not shown, as for arm C
    return {"tool": tool, "command": command, "output": mt.truncate_output(output)}  # same truncation as arm C


def state_object(ticket, history) -> dict:                              # structured alternative to the text state
    """The same evidence as mt.state_text, as a JSON object (Jev's documentation prefers named fields)."""
    return {                                                            # one named field per part
        "network": list(mt.NETWORK_CONTEXT),                            # design facts
        "ticket": mt.truncate_output(ticket),                           # what the user saw
        "observations": [_observation_object(e) for e in (history or [])],  # the tests so far, in order
    }


def build_request(ticket, history, model: str = DEFAULT_MODEL, order=None, option_keys: str = "letters", state_format: str = "text", route: str = "typesafe") -> dict:  # request body
    """One choice question over the nine options; the evidence text is identical to arm C's."""
    if state_format not in ("text", "object"):                          # only two shapes exist
        raise ValueError("state_format must be 'text' or 'object'")     # reject typos early
    state = mt.state_text(ticket, history) if state_format == "text" else state_object(ticket, history)  # evidence
    questions = {QUESTION_ID: {                                         # the single question
        "type": "choice",                                               # pick one option from a list
        "instructions": mt.QUESTION,                                    # same words as arm C
        "criteria": mt.option_criteria(order, option_keys),             # option key -> plain sentence, in the shown order
    }}
    if route == "typesafe":                                             # TypeSafe's own API
        return {"state": state, "model": model, "questions": questions}  # docs.typesafe.ai/api
    if route == "cloudflare":                                           # Workers AI REST
        return {"model": CLOUDFLARE_MODEL, "input": {"state": state, "questions": questions}}  # developers.cloudflare.com/ai/models/typesafe/jev
    raise ValueError("route must be 'typesafe' or 'cloudflare'")        # reject typos early


# ---- response ---------------------------------------------------------------------------------------------
def _prob(key: str, value) -> float:                                    # one probability from the response
    if isinstance(value, bool) or not isinstance(value, (int, float)):  # the schema says number
        raise JevError(f"probability for option {key} is not a number: {value!r}")  # malformed body
    if not 0.0 <= value <= 1.0 + 1e-9:                                  # the schema says 0..1
        raise JevError(f"probability for option {key} is outside 0 to 1: {value}")  # malformed body
    return float(min(value, 1.0))                                       # tolerate float printing


def parse_response(body: dict, order=None, option_keys: str = "letters") -> tuple[np.ndarray, int, int, str, int]:  # belief and usage
    """(belief over MUST_FAULTS, tokens_in, tokens_out, model that answered, options the API left out)."""
    order = mt.check_order(order)                                       # which cause each key shows
    if isinstance(body, dict) and "answers" not in body and isinstance(body.get("result"), dict):  # Cloudflare wraps the answer in "result"
        body = body["result"]                                           # unwrap
    try:                                                                # the documented shape
        answer = body["answers"][QUESTION_ID]                           # our one question
        usage = body["usage"]                                           # token counts
        probs = answer["probabilities"]                                 # option -> probability
        t_in, t_out = int(usage["input_tokens"]), int(usage["output_tokens"])  # billing fields
    except (KeyError, TypeError, ValueError):                           # something is missing or mistyped
        raise JevError(f"response does not match the documented shape: {str(body)[:300]}") from None  # show the start of the body
    if answer.get("type") != "choice" or not isinstance(probs, dict):   # wrong answer type
        raise JevError(f"expected a choice answer with probabilities, got {str(answer)[:300]}")  # malformed body
    keys = list(mt.option_criteria(order, option_keys))                 # keys we sent, in the shown order
    unknown = [k for k in probs if k not in keys]                       # keys we never offered
    if unknown:                                                         # the model answered outside the closed set: refuse rather than guess
        raise JevError(f"response names options we did not send: {unknown}")  # malformed body
    by_position = np.array([_prob(k, probs[k]) if k in probs else 0.0 for k in keys])  # missing options count as zero
    missing = sum(k not in probs for k in keys)                         # documented as never happening; counted if it does
    if by_position.sum() <= 0.0:                                        # nothing to normalise
        raise JevError("response carries no probability mass")          # malformed body
    belief = np.zeros(N)                                                # belief over MUST_FAULTS order
    belief[list(order)] = by_position / by_position.sum()               # renormalise: the API rounds to two decimals
    return belief, t_in, t_out, str(body.get("model", "")), missing     # everything the provider records


# ---- transport --------------------------------------------------------------------------------------------
def post_json(url: str, headers: dict, payload: dict, timeout: float = 30.0) -> tuple[int, dict, dict]:  # real HTTPS call
    """POST a JSON body; returns (status, decoded body, lower-cased response headers). Network errors propagate as OSError."""
    request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")  # standard-library request
    try:                                                                # success path
        with urllib.request.urlopen(request, timeout=timeout) as response:  # open the connection
            status, raw, got = response.status, response.read(), dict(response.headers.items())  # status, body, headers
    except urllib.error.HTTPError as err:                               # 4xx and 5xx statuses
        status, raw, got = err.code, err.read(), dict(err.headers.items())  # same three values
    try:                                                                # bodies are JSON, errors included
        body = json.loads(raw.decode("utf-8"))                          # decode
    except ValueError:                                                  # an HTML error page or an empty body
        body = {"raw": raw[:500].decode("utf-8", "replace")}            # keep the start for the message
    return status, body, {k.lower(): v for k, v in got.items()}         # header names are case-insensitive


def _error_text(status: int, body: dict, headers: dict) -> str:         # one readable line for an API error
    detail = body.get("detail") if isinstance(body, dict) else None     # TypeSafe: {"detail": {"error_type", "message"}}
    if isinstance(detail, dict):                                        # the documented-by-observation shape
        message = f"{detail.get('error_type', 'error')}: {detail.get('message', '')}"  # type and message
    elif isinstance(body, dict) and body.get("errors"):                 # Cloudflare: {"errors": [{"code", "message"}]}
        message = "; ".join(str(e.get("message", e)) for e in body["errors"])  # all messages
    else:                                                               # anything else
        message = str(body)[:300]                                       # the start of the body
    rid = headers.get("x-typesafe-request-id", "")                      # quote this to TypeSafe support
    return f"HTTP {status}: {message}" + (f" (request id {rid})" if rid else "")  # the API key never appears here


def simulated_transport(weights_fn):                                    # offline stand-in for post_json
    """A transport that answers in the documented response shape from weights_fn(state) over MUST_FAULTS; it reads the options from the request, so any option order works."""
    def transport(url, headers, payload, timeout):                      # same signature as post_json
        request = payload.get("input", payload)                         # the Cloudflare route nests the request under "input"
        w = np.asarray(weights_fn(request["state"]), dtype=float)       # weights over MUST_FAULTS
        w = w / w.sum()                                                 # a distribution
        criteria = request["questions"][QUESTION_ID]["criteria"]        # option key -> sentence, in the order this call showed
        probs = {key: round(float(w[mt.OPTION_TEXT.index(text)]), 2) for key, text in criteria.items()}  # each sentence identifies its cause; two decimals as in the docs
        best = max(probs, key=probs.get)                                # highest-probability option
        conf = (probs[best] - 1 / N) / (1 - 1 / N)                      # TypeSafe's documented Choice confidence formula
        answer = {"type": "choice", "choice": best, "confidence": round(conf, 2), "probabilities": probs}  # documented choice answer
        usage = {"input_tokens": mt.estimate_tokens(json.dumps(payload)), "output_tokens": 34}  # rough sizes; 34 is the output count in the docs' example
        body = {"model": DEFAULT_MODEL, "answers": {QUESTION_ID: answer}, "usage": usage}  # documented response shape
        return 200, body, {}                                            # status, body, headers

    return transport                                                    # the callable


# ---- provider ---------------------------------------------------------------------------------------------
class JevProvider(BaseProvider):                                        # arm D
    """Arm D: one Jev choice question per belief; no sampling knobs exist, so there is no temperature to set."""

    name = "jev"                                                        # provider name used in results rows
    sampling = "none (Jev has no sampling knobs)"                       # docs: temperature and top_p do not exist for Jev, so nothing is pinned

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, base_url: str = DEFAULT_BASE_URL, route: str = "typesafe", account_id: str = "", order=None, option_keys: str = "letters", state_format: str = "text", transport=None, sleep=time.sleep, clock=time.perf_counter, max_retries: int = 2, timeout: float = 30.0, require_order_seed: bool = False):  # transport/sleep/clock are injectable for tests
        if route not in ("typesafe", "cloudflare"):                     # only two documented routes
            raise ValueError("route must be 'typesafe' or 'cloudflare'")  # reject typos early
        if route == "cloudflare" and not account_id:                    # the URL needs it
            raise ValueError("the cloudflare route needs account_id")   # tell the caller
        super().__init__(CLOUDFLARE_MODEL if route == "cloudflare" else model, order, require_order_seed)  # model name recorded with results, option order, order-seed policy
        self.api_key = api_key                                          # sent as a bearer token, never printed
        self.base_url = base_url.rstrip("/")                            # TypeSafe host
        self.route = route                                              # which API
        self.local = route == "typesafe" and is_loopback(self.base_url)  # a Jev-compatible open model on this machine, not TypeSafe's Jev
        if self.local:                                                  # label it so that it can never be mistaken for the vendor's Jev
            self.name = "local-kev"                                     # results tag becomes local-kev:<model>, which also selects the latency-based agent cost
            self.sampling = "none sent (set by the local server)"       # this server's decoding is its own business, not the vendor's 'no knobs'
        self.account_id = account_id                                    # Cloudflare account, route "cloudflare" only
        self.option_keys = option_keys                                  # letters (same labels as arm C) or fault ids
        self.state_format = state_format                                # text (identical to arm C) or object (Jev's documented preference)
        self.is_mock = transport is not None                            # a custom transport means the answers are not from the real API
        self.transport = transport if transport is not None else post_json  # the HTTP function
        self.sleep = sleep                                              # pause between retries
        self.clock = clock                                              # seconds counter used around the exchange
        self.max_retries = max_retries                                  # extra attempts after a retryable failure (the SDK default is 2)
        self.timeout = timeout                                          # seconds per HTTP attempt
        self.model_seen = ""                                            # versioned model id reported by the last response
        self.missing_probs = 0                                          # options the API left out of `probabilities` (documented as never happening)

    def endpoint(self) -> tuple[str, dict]:                             # where and how to call
        """(url, headers) for the configured route; the headers hold the real key, so never log them."""
        url = self.base_url + PATH if self.route == "typesafe" else CLOUDFLARE_URL.format(account=self.account_id)  # route decides the host
        headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}  # both routes send JSON
        if self.api_key:                                                # a local server needs no key, so none is sent
            headers["Authorization"] = f"Bearer {self.api_key}"         # both vendor routes use a bearer token
        return url, headers                                             # used by _send

    def _check_size(self, request: dict) -> None:                       # guard against the documented context limit
        size = mt.estimate_tokens(json.dumps(request, ensure_ascii=False))  # rough tokens of the whole request
        if size > STATE_TOKEN_LIMIT * GUARD_FRACTION:                   # conservative, the estimate is rough
            raise ContextTooLong(f"request is about {size} tokens; Jev's limit is {STATE_TOKEN_LIMIT} for state plus the question")  # caller decides

    def _send(self, request: dict) -> tuple[dict, int]:                 # (response body, attempts used)
        url, headers = self.endpoint()                                  # target
        delay = 1.0                                                     # first back-off, doubled each time
        for attempt in range(self.max_retries + 1):                     # first try plus retries
            last = attempt == self.max_retries                          # no retry left after this attempt
            try:                                                        # one HTTP exchange
                status, body, got = self.transport(url, headers, request, self.timeout)  # status, decoded body, headers
            except OSError as err:                                      # DNS failure, refused connection, timeout
                if last:                                                # out of attempts
                    raise JevError(f"network error after {attempt + 1} attempts: {err}") from err  # infrastructure problem: do not hide it
                self.sleep(delay)                                       # wait before retrying
                delay *= 2                                              # exponential back-off
                continue                                                # next attempt
            if status == 200:                                           # success
                return body, attempt + 1                                # done
            if status in RETRY_STATUS and not last:                     # docs: back off and retry on 429/529
                try:                                                    # honour Retry-After when it is a number of seconds
                    wait = min(float(got.get("retry-after", delay)), 30.0)  # never wait more than 30 s
                except ValueError:                                      # an HTTP date or junk
                    wait = delay                                        # fall back to our own back-off
                self.sleep(wait)                                        # wait before retrying
                delay *= 2                                              # exponential back-off
                continue                                                # next attempt
            raise JevError(_error_text(status, body, got))              # 401, 403, 422 and exhausted retries
        raise JevError("unreachable")                                   # the loop always returns or raises

    def belief(self, ticket, history, order_seed=None):                 # the ModelArm contract, plus the optional order seed
        """Return (belief over MUST_FAULTS, tokens_in, tokens_out, latency_s). order_seed=(incident_seed, step) shuffles the options for this call; None keeps MUST_FAULTS order. Latency includes any back-off waits."""
        order, seed_logged = self.call_order(order_seed)                # the nine options in this call's order
        request = build_request(ticket, history, self.model, order, self.option_keys, self.state_format, self.route)  # one choice question, keys A to I assigned to that order
        self._check_size(request)                                       # fail before spending a request
        start = self.clock()                                            # start of the exchange
        body, attempts = self._send(request)                            # HTTP with retries
        latency = self.clock() - start                                  # wall-clock seconds, as a live agent would wait
        belief, t_in, t_out, seen, missing = parse_response(body, order, self.option_keys)  # typed probabilities, mapped back to MUST_FAULTS order
        self.model_seen = seen or self.model_seen                       # which version answered
        self.missing_probs += missing                                   # count surprises
        self.record(t_in, t_out, latency, api_calls=attempts, order=order, order_seed=seed_logged)  # bookkeeping and the last-call record
        self.last_call["model_seen"] = seen                             # the versioned model id that answered this call
        return belief, t_in, t_out, float(latency)                      # the four values ModelArm expects

    def stats(self) -> dict:                                            # totals for the run log
        """BaseProvider counters plus the version that answered and the number of options the API left out."""
        out = super().stats()                                           # shared counters
        out.update({"model_seen": self.model_seen, "missing_probs": self.missing_probs, "route": self.route})  # Jev specifics
        return out                                                      # plain dict


def make_jev_mock(oracle, **kwargs) -> MockProvider:                    # typed-form mock for arm D
    """MockProvider that reports a full two-decimal distribution, like Jev, instead of arm C's verbalised top-3."""
    return MockProvider(oracle, top_k=None, model=kwargs.pop("model", "mock-jev"), **kwargs)  # same oracle contract as arm C


def make_jev_provider(env=None, *, allow_mock: bool = False, oracle=None, mock_options=None, dotenv: bool = True, transport=None, **kwargs):  # arm D provider from the environment
    """TypeSafe if TYPESAFE_API_KEY is set, else Cloudflare if its token and account are set, else the mock (only if allow_mock); kwargs go to JevProvider, mock_options to the mock."""
    e = effective_env(env, dotenv)                                      # shell plus .env
    local_base = e.get("TYPESAFE_BASE_URL", "").strip()                 # a loopback address means an open model served on this machine
    if local_base and is_loopback(local_base):                          # local Jev-compatible server: no key, and the model must be named
        local_model = e.get("ND_JEV_MODEL", "").strip()                 # no default: jev-1.13.0 would mislabel the results
        if not local_model:                                             # stop rather than guess
            raise MissingKey("TYPESAFE_BASE_URL points at this machine, so ND_JEV_MODEL must name the model it serves (there is no default)")  # say so
        return JevProvider("", model=local_model, base_url=local_base, transport=transport, **kwargs)  # empty key: no Authorization header
    model = e.get("ND_JEV_MODEL", "").strip() or DEFAULT_MODEL          # pinned unless overridden
    if e.get("TYPESAFE_API_KEY"):                                       # the documented key variable
        base = e.get("TYPESAFE_BASE_URL", "").strip() or DEFAULT_BASE_URL  # SDK-documented override
        return JevProvider(e["TYPESAFE_API_KEY"], model=model, base_url=base, transport=transport, **kwargs)  # TypeSafe route
    if e.get("CLOUDFLARE_API_TOKEN") and e.get("CLOUDFLARE_ACCOUNT_ID"):  # alternative access path
        return JevProvider(e["CLOUDFLARE_API_TOKEN"], route="cloudflare", account_id=e["CLOUDFLARE_ACCOUNT_ID"], transport=transport, **kwargs)  # Cloudflare route
    if allow_mock:                                                      # dry-run path
        if oracle is None:                                              # the mock needs something to distort
            raise ValueError("the mock provider needs an oracle belief function")  # tell the caller
        return make_jev_mock(oracle, **(mock_options or {}))            # deterministic stand-in
    raise MissingKey("no TYPESAFE_API_KEY (or CLOUDFLARE_API_TOKEN with CLOUDFLARE_ACCOUNT_ID) found; set one (see agent/MODEL_ARMS.md) or pass allow_mock=True for a dry run")  # stop


# ---- command line: request preview and offline dry run ---------------------------------------------------------
def _sample_weights(state) -> list[float]:                              # toy weights for the dry run, read from the state text
    w = [1.0] * N                                                       # start flat
    text = str(state)                                                   # works for text and object states
    if "tool: named_status" in text and "(no output)" in text:          # the DNS process is gone
        w[0] = 12.0                                                     # dns_service_down
    elif "connection refused" in text:                                  # the ticket already points at the resolver
        w[0] = w[1] = 4.0                                               # dns_service_down and host_incorrect_dns
    return w                                                            # unnormalised weights are fine


def main(argv=None) -> int:                                             # entry point of `python -m agent.jev`
    """Print key status, the exact request for the sample incident, or an offline dry run through the real request code."""
    ap = argparse.ArgumentParser(description="Arm D tools (no network): key status, request preview, offline dry run")  # parser
    ap.add_argument("--status", action="store_true", help="show which keys and settings are present (never their values)")  # option
    ap.add_argument("--request", action="store_true", help="print the exact JSON request for the sample incident")  # option
    ap.add_argument("--dry-run", action="store_true", help="run JevProvider over a simulated transport, step by step")  # option
    ap.add_argument("--price-entry", action="store_true", help="print the providers.jev block for cost/constants")  # option
    ap.add_argument("--route", default="typesafe", choices=["typesafe", "cloudflare"], help="API route for --request")  # option
    args = ap.parse_args(argv)                                          # read the command line
    if args.status:                                                     # key presence
        for name, present in key_status().items():                      # one line per variable
            print(f"{name:24s} {'set' if present else 'not set'}")      # never the value
    if args.price_entry:                                                # block for the constants file
        print(json.dumps({"jev": price_entry("jev", DEFAULT_MODEL)}, indent=2))  # ready to paste under "providers"
    if args.request:                                                    # request preview
        probe = JevProvider("****", route=args.route, account_id="<account id>")  # key masked, nothing is sent
        url, headers = probe.endpoint()                                 # target and headers
        print(f"POST {url}\nAuthorization: Bearer ****\nContent-Type: {headers['Content-Type']}\n")  # request line and masked headers
        print(json.dumps(build_request(mt.SAMPLE_TICKET, mt.SAMPLE_HISTORY, probe.model, route=args.route), indent=2))  # body
    if args.dry_run:                                                    # offline run through the real request and response code
        provider = JevProvider("dry-run", transport=simulated_transport(_sample_weights))  # simulated transport marks it as a mock
        for k in range(len(mt.SAMPLE_HISTORY) + 1):                     # after the ticket, then after each observation
            b, t_in, t_out, lat = provider.belief(mt.SAMPLE_TICKET, mt.SAMPLE_HISTORY[:k], order_seed=(0, k))  # same call ModelArm makes
            print(f"step {k}: tokens {t_in}/{t_out}, latency {lat:.4f}s, option order {provider.last_call['order']}")  # sizes
            for fault, p in sorted(zip(MUST_FAULTS, b), key=lambda x: -x[1])[:3]:  # top three causes
                print(f"    {fault:36s} {p:.3f}")                       # belief
        print("stats:", provider.stats())                               # counters
        print("results tag:", provider.result_tag(allow_mock=True), "(refused without allow_mock)")  # the guard also covers simulated transports
    return 0                                                            # success


if __name__ == "__main__":                                              # run as a script
    raise SystemExit(main())                                            # exit code from main
