# cost/ — Hichem

The cost model of `docs/DESIGN.md` section 6, in seconds, frozen from Dr. Dutta's answers of 6 October (D1 to D8).
Every cost is person time (D1): money is converted at an operator rate, and nothing is summed before it is in
seconds. The candidate equations are in `../cost-model-report/main.pdf`.

## What is in this folder

| File | What it does |
|---|---|
| `constants_v1.1.json` | The constants in force, frozen on 2026-10-14: value, unit, source and sweep values (DESIGN 6.7); the loop limits K_max, J_max and the minimum information gain (7.1); the reading-effort constants, all published reference values (below); the block `reading_reference` (the reference model whose input price sets the cost of reading a token); the size of the user-check output; the price-list slots for model arms (null: never guessed); the map from our 15 tools to the work plan's 1–5 effort units. Never edited: a change makes the next version and a line in `docs/DEVIATIONS.md`. |
| `constants_v1.json` | Version 1.0, kept as a record and untouched. `CostModel` no longer reads it (it refuses the file, because it has no `reading_reference`). |
| `model.py` | `CostModel(constants_path, tables_path, calibration_path=None, reading="R2" or "R3", use_effort_units=False)`: all the costs below (`constants_path=None` means `constants_v1.1.json`), plus the likelihood arrays the belief code reads, so cost and belief share one tables file. |
| `calibrate.py` | From `results/repair_matrix.csv` (E2) to `results/calibration_v1.json`: the settling wait of each repair, the cost of a wrong repair, clean-up times, and how often a repair fails verification on each fault. |
| `bank_io.py` | Readers for the bank (`instances.jsonl`, `runs.jsonl.gz`) and the repair matrix, with the re-run rules of `tools.store` (a later line replaces an earlier one; a truncated last gzip member is ignored). |

## The equations in words

- **test cost** = expected running time + reading time + priced traffic.
  - *expected running time* = for each fault, (belief in that fault) × (median measured seconds of the tool when that fault is present), added up. A `dig` that times out is slow, so its cost rises with the belief in DNS faults.
  - *reading time*, variant **R2** = start-up time + scanning time + decision time = 1.2 s (one mental operator; Kieras 2001, while Card, Moran and Newell 1980 give 1.35 s) + 0.08 s × (median output lines) (visual search, 0.08 s per item; Cockburn, Gutwin and Greenberg 2007) + 0.08 s × log2 (number of labels the tool can return) (Hick–Hyman decision time, 0.08 s per bit; same source).
  - *reading time*, variant **R3** = (median output tokens) × (price of reading one token). That price is the input price of a reference model reader, `claude-sonnet-5-5` at 2.00 USD per million input tokens on 2026-10-14 (`reading_reference`, fixed for every arm), divided by the operator's rate of 50 USD per hour and times 3600: 1.44·10⁻⁴ s per token, the same price ÷ rate rule as the agent's own cost (D7). It is not a reading speed, so R3 charges a fraction of a second where R2 charges seconds (a 500-token output costs 0.07 s under R3); comparing the two is the sensitivity run of DESIGN 9.3 item 2.
  - **No in-house timing is used**: an average of our own team's reading times would measure a few people on a few outputs, not a reference that others can check, so reading effort comes from published values only (decision of 2026-10-14).
  - *priced traffic* = (8 / nominal link capacity) × bytes the test sends × router hops crossed. Capacity is 1 Gbit/s, so this term is tiny; what matters is the cap.
  - **cap**: a test whose average sending rate (bytes × 8 / typical running time) exceeds 1% of the nominal capacity is removed from the candidate set (`allowed(tool)`).
