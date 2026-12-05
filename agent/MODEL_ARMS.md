# Model arms C and D: keys, dry run, cost

Arm C = a general language model giving a verbalised top-3 belief (control). Arm D = TypeSafe's Jev answering one typed choice
question (contribution). Both are *belief providers*: `provider.belief(ticket, history)` returns
`(belief over MUST_FAULTS, tokens_in, tokens_out, latency_s)`, the contract `ModelArm` (agent/arms.py) calls.
Everything works with a mock; real APIs switch on when keys appear in the environment. No key existed when this was written and none
has appeared since, so **nothing here has been run against a real vendor API with credentials** (see section 7). H4 (Jev) is therefore
not run. The arms that did run are substitutes and exploratory: Qwen2.5-7B and Kev-0.8B on a local GPU (section 3b) and Sonnet 5.5 and
Haiku 5.5 through the Claude Code command line on 26 incidents (section 3c; DEVIATIONS 21, 23 to 25).

| File | What it is |
|---|---|
| `agent/model_text.py` | the nine option sentences, the shared question, the observation formatter: the evidence C and D read |
| `agent/llm.py` | arm C: prompt, top-k parser, `AnthropicProvider`, `OpenAIProvider`, `MockProvider`, dated `PRICES`, results guard |
| `agent/jev.py` | arm D: request builder, response parser, `JevProvider`, Jev mock and simulated transport |
| `agent/JEV_API.md` | what Jev's documentation says, with URLs, quotes and UNVERIFIED marks |
| `tests/test_agent_model_text.py`, `test_agent_llm.py`, `test_agent_jev.py`, `test_agent_sdk_wire.py` | offline tests; the last one runs only after `uv sync --extra llm` |

## 1. Adding the keys

Two ways, both ignored by git. `.gitignore` line 2 is `.env` (checked on 2026-10-14; `test_gitignore_keeps_env_files_out_of_git`
fails if it disappears). `~/nika/.env` belongs to NIKA and is never read by this code.

```bash
# (a) in the shell that runs the experiments
export ANTHROPIC_API_KEY=sk-ant-...        # arm C on Anthropic
export ND_LLM_MODEL=claude-sonnet-5-5      # required, no default: the model is an experimental variable
export TYPESAFE_API_KEY=...                # arm D, from https://console.typesafe.ai/keys (early access)

# (b) or a repo-root file ~/network-detective/.env with the same KEY=value lines (the shell wins if both set a name)
```

Install the vendor SDKs once (arm C only; arm D uses the standard library): `uv sync --extra llm`.
Check what the code sees, without printing values: `uv run python -m agent.llm --status`.

| Variable | Arm | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | C | whichever is set picks the vendor (Anthropic first); `ND_LLM_PROVIDER=anthropic\|openai\|mock` overrides |
| `ND_LLM_MODEL` | C | model id, required (e.g. `claude-sonnet-5-5`, `claude-sonnet-4-6`, `gpt-6.1-sol`) |
| `ND_LLM_EFFORT` | C | thinking depth for models that have the knob, default `low` (a classification needs little) |
| `TYPESAFE_API_KEY` | D | the Jev key; `TYPESAFE_BASE_URL` and `ND_JEV_MODEL` (default pinned `jev-1.13.0`) are optional |
| `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID` | D | alternative route to Jev through Cloudflare Workers AI (UNVERIFIED, used only if no TypeSafe key) |

### Choosing the model for arm C (needs a decision)

The brief asks for temperature 0. **The current Claude models reject it.** Anthropic's thinking page: "On Claude Fable 5.1, ... Claude Opus 5.5,
Claude Opus 5, Claude Opus 4.8, Claude Opus 4.7, Claude Sonnet 5.5, Claude Sonnet 5, and Claude Haiku 5.5, non-default `temperature`,
`top_p`, or `top_k` values return a 400 error on every request" (https://platform.claude.com/docs/en/build-with-claude/thinking, 2026-10-14).
The provider therefore sends `temperature: 0` only where it is accepted and records what it did in `provider.sampling`:

