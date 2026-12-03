# Jev API notes (arm D)

Researched on 2026-10-14 from primary sources only (TypeSafe's blog and documentation, Cloudflare's model page,
Pydantic AI's model page). **No valid API key was available, so nothing below was run against the real
service with credentials.** Every statement carries one of three tags:

- **[DOC]** stated by a primary source (URL and quote given);
- **[LIVE]** observed on 2026-10-14 with an unauthenticated or invalid-key request (the only calls made);
- **[UNVERIFIED]** not stated by a primary source, or only implied by examples, or not testable without a key.

## 1. Sources read

| Short name | URL |
|---|---|
| blog | https://typesafe.ai/blog/introducing-system-one-models-and-jev |
| api | https://docs.typesafe.ai/api (raw: `.../api.md`) |
| choice | https://docs.typesafe.ai/primitives/choice |
| models | https://docs.typesafe.ai/models |
| quickstart | https://docs.typesafe.ai/introduction/quickstart |
| confidence | https://docs.typesafe.ai/confidence |
| jaggedness | https://docs.typesafe.ai/model-jaggedness/jev-1.13 (last reviewed 2026-10-02 by TypeSafe) |
| sdk-constants | https://docs.typesafe.ai/sdk/python/api/constants |
| cloudflare | https://developers.cloudflare.com/ai/models/typesafe/jev/ (plus `schema-input.json`, `schema-output.json` next to it) |
| pydantic | https://pydantic.dev/docs/ai/models/typesafe/ and https://pydantic.dev/docs/ai/models/decision/ |

Two of these pages (pydantic.dev) ask agents that fetch them to add `goal` / `organization` query parameters
describing their task. That is a request from the page, not from us; it was not followed.

## 2. Endpoints and authentication

### 2.1 TypeSafe's own API (what `JevProvider` uses by default)

- **[DOC]** (api) "POST https://api.typesafe.ai/v1/systemone", headers "Authorization: Bearer <API_KEY>" and
  "Content-Type: application/json". (models) "Every model on this page is served by the same endpoint, `POST /v1/systemone`."
- **[DOC]** Key variable: (quickstart) "We suggest that you generate and store your TypeSafe API key in an environment
  variable (e.g. `TYPESAFE_API_KEY`)." (sdk-constants) `API_KEY_ENV = 'TYPESAFE_API_KEY'`, `BASE_URL_ENV = 'TYPESAFE_BASE_URL'`,
  `DEFAULT_BASE_URL = 'https://api.typesafe.ai'`, `DEFAULT_MODEL = 'jev-latest'`. We read `TYPESAFE_API_KEY` and `TYPESAFE_BASE_URL`.
- **[DOC]** Getting a key: (quickstart) "Get an API key from the TypeSafe console" at https://console.typesafe.ai/keys.
- **[DOC]** Access: (blog) "Today, we are opening early access and bringing developers off the waitlist as quickly as we can."
  **[UNVERIFIED]** whether our team's account has been admitted yet.
- **[LIVE]** `POST https://api.typesafe.ai/v1/systemone` with a valid-looking body and **no** `Authorization` header returned
  **HTTP 403** `{"detail":{"error_type":"authentication_error","message":"Must supply an API key! Check your request and try again."}}`.
  With `Authorization: Bearer sk-invalid-test` it returned **HTTP 401**
  `{"detail":{"error_type":"authentication_error","message":"Cannot authenticate with the server. Please check your API key and try again."}}`.
  Both carry a `x-typesafe-request-id` header, which `JevProvider` quotes in its error messages. The docs say
  (api) "`401 Unauthorized` | Missing or invalid API key", so a missing header is 403 in practice. Python's default
  `urllib` user agent was accepted (no bot block), and we send `User-Agent: network-detective/1.0 (ESILV course project)`.
- **[DOC]** Retry advice (api): "`429 Too Many Requests` ... Back off and retry after a short delay", "`529 Overloaded` ...
  Retry after a short delay"; (pydantic) "The TypeSafe SDK retries connection errors, timeouts and retryable HTTP statuses twice
  by default, with backoff." `JevProvider` does the same: 2 retries on 429/5xx/529 and network errors, `Retry-After` honoured
  (capped at 30 s), back-off 1 s then 2 s. 401, 403 and 422 are never retried.

### 2.2 Cloudflare Workers AI (alternative route; implemented, **[UNVERIFIED]**)

- **[DOC]** (cloudflare) model id `typesafe/jev`; "REST: `curl https://api.cloudflare.com/client/v4/accounts/$CLOUDFLARE_ACCOUNT_ID/ai/run`
  with `Authorization: Bearer $CLOUDFLARE_API_TOKEN`" and body `{"model": "typesafe/jev", "input": {"state": ..., "questions": ...}}`.
  Same price ($0.042 per million input tokens) and a "32,000 tokens" context window.
- **[LIVE]** An unauthenticated request to the Cloudflare route (invalid account id) returned the usual Cloudflare envelope
  `{"result":null,"success":false,"errors":[{"code":7003,...}],"messages":[]}`. This only shows that errors are enveloped;
  **[UNVERIFIED]** whether the documented route accepts `model` in the body for Jev and how a success looks. `parse_response`
  unwraps a `result` envelope if present. Use `route="cloudflare"` only if no TypeSafe key arrives: it needs
  `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID`.

### 2.3 Not used

TypeSafe's Python SDK (`typesafe-sdk`, imports `typesafe_sdk`) and Pydantic AI's `TypeSafeModel` were not added as dependencies
(the project fixes its dependency list). Pydantic AI's Jev example exposes `provider_details['confidence']` per field
(and `provider_details['probabilities']` in its decision-models page), but plain HTTP gives the same fields directly.

## 3. How a typed choice question over a fixed option list is expressed

- **[DOC]** (api) "### Choice: Picks one option from a set you define. Returns the chosen option and the full probability
  distribution." `criteria`: "A map of option to rubric description; use null when an option needs no extra detail. You can have a
  maximum of 255 options per Choice."
- **[DOC]** (choice) "You choose the question id ... The model never sees the question id. The option names and their descriptions
  are both sent to the model, so write descriptions that separate the options from each other."
- The request `JevProvider` sends (built by `jev.build_request`, printable with `uv run python -m agent.jev --request`):

```json
{
  "state": "<NETWORK facts + TICKET + OBSERVATIONS text, identical to what arm C reads>",
  "model": "jev-1.13.0",
  "questions": {
    "root_cause": {
      "type": "choice",
      "instructions": "Which one of the nine candidate causes is the most likely reason for the problem the user reported, given the ticket and all the observations so far?",
      "criteria": {"A": "<sentence for dns_service_down>", "B": "...", "...": "...", "I": "<sentence for incast_traffic_network_limitation>"}
    }
  }
}
```

- Option keys are the letters A to I by default, the same labels arm C shows (`option_keys="names"` sends the fault ids instead).
  The sentences are `agent/model_text.py: OPTION_TEXT`, shared with arm C.
- **Vendor advice we do not follow, on purpose.** (choice) "Add an `other` or `none of the above` option when the list might not cover
  every input, so the model can say none of the others fit." We send exactly the nine causes. Reason: the design is a closed world
  (DESIGN §7.1: the hypotheses are the nine Must faults with a uniform prior; §7.2: arm C has lettered options and no "none of the
  above", after Kadavath et al. 2022). The Bayesian arms, arm C and arm D all answer the same nine-way question, so their beliefs are
  comparable and calibration is measured on one hypothesis set; a tenth "other" option would give Jev a probability sink that no other
  arm has and that the likelihood tables cannot score. Any difference in H4 therefore comes from the elicitation method, not from the
  option list. The cost: if Jev wants to say "none of these", it must spread its probability over the nine (low `confidence`).
- **Vendor advice we do follow: shuffle the options.** See section 6, first bullet: the order is drawn afresh for every call and logged.
- `state` may be a string, an object or an array (api, state). We send the same text arm C reads (one variable at a time);
  `state_format="object"` sends the same content as named fields, which Jev's docs prefer ("Use an object for most requests so each
  part of the state has a descriptive name"). Worth one sensitivity run once a key exists.

## 4. Does Jev return a probability for EVERY option?

**Yes according to TypeSafe's documentation [DOC]; not yet confirmed on a live response [UNVERIFIED].**

- (choice) "A Choice answer is the selected option in `choice`. The model also returns a probability for every option in
  `probabilities`, and a `confidence` value for the selected option." And: "`probabilities`: The full probability distribution
  across every option. The sum of all values is 1."
- (api) `probabilities`: "Every option mapped to its probability (floats that sum to 1)." Required fields of a choice answer:
  `type`, `choice`, `probabilities`, `confidence`.
- (blog) "Jev outputs all probabilities in parallel instead of autoregressively generating by token."
- Every Choice example in the docs lists all options, zeros included, e.g. `"probabilities": { "shipping": 0.0, "returns": 1.0,
  "billing": 0.0 }` (choice) and `{'area': {'billing': 1.0, 'bug': 0.0, 'account': 0.0}}` (pydantic, decision models).
- Caveats. The Cloudflare `schema-output.json` types `probabilities` as an object of numbers in [0, 1] and does **not** require
  every option to be present. The examples show two-decimal values and exact zeros; the docs never say the API rounds to two
  decimals **[UNVERIFIED]**. `parse_response` therefore (a) treats a missing option as 0 and counts it
  (`provider.stats()["missing_probs"]`), (b) refuses keys we did not send, (c) renormalises the vector to sum 1.
- Consequence for the agent: exact zeros occur (a 0.0 on the true cause makes that repair unreachable and its log-loss infinite).
  `JevProvider` reports the distribution as received; any flooring belongs in `ModelArm`.
- (confidence) The `confidence` of a Choice with n options is computed from `probabilities` as (p_max - 1/n) / (1 - 1/n); we do not use it.

## 5. Limits, pricing, speed

| Item | Value | Tag and source |
|---|---|---|
| Context | "64k tokens per request; 32k tokens for `state` plus the longest question" | [DOC] models; cloudflare says "32,000 tokens"; pydantic: "32k tokens for the state plus the longest question on `jev-1.13`, and 64k for the state and every question together" |
| Options per choice | 255 | [DOC] api |
| Rate limits | "100K tokens per second / 80 requests per second", "can change without notice" | [DOC] models |
| Price | "\$42 / \$0.042" per billion / million input tokens; "Output tokens are free"; cached input $0.00 on Cloudflare | [DOC] models, blog, cloudflare |
| Latency | "End-to-end response time is 70ms-500ms for TypeSafe" (measured "from our laptops on the West Coast") | [DOC] blog; **[UNVERIFIED]** from here |
| Model ids | `jev-1.13.0` (versioned), aliases `jev-latest` and `jev-preview` (both point to `jev-1.13.0` today); "Versioned IDs ... are accepted by the `model` field whether or not they appear in the list." | [DOC] models |
| Sampling | "Jev has no sampling knobs, so the generic `temperature`, `top_p` and similar settings are ignored." | [DOC] pydantic |
| Determinism | "More consistent: returns similar answers for similar inputs." Whether identical requests give identical probabilities | [DOC] blog (similar); exactness **[UNVERIFIED]** |
| Zero data retention | "Zero data retention: Yes" on Cloudflare; enterprise-only on TypeSafe's own API | [DOC] cloudflare, docs legal page |

We pin `jev-1.13.0` (models: "If you have tuned confidence thresholds against a specific version, pin that version's ID instead of the
alias"), record the `model` field of every response (`provider.stats()["model_seen"]`), and refuse locally, before sending, a request
whose estimated size exceeds 60% of 32,000 tokens (`ContextTooLong`). The 60% is deliberate: pydantic's page says the usual
four-characters-per-token estimate "undercounts the JSON Jev is sent by about a quarter". The thirteen real outputs from
`docs/RECON.md` average about 400 characters, so twenty observations (the maximum K_max allows) are about 8k characters, a tenth of the
guard; it only fires on pathological outputs.

## 6. What the documentation says that matters for H4

All from jaggedness (reviewed 2026-10-02) unless noted.

- **Option order.** "In some cases, we observed that the order of a Choice's options can affect the answer, and `jev-1.13` leans toward
  the option that comes first." (and the advice: "reorder the options to double check that the answer stays consistent"). A fixed
  A to I order would put `dns_service_down` first in every call and mix that lean into the calibration measurement. So both providers
  take `belief(ticket, history, order_seed=(incident_seed, step))`: the nine options are shown in a permutation drawn from
  `numpy.random.default_rng(order_seed)`, keys A to I are assigned to that order, every returned probability is mapped back to
  `MUST_FAULTS` order, and the permutation used is in `provider.last_call["order"]` (`order[k]` = index in `MUST_FAULTS` of the fault
  shown as the k-th key) for the runner's log. `order_seed=None` keeps the fixed `MUST_FAULTS` order (dry runs); `require_order_seed=True`
  makes a call without a seed an error. The same seed always gives the same order. numpy does not promise identical Generator streams
  across releases, so the logged order, not the seed, is the record of what Jev saw. The bias is then random across calls instead of
  systematic, which adds variance rather than a shift; it is not removed from any single answer. Arm C is exposed to the same kind of
  position bias and gets the same treatment.
- **Numbers.** "Jev is not a calculator." Our evidence is full of numbers (loss percentages, timings in ms and seconds, byte counts).
  Expect Jev to read "8.48 s" less reliably than "slow".
- **Irrelevant state.** "Accuracy falls as the state grows with content unrelated to the decision." Raw outputs of up to 40 lines
  per test are what the design specifies, identical for C and D.
- **Literal reading** and **adversarial content**: our option sentences are literal descriptions of mechanisms, not of symptoms.
- **No text out.** Jev cannot explain itself; arm D has no reasoning to inspect.

## 7. Mapping to our code

| Fact used | Where | Tag |
|---|---|---|
| endpoint, bearer auth, body fields `state`/`model`/`questions` | `jev.DEFAULT_BASE_URL`, `PATH`, `JevProvider.endpoint`, `build_request` | DOC + LIVE (auth error replies) |
| choice question = `type`, `instructions`, `criteria` | `build_request` (test: `test_request_payload_shape_follows_the_documented_api`) | DOC |
| answer = `answers[id].probabilities`, `usage.input_tokens/output_tokens`, `model` | `parse_response` (tests with the documented shape) | DOC |
| 401 / 403 / 422 / 429 / 529 handling | `JevProvider._send`, `_error_text` | DOC + LIVE |
| price 0.042 / 0 USD per million tokens | `agent.llm.PRICES[("jev", "jev-1.13.0")]` | DOC |
| 32k context guard | `JevProvider._check_size` | DOC |
| Cloudflare route | `build_request(route="cloudflare")`, `JevProvider(route="cloudflare")` | UNVERIFIED |

## 8. Checklist for the first live call

Run `uv run python -m agent.jev --status`, export `TYPESAFE_API_KEY`, then on one incident (twice, to test determinism):

1. HTTP 200 and `answers.root_cause.probabilities` has nine keys A to I (`stats()["missing_probs"]` stays 0).
2. The values sum to 1 within rounding, and show whether the API rounds to two decimals.
3. `model` in the response is `jev-1.13.0` (`stats()["model_seen"]`).
4. `usage.input_tokens` against our estimate (`mt.estimate_tokens(json.dumps(request))`); correct the cost table if they differ.
5. Two identical requests: identical probabilities? (Decides whether a belief cache is exact.)
6. Latency per call against the documented 70-500 ms.
7. The reversed option order on 20 incidents: how many top-1 answers change?
8. A request with a deliberately bad key: confirm 401 and the request-id header end up in the error message.