- **repair cost** = repair time + settling wait + verification (the check's own seconds plus the reading time of its output). Repairs send no counted traffic, so their priced traffic is zero.
- **damage** = measured clean-up time, only when a repair broke something that worked before.
- **agent cost** = measured CPU seconds for the Bayesian arms; for model arms, tokens × dated price per token, divided by the operator's hourly rate (50 USD/h) and times 3600. A provider without a price in the constants file is refused (`ValueError`), never guessed.
- **escalation** = T_h = 900 s of human handling; the service counts as restored T_h after the hand-over.
- **outage** = ω × users affected × seconds from injection to verified service (ω = 1).
- **incident cost** = tests + repairs + damage + agent + escalation + outage.
- **repair threshold, fixed**: `tau(fault, "0.9")` is 0.9 for every repair.
- **repair threshold, schedule**: `tau(fault, "schedule")` = 1 − (median test cost) / (measured mean cost of applying that repair when it is wrong), clipped to [0.70, 0.99]. The dearer a wrong repair, the surer the agent must be.

`CostModel` methods: `reading_effort(tool)`, `expected_test_cost(tool, belief)` (for choosing), `charged_test_cost(result)` (realised seconds + reading + traffic), `charged_repair_cost(result, verify_seconds)`, `agent_cost(tokens_in, tokens_out, cpu_s, provider)`, `tau(fault, spec)`, `allowed(tool)`. Helpers: `traffic_cost`, `repair_cost_parts`, `t_settle`, `c_dmg`, `verify_fail_vector`, `labels`, `likelihood`, `sources` (where each constant came from: `reference` for the published reading values, `frozen` for design and assumed values, `override` for a sweep), and `label` (`v1.1-R2`, with `-units` or `-sweep` appended when planning used effort units or a constant was overridden). The label goes into every result row as `cost_model`.

## How to run

```bash
uv run pytest tests/test_cost_*.py tests/test_agent_real_tables.py   # offline
uv run python -m cost.calibrate     # results/repair_matrix.csv + results/bank -> results/calibration_v1.json
```

```python
from cost.model import CostModel
model = CostModel(None, "results/tables_v1.json", "results/calibration_v1.json", reading="R2")      # None: cost/constants_v1.1.json
model = CostModel(None, ..., reading="R3")                                                          # the price rule instead of R2
model = CostModel(None, ..., overrides={"rho_h_usd_per_h": 250})                                    # one-at-a-time sweep of a constant (DESIGN 9.3 item 1)
model = CostModel(None, ..., reading="R3", overrides={"reading_usd_per_mtok_in": 10.0})             # sweep of t_tok: the dearest input price in agent.llm.PRICES
```

Sweeps follow the file: `a`, `b_vs`, `b_hh` × 0.5 and × 2 (pass the product as the override); `t_tok` with the cheapest and the dearest input price in `agent.llm.PRICES` (0.042 for Jev, 10.00 USD per million tokens for Fable), passed as `reading_usd_per_mtok_in`, which leaves the operator-rate rule intact.

## Effort units (DESIGN 9.3 item 6)

`use_effort_units=True` makes the agent believe the work plan's costs when it *chooses*: `expected_test_cost` returns 1–5, which also drives arm A's fixed order and arm B's tree. Every incident is still *scored* in measured seconds, so the two runs stay comparable. `charge_effort_units=True` scores the tests in units too. The map from our 15 tools to the nearest entry of the 26-tool taxonomy, with the reason for each, is in `constants_v1.1.json` under `effort_units`:

| Tool | Nearest work-plan entry | Units | Tool | Nearest work-plan entry | Units |
|---|---|---|---|---|---|
| `dig_name` | dig | 1 | `traceroute_web` | tracepath | 2 |
| `dig_server` | dig_authoritative | 1 | `mtr_web` | ping_loss_pattern | 2 |
| `resolv_conf` | resolv_conf | 1 | `nstat_pc` | link_counters | 1 |
| `curl_web` | iperf3 (judgement call: the only end-to-end transfer test) | 3 | `ospf_neighbors_path` | ospf_nbrs | 2 |
| `ping_web` | ping | 1 | `routes_path` | ospf_nbrs (judgement call: same vtysh access) | 2 |
| `ping_gateway` | ping_gateway | 1 | `link_counters_path` | link_counters | 1 |
| `route_default` | ip_route | 1 | `tc_services` / `named_status` | tc_stats / frr_process | 1 / 2 |

## Choices where DESIGN 6 was ambiguous

1. **Wrong-repair cost c̄_wrong(r)** (6.6): mean over all wrong applications of r in the repair matrix of (repair seconds + settling wait + verification seconds + clean-up seconds) × (1 + ω × users affected), counted only when verification at the settling wait fails (a "wrong" repair that happens to restore service wastes nothing). `rollback_seconds` is not charged: the agent never rolls back (`docs/DEVIATIONS.md` 6), it is bookkeeping to reset the instance. The reading time of the verification is left out of c̄_wrong (it is in the charged cost).
2. **Settling wait T_settle(r)**: 95th percentile of `settle_seconds` over the matrix rows of r where service came up. A verification at T_settle passes only if service was up by then, so a few percent of correct repairs fail verification; `calibration_v1.json` keeps `[failed, rows]` for every (true fault, repair) pair and the model turns it into the rate P(verify fails | fault, repair) used in the belief update (DESIGN 7.1).
3. **Smoothing of those rates**: `verify_fail_smoothing` = 0.5 pseudo-counts per outcome (not in DESIGN). The matrix has 1–15 rows per pair, so raw rates are 0 or 1 and would rule a cause out for good. Set it to 0 for raw rates.
4. **c_ref** (median test cost): median over the candidate tests of their cost under the uniform prior belief, always from measured seconds (also in effort-unit runs).
5. **Verification reading effort**: the user check is charged like a test (R2 or R3 of its 6 lines / 77 tokens / 6 labels, block `verify_check` of the constants, from the healthy output captured on 2026-10-14).

## Not verified yet

- `calibrate.py` first ran on synthetic data (its tests). It has since run on the recorded bank and the E2 repair matrix: `results/calibration_v1.json`.
- Provider prices are still null in `constants_v1.1.json`: fill the block of the model actually run into the next constants file (`agent/MODEL_ARMS.md` section 5b; `uv run python -m agent.llm --price-entry ...`).
- The real `tools.likelihood.build_tables` output loads into `CostModel` and agrees with the tests' own builder (`tests/test_agent_real_tables.py`); the real E1 bank (60 instances) and tables exist since 2026-11-12 (`results/bank/`, `results/tables_v1.json`).