| Model | temperature 0 | Price in / out per MTok | Note |
|---|---|---|---|
| `claude-haiku-5-5` | no (400) | 0.10 / 0.50 | cheapest current model |
| `claude-sonnet-5-5` | no (400) | 2 / 10 | current Sonnet |
| `claude-opus-5-5` | no (400) | 4 / 20 | thinking always on |
| `claude-sonnet-4-6`, `claude-haiku-4-5`, `claude-opus-4-6` | yes | 3 / 15, 1 / 5, 5 / 25 | legacy, the only Claude models that can be pinned |
| `gpt-4.1`, `-mini`, `-nano` | yes | 2 / 8, 0.40 / 1.60, 0.10 / 0.40 | OpenAI, non-reasoning |
| `gpt-6-luna`, `gpt-6-sol` | only with `ND_LLM_EFFORT=none` | 0.10 / 0.50, 2 / 10 | "When reasoning effort is not `none`, remove `temperature`, `top_p`, and `top_logprobs`." (https://developers.openai.com/api/docs/guides/latest-model) |

Suggestion, not a decision: control = `claude-sonnet-5-5` (what a team would use today), and one repeat on `claude-sonnet-4-6` at
temperature 0 to show that sampling noise does not move the conclusion. With an unpinnable model, two runs of the same state can
return different beliefs, which weakens the pairing across tau; caching the belief per (ticket, history) fixes that (not built, section 8).

### Temperature 0 is not accepted by current Claude models: what `provider.sampling` logs instead

The brief asks for temperature 0. Anthropic's API answers HTTP 400 to any non-default `temperature`, `top_p` or `top_k` on Fable 5.1,
Opus 5.5, Opus 5, Opus 4.8, Opus 4.7, Sonnet 5.5, Sonnet 5 and Haiku 5.5 (quote and URL above), so the providers cannot pin decoding
on those models and do not pretend to. They send `temperature: 0` only where the API accepts it, and say what was really used:

| `provider.sampling` | Meaning |
|---|---|
| `temperature=0` | sent and accepted: legacy Claude (`claude-sonnet-4-6`, `claude-haiku-4-5`, `claude-opus-4-6`), OpenAI non-reasoning models |
| `provider default (model rejects temperature)` | current Claude models; nothing about sampling is sent, so two runs of the same state can differ |
| `provider default (reasoning models take no temperature)` | OpenAI reasoning models unless `ND_LLM_EFFORT=none` |
| `none (Jev has no sampling knobs)` | arm D: there is no temperature to set (Pydantic AI's page: "Jev has no sampling knobs") |
| `mock (no model, seeded)` | the mock |

The value is read at the time of the call, so an unlisted model that answered 400 to `temperature` is logged as `provider default ...`
from then on. It is in `provider.sampling`, in `provider.last_call["sampling"]` (every call) and in `provider.stats()["sampling"]`; the
runner should write it into the step log, because a run on an unpinned model is not exactly reproducible and the analysis should say so.

## 2. One-incident dry run with the mock (no keys, no network)

```bash
cd ~/network-detective
uv run python -m agent.llm --prompt --dry-run    # prints the exact arm C prompt, then mock beliefs after the ticket and after one test
uv run python -m agent.jev --request --dry-run   # prints the exact Jev request, then JevProvider over a simulated transport
uv run python -m agent.llm --cost --calls 5      # price table applied to a 5-call incident (section 5)
```

From code, the way `ModelArm` would get a provider (the same two lines work with and without keys):

```python
from agent.llm import make_llm_provider
from agent.jev import make_jev_provider

# oracle(ticket, history) -> 9 non-negative weights over MUST_FAULTS, e.g. the exact-Bayes belief of arm E
mock = {"sharpen": 2.0, "seed": 1}                                           # sharpen > 1 overconfident, < 1 underconfident; ignored once real keys exist
c = make_llm_provider(allow_mock=True, oracle=oracle, mock_options=mock)     # arm C: real provider if a key is set, else the mock
d = make_jev_provider(allow_mock=True, oracle=oracle, mock_options=mock)     # arm D: the mock reports a full two-decimal distribution
belief, tokens_in, tokens_out, latency_s = c.belief(ticket, history, order_seed=(incident_seed, step))  # history = [(tool, command, raw_output, label), ...]
print(c.last_call["order"], c.last_call["sampling"])                         # option order shown in that call, decoding used: log both per step
print(c.stats())                                                             # calls, retries, parse_failures, tokens, latency
```

What the dry run proves: prompt and request construction, parsing, the top-3 plus even-spread belief shape, counters and the
results guard. What it cannot prove: any real model's behaviour. The mock builds the real prompt, writes a reply in arm C's JSON
form (or Jev's typed form) and sends it through the real parser; its token counts are estimates (4 characters per token).
**The mock can never label a results row**: `provider.result_tag()` raises `MockNotAllowed` unless `allow_mock=True` is passed,
and then returns `mock:<model>`; `llm.check_provider_column(value)` applies the same rule to a plain string (call one of them
wherever a results row gets its provider column). `JevProvider` with any custom transport counts as a mock too.

## 3. What changes when keys are added

| | Without keys (today) | With keys |
|---|---|---|
| `make_llm_provider(...)` | `MockProvider` if `allow_mock=True`, else `MissingKey` | `AnthropicProvider` (or `OpenAIProvider`), no code change |
| `make_jev_provider(...)` | Jev mock if `allow_mock=True`, else `MissingKey` | `JevProvider` on `https://api.typesafe.ai/v1/systemone` |
| `result_tag()` | refused for the mock | `anthropic:<model>`, `openai:<model>`, `jev:jev-1.13.0` |
| tokens, latency | estimates, fixed latency | `usage` fields of the response, wall-clock around the call |
| belief shape | simulated | arm C: top-3 plus even spread; arm D: full distribution with exact zeros |
| failures | none | parse failures: retry once (the bad reply and the reason are shown), then uniform and counted in `stats()["parse_failures"]`; API errors raise (a dead network never becomes a uniform belief) |

Unchanged: the evidence text, the options, the question, the parser, the counters. First live call: follow the checklist in
`agent/JEV_API.md` section 8, and for arm C check `provider.sampling`, `stats()["tokens_in"]` against section 5, and that
`parse_failures` stays near zero.

## 3b. Local models (no API key)

Arms C and D can run on a model served on this machine. Nothing is sent to a vendor and no key is read. Three sources exist,
told apart by the results tag (`provider_tag` column):

| Source | Class | Tag | How the belief is made |
|---|---|---|---|
| verbal (arm C) | `agent.local.LocalVerbalProvider` | `local:<model>` | the arm C prompt and top-3 parser, `temperature 0`, a seed, one correction retry; a second unusable reply raises `LocalError` (no uniform fallback) |
| log-probability (arm D) | `agent.local.LocalTypedProvider` | `local-logprob:<model>` | the same evidence and options; the model answers one option letter (`max_tokens 1`); the belief is the normalised probability of the letters A to I among the first token's `top_logprobs` |
| Jev-compatible (arm D) | `agent.jev.JevProvider` on a loopback URL | `local-kev:<model>` | the same `POST /v1/systemone` contract as Jev, served by an open model on this machine; no `Authorization` header is sent |

The first two talk to an OpenAI-compatible server (`POST {base_url}/chat/completions`, default `http://127.0.0.1:11434/v1`, Ollama's address).
The server must return `logprobs` for the log-probability source; if it does not, the call raises `LocalError`.

Environment variables: `ND_LOCAL_MODEL` (required for the first two, no default), `ND_LOCAL_BASE_URL` (optional),
`TYPESAFE_BASE_URL` (a loopback host selects the Jev-compatible source) and `ND_JEV_MODEL` (required there, no default to `jev-1.13.0`).
Loopback means `127.0.0.1`, `localhost` or `::1`; any other host keeps the vendor behaviour, key and `jev:<model>` tag unchanged.

E4 flags (`python -m experiments.e4_replay`): `--local-model NAME`, `--local-base-url URL`, `--jev-base-url URL`, `--jev-model NAME`,
`--belief-cache PATH`. With `--local-model` alone, C is the verbal source and D the log-probability source. With `--jev-base-url` as well,
D is the Jev-compatible server. Arms C and D without a source are refused.

Agent cost: when the tag starts with `local`, the incident's agent cost is the sum of the model-call latencies in seconds (wall clock,
as an operator would wait), not tokens times a price. Tokens are still recorded. Priced providers and mocks are unchanged.

Cache: `--belief-cache` stores every answer in one JSON-lines file, keyed by provider tag, ticket, history and option order. A rerun
replays the stored belief, tokens and the original latency, so costs and rows are identical and nothing is sent. Delete the file to ask again.

A local Jev-compatible model is a different model from TypeSafe's Jev, so results from it must be labelled with its own name (the `local-kev:<model>` tag does this) and never reported as Jev.

## 3c. Vendor models through the Claude Code command line (no API key)

`agent/claude_cli.py` sends the arm C question through `claude -p` (subscription, no key). The prompt, the top-3 parser and the one
correction retry are those of the local verbal source; only the transport changes. The call is bare: our system prompt, no tools, no
settings, no MCP servers, no skills, an empty working folder (`~/nd-local/claude-cwd`). Rows are tagged `claude-cli:<model>`. Limits,
logged with every row: the command line adds its own scaffolding tokens to each call and the sampling temperature cannot be set, so a
rerun can answer differently; the cached answers in `belief_cache.jsonl` are what makes the replay repeatable. Flag:
`python -m experiments.e4_replay --arms C --claude-cli-model claude-sonnet-5-5 ...`. Results: `results/claude_cli/` (Sonnet 5.5),
`results/claude_cli_haiku/` (Haiku 5.5) and their `lowtau/` folders. The exact commands to reproduce them are in the top-level
`README.md`, section "Reproducing the exploratory model arms".

## 4. How the two arms differ from each other (and from the Bayes arms)

- Same evidence and options for C and D (`test_jev_sees_exactly_the_evidence_and_options_arm_c_sees`): ticket, up to 40 lines per
  observation with `[truncated N lines]`, the nine sentences lettered A to I in `MUST_FAULTS` order, no catch-all option.
  Added by the author, not in the brief: a four-line `NETWORK` block with the design facts of DESIGN §3.1 and "Exactly one fault
  is present", identical for C and D, one place to remove it (`model_text.NETWORK_CONTEXT`).
- The parser label (4th element of a history tuple) is not shown to either model; they read raw output only.
- Only the elicitation differs: C asks for three letters with probabilities (Tian et al. 2023), the unnamed six share the left-over
  mass evenly and the vector is renormalised (a top-3 summing above 1 is renormalised, a value above 1 or a percentage is a parse
  failure, not guessed); D asks one typed Choice and receives every probability.
- Option order is shuffled on every call (position bias). Jev's docs warn it "leans toward the option that comes first"; a fixed A to I
  order would mix that into the calibration measurement for both arms. `belief(ticket, history, order_seed=(incident_seed, step))`
  draws a permutation of the nine options from `numpy.random.default_rng(order_seed)`, assigns the letters A to I to it, maps every
  returned probability back to `MUST_FAULTS` order, and records the permutation in `provider.last_call["order"]` (`order[k]` = index in
  `MUST_FAULTS` of the fault shown as the k-th letter). Same seed, same order. `order_seed=None` keeps `MUST_FAULTS` order (dry runs);
  build result-run providers with `require_order_seed=True` so a forgotten seed is an error, not a silent fixed order. The option list
  stays closed (nine causes, no "other"): see agent/JEV_API.md section 3 for Jev's advice and why we decline it.

## 5. Cost of 100 incidents

Formula (the history is resent at every call, because the APIs are stateless): with `n` belief calls per incident,
base prompt `B`, `O` tokens per observation and `R` output tokens per call, call `k` (k = 0 ... n-1) sends `B + k*O`, so

    input tokens per incident  = n*B + O*n*(n-1)/2
    output tokens per incident = n*R
    USD per incident           = (input * price_in + output * price_out) / 1,000,000

Assumptions, all estimates until the first live `usage` field replaces them:

- `B = 900`: `build_messages(SAMPLE_TICKET, [])` plus the system prompt measured 653 tokens with tiktoken `cl100k_base`
  (Jev's request JSON: 589); times an assumed safety factor 1.3, because Anthropic says its newer tokenizer produces "approximately 30%
  more tokens for the same text" than the previous Claude one (https://platform.claude.com/docs/en/about-claude/pricing; the
  relation to `cl100k_base` is not documented), rounded up.
- `O = 250`: the 13 real outputs of docs/RECON.md rendered through `format_observation` average 170 tokens (range 30 to 718);
  times 1.3, rounded up.
- `R = 40`: the JSON reply is 24 tokens with `cl100k_base`; times 1.3, rounded up. Thinking tokens are extra (below).
- `n = 5` (the ticket plus four tests; unmeasured, the main uncertainty) and `n = 21` (the cap: K_max = 20 tests plus the ticket).

n = 5: input = 5*900 + 250*(5*4/2) = 4,500 + 2,500 = **7,000**; output = 5*40 = **200**.
n = 21: input = 21*900 + 250*(21*20/2) = 18,900 + 52,500 = **71,400**; output = 21*40 = **840**.

| Model | USD / 1M in, out | per incident, n = 5 | **per 100 incidents, n = 5** | per 100 incidents, n = 21 |
|---|---|---|---|---|
| Jev 1.13 | 0.042, 0 | 7,000 * 0.042 / 1e6 = 0.000294 | **0.03** | 71,400 * 0.042 / 1e6 * 100 = 0.30 |
| claude-haiku-5-5 | 0.10, 0.50 | (700 + 100) / 1e6 = 0.0008 | **0.08** | 0.76 |
| claude-haiku-4-5 | 1, 5 | (7,000 + 1,000) / 1e6 = 0.008 | **0.80** | 7.56 |
| claude-sonnet-5-5 | 2, 10 | (14,000 + 2,000) / 1e6 = 0.016 | **1.60** | 15.12 |
| claude-sonnet-4-6 | 3, 15 | (21,000 + 3,000) / 1e6 = 0.024 | **2.40** | 22.68 |
| claude-opus-5-5 | 4, 20 | (28,000 + 4,000) / 1e6 = 0.032 | **3.20** | 30.24 |
| claude-fable-5-1 | 10, 50 | (70,000 + 10,000) / 1e6 = 0.080 | **8.00** | 75.60 |
| gpt-6.1-sol / gpt-6-luna | 2, 10 / 0.10, 0.50 | same as claude-sonnet-5-5 / claude-haiku-5-5 | 1.60 / 0.08 | 15.12 / 0.76 |

`uv run python -m agent.llm --cost --calls 5` (or `--calls 21`) reproduces every row. Every input token is priced at the full rate
(no prompt caching is used; OpenAI caches automatically, so its real bill can only be lower). Prices are those in `llm.PRICES`
(dated 2026-10-14; sources in `llm.PRICE_SOURCES`: Anthropic and OpenAI pricing pages, TypeSafe's models page).
Haiku 5.5 costs 0.50 / 2.50 above 100K prompt tokens; our prompts stay far below.

- Hidden thinking tokens are billed as output (Anthropic: "the tokens Claude spends reasoning are billed as output tokens, even when
  the thinking text isn't returned"; the SDK's own docstring: "`output_tokens` remains the inclusive, authoritative total used for
  billing"). OpenAI's `output_tokens_details.reasoning_tokens` is likewise a breakdown of `output_tokens`. With `h` extra tokens per call add `n*h*price_out/1e6`
  per incident: claude-sonnet-5-5, n = 5, h = 300 gives +1,500 * 10 / 1e6 = +0.015 per incident, +1.50 per 100, so 3.10 in total.
  `effort=low` keeps `h` small; the real value is unknown until the first call.
- In seconds, as DESIGN §6.5 charges it: `c_agent = USD * 3600 / rho_h` with rho_h = 50 USD/h, i.e. 72 s per USD. n = 5:
  Jev 0.021 s, Haiku 5.5 0.058 s, Sonnet 5.5 1.15 s, Opus 5.5 2.30 s per incident. For scale, the design charges at least 1.2 s of reading
  effort for a single test before any running time (DESIGN §6.3), so arm C's whole-incident bill is of the order of one test on a
  mid-size model and negligible for Jev. (The cost model counts tokens, not the seconds a call takes.)
- Whole experiment: E4 has 520 incidents per arm per tau, tau in {0.7, 0.8, 0.9, 0.95} (the schedule adds a fifth), so 2,080 incident-runs
  for one arm at n = 5: claude-sonnet-5-5 2,080 * 0.016 = 33.28 USD, claude-opus-5-5 66.56 USD, claude-haiku-5-5 1.66 USD, Jev 0.61 USD.
  Different tau values replay the same early states, so the belief cache (`--belief-cache`, section 3b) can remove up to three quarters of these calls.

## 5b. Connecting to `cost/model.py` and the runner (four things; items 2 to 4 are done, see their status lines)

1. **Prices.** `CostModel.agent_cost(tokens_in, tokens_out, cpu_s, provider)` reads one price per provider name from
   `cost/constants_v1.json` (`providers.anthropic`, `providers.openai`, `providers.jev`), all `null` today, and the file is frozen.
   Fill the block of the model you actually run into the next constants file (`constants_v1.1.json` plus a DEVIATIONS.md entry), from the
   dated table, so no number is typed by hand:
   `uv run python -m agent.llm --price-entry anthropic claude-sonnet-5-5` and `uv run python -m agent.jev --price-entry` print
   `{"usd_per_mtok_in": ..., "usd_per_mtok_out": ..., "price_date": "2026-10-14", "source": "..."}` ready to paste. The price must
   belong to `ND_LLM_MODEL`; `provider.stats()["model"]` records which model answered.
2. **History format (done).** These providers take the contract of the brief:
   `ticket` = the text the user saw and `history` = `[(tool, command, raw_output, label), ...]`. The current
   `agent/arms.py` `ModelArm.stated_belief` passes `ticket = history[0][1]`, the ticket *label*, and `history[1:]` as `(name, label)` pairs,
   because `agent/runner.py` keeps only `(tool, result.label)` (lines 105, 144 and 180 when this was written). A pair carries no evidence text, so the
   providers refuse it with an explicit error instead of quietly feeding the models labels. Fix on the runner side, with parts that
   already exist: per test keep `(tool, tools.catalog.command_for(tool, ticket_pc), result.output, result.label)` (`ToolResult.output`
   is the raw text), and for the ticket the raw user-check text (`ticket_output` in `results/bank/instances.jsonl`, DATA.md; the
   `Environment` protocol has only `ticket_label()` today, so it needs one more method, e.g. `ticket_text()`), then hand both to
   `provider.belief`. The Bayesian arms keep using labels. Status: the runner now keeps `(tool, command, raw output, label)` per test and the
   raw ticket text (`ticket_output()` of the environment), which is what arms C and D read in the recorded runs.
3. **Pass the order seed and log the call record.** `ModelArm.stated_belief` calls `belief(ticket, rest)` without `order_seed`, which
   kept the fixed `MUST_FAULTS` order, so position bias would have stayed in the calibration measurement. Status: done; the runner passes
   `order_seed=(seed, step)` to model arms (`wants_order_seed`). The runner knows the incident seed
   (`meta["seed"]`) and the step (number of observations so far): pass `order_seed=(seed, step)` through `stated_belief`, build the
   providers with `require_order_seed=True` for result runs, and write `provider.last_call` (order, seed, sampling, tokens, retry and
   parse-failure flags) into each step record.
4. **Mock guard hook.** `ModelArm` takes its `provider` string (the price-list key) separately from the belief provider, and nothing
   in the runner calls the guard, so a mock run priced as "anthropic" would look like a real one. Add one line next to the existing
   fail-fast `model.agent_cost(0, 0, 0.0, arm.provider)` in `runner.py`: `arm.belief_provider.result_tag(allow_mock=args.allow_mock)`,
   and store the returned tag (`anthropic:<model>`, `jev:jev-1.13.0`, `mock:<model>`) in the results so every row says what produced it. Status: done; the runner calls `result_tag(allow_mock=...)` and rows carry `provider_tag`.

## 6. Decisions taken that you may want to overrule

1. `temperature: 0` only where the API accepts it (section 1). For an unlisted model the provider tries it, and if the API answers
   400 with "temperature" in the message it resends without and remembers (**the message text is assumed, UNVERIFIED**).
2. No `ND_LLM_MODEL` default, and `effort=low` where the model has the knob. On Anthropic's always-thinking models thinking cannot be
   switched off; Sonnet 5.5 would need `thinking: {"type": "between_tools"}` to switch off up-front thinking (not used).
3. No server-side refusal fallback (Anthropic suggests one): a silent switch to another model would change the variable under test.
   A refusal arrives as an empty reply, which is a parse failure (retry once, then uniform, counted).
4. Jev: model pinned to `jev-1.13.0`; letters as option keys; evidence as text. Zero probabilities are passed through unchanged.
   Both arms: nine closed options, order shuffled per call when `order_seed` is given (Jev's "other" option advice is declined, see JEV_API.md).
5. Outputs are cut at 40 lines (brief) and at 400 characters per line (added safety; the cut is marked in the text).

## 7. What was and was not verified

- Verified offline: 160 tests pass (`uv run pytest tests/test_agent_model_text.py tests/test_agent_llm.py tests/test_agent_jev.py`), including
  parsing edge cases, retry and fallback, counters, the mock guard, request payload shape, Jev response shapes, retries with a fake clock,
  and the real `urllib` path against a loopback server. `pyflakes` is clean.
- Verified against the real SDKs without external network (3 tests, skipped until `uv sync --extra llm`): `test_agent_sdk_wire.py` points `anthropic` (1.9.0 as locked, and the latest 1.13.0)
  and `openai` (3.22.0 and 3.31.0) at a loopback server and checks the request bodies on the wire. Finding: `anthropic` 1.x
  `messages.create` has **no `temperature` argument**, so pinning goes through `extra_body={"temperature": 0}`.
- Verified live, unauthenticated: `api.typesafe.ai` answers 403 without a key and 401 with a bad key (JEV_API.md section 2.1).
- **Not verified**: any call with a valid key (all three vendors), real token counts, real latency, how often the models break the
  JSON format, the Cloudflare route, whether Jev returns all nine probabilities exactly as documented, and every number in section 5.

## 8. Open items

- The belief cache is built (`--belief-cache`, section 3b): beliefs are identical across tau and calls are not repeated.
- Exact zeros from Jev (and zeros from a top-3 that sums to 1 in arm C) make a repair on that cause unreachable and log-loss infinite.
  Floor or mix with uniform in `ModelArm` if the analysis needs finite log-loss; the providers report what the model said.
