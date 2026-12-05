# agent/ — Hichem

The diagnosis loop and the arms of `docs/DESIGN.md` sections 7 and 10. The agent keeps a belief over the nine
causes, runs the test with the most information per second of cost, updates the belief, repairs when one cause
reaches the threshold τ, checks that the service works, and hands over to a human when no test is worth running.
Ported from the toy prototype (`sim3.py`) onto the measured tables. Everything here is tested offline.

## Files

| File | What it does |
|---|---|
| `belief.py` | `entropy`, `bayes_update(b, L_t, label_index)`, `temper(b, k)`, `eig(b, L_t)`, `verify_failed_update(b, p_fail_given_f)`: the belief arithmetic, in bits. |
| `env.py` | `Environment` (five methods) and its two implementations: `ReplayEnv` (recorded measurements) and `LiveEnv` (the real lab, imported lazily so offline code never touches docker). |
| `arms.py` | The arms: `make_arm_a`, `make_arm_e`, `make_arm_ek`, `train_arm_b` (arm B), `ModelArm` (arms C and D). |
| `runner.py` | `run_incident` (one incident, one arm) and `run_batch` (arms paired on identical incidents, writes the results). |
| `llm.py`, `jev.py`, `model_text.py` | Belief providers of arms C and D, by another author: see `MODEL_ARMS.md`. |
| `../experiments/e4_replay.py` | E4: all arms on the scoring incidents, replayed. `check_leakage.py` refuses the run if tuning data leaks into scoring. |

## The loop, in words

1. The ticket is observation 0: belief = uniform prior × how likely that complaint is under each cause.
2. Each turn the arm states the belief it acts on. If its most believed cause r has belief ≥ τ(r), repair r, wait the settling time, verify once. Verified: done. Not verified: that failure is evidence, so the exact belief is multiplied by P(verification fails | cause, this repair) and renormalised, and the loop continues.
3. Otherwise, if 20 tests have run (K_max), escalate. If no available test would give at least 0.01 bit (`eig_min_bits`), escalate. Otherwise the arm picks a test; run it; the exact belief is multiplied by P(label | cause) and renormalised. Tests may repeat.
4. After 3 failed repairs (J_max), escalate.

Equations in words:
- **belief update** = prior × likelihood of what was seen, divided by the total.
- **information gain** of a test = doubt now (entropy of the belief, in bits) − the doubt expected after seeing its result, averaged over the results the test can give under the current belief.
- **next test** (arms C, D, E, E×k) = the available test with the highest information gain ÷ expected cost; ties go to the first tool of the catalogue.
- **E×k** keeps the exact posterior inside and shows the arm only (belief)^k renormalised: k > 1 is overconfident, k < 1 underconfident, k = 1 is exact. Nothing else changes (DESIGN 7.2).

## Arms

| Arm | Belief it acts on | Next test |
|---|---|---|
| A | exact | first not-yet-used tool of `tools.arm_a.fixed_order` (cheapest expected cost first), cycling |
| B | class frequencies of the training incidents that agree with what was observed (the node of the tree reached), faults whose repair failed dropped and the rest renormalised, as `repair.arm_b.tree_step` does | the tree's next node (`repair.arm_b`, trained by `train_arm_b(bank_or_tables, cost_s, tau)` on 2,000 incidents sampled from the bank's tuning runs, one recorded label per tool; the ticket is a free feature) |
| C, D | what the provider states (`ModelArm`) | information gain ÷ cost on that belief |
| E | exact | information gain ÷ cost |
| Ex0.5, Ex2, Ex3 | exact^k, renormalised | information gain ÷ cost on that belief |

A leaf of arm B that is not sure enough has no test left, so B escalates (`escalation_reason` = `no_test`).

**History.** Every arm receives `history`, a list of `(name, command, raw output, label)`. Entry 0 is `("ticket", ...)` with the raw text of the ticket's user check; then one entry per test (`command` from `tools.catalog.command_for`, the tool name if the catalogue cannot give one; `raw output` is `ToolResult.output`); a repair that failed verification is one more entry `("repair_<fault>", description, what happened, "fail")` built from the `RepairResult` only. Arms A, B, E, E×k read names and labels only (their helpers read the first and last element, so `(name, label)` pairs also work). `ModelArm` hands the providers `ticket_text = history[0][2]` and `history[1:]` as 4-tuples, and `order_seed=(incident seed, step number)` so that the provider shuffles the nine options per call (the same seed gives the same shuffle for every arm and τ).

## Environments

- `ReplayEnv(bank_dir, matrix_csv, calibration, instance_id, seed, data=None)`: `run_tool` serves a recorded run of that instance and tool, drawn without replacement in an order fixed by the seed and reshuffled after all K runs were served; each tool has its own stream, so what an arm is served does not depend on which test it ran first (paired design; the draws are reproducible with the numpy version locked in `uv.lock`). The clock starts at the ticket check's seconds and advances by each run's seconds. `repair(f)` samples a matrix row (true fault = the instance's fault, repair = f) and advances the clock by repair seconds + settling wait + verification (+ clean-up if it broke something). The wait is the calibrated T_settle(f), what `LiveEnv` waits; verification passes only if the row's service came up by then. `ticket_label()`, `ticket_output()` and `n_users()` come from `instances.jsonl`. Pass `data=load_replay_data(...)` to avoid reloading the files for every incident.
- `LiveEnv(lab, gt, settle_s_by_repair, calibration=None, ticket=None)` (`settle_s_by_repair = settle_waits(model)`): wraps `tools.run.run_tool`, `repair.catalog.repair(..., settle_s=...)`, `faults.inject.ticket/n_users`; `elapsed()` is the wall clock since `gt.injected_at`. Verification and clean-up seconds, which `RepairResult` does not carry, are the calibration's median and mean (or the wall-clock residual of the call). **UNVERIFIED live**: tested only against stub modules.
- A measurement that could not run (docker exec timed out, docker or shell error, unreadable counter) is not an observation: `LiveEnv.run_tool` waits 5 s (`MEASURE_RETRY_PAUSE_S`), retries once and then raises `lab.ExecFailure`, which ends the incident with no belief update and nothing written (DEVIATIONS 29). `n_users` is read with the ticket, so a visible incident has at least 1 user (DEVIATIONS 27).
- Optional methods the runner uses when present: `tools()` (tools that can run), `advance(seconds)` (model thinking time), `last_repair_timing()` (verify and clean-up seconds); without the last it falls back to the calibration.

## What is written

`run_incident(env, arm, tau_spec, model, incident_meta, *, result_cls=IncidentResult, cpu_clock=..., allow_mock=False, side=None)` returns `(row, steps)`. `incident_meta` needs `seed`, `instance_id`, `fault_id` (the truth, used only for scoring) and `ticket_pc`.

- **Row.** `result_cls(**identity, **costs, **the outcome fields it declares)`. A field that neither the identity block, the cost block nor the outcomes below provides raises an error naming it. Outcomes: `restored` (verified by the agent's own repair), `escalated`, `n_tests`, `n_repairs`, `n_wrong_repairs` (repairs aimed at a cause that was not present, even if the repair happened to restore service), `first_repair_correct`, `first_repair_confidence`, `repair_confidences` (list of `(confidence, correct)` per repair), `new_failures` (repairs that broke something), `t_restore_s`, `first_repair_fault`, plus `escalation_reason`, `n_users`, `provider_tag`. The tag is `none` for Bayesian arms and the provider's `result_tag()` for C and D; a mock is refused unless `allow_mock=True` (dry runs). `contracts.IncidentResult` carries the outcome block since DEVIATIONS 15, so the incident CSVs hold these fields; the steps files hold the per-step detail. `restored` means the ticket user's check passed after one of the agent's own repairs; the rest of the network may still carry new failures (DEVIATIONS 28).
- **Costs per row** (seconds): tests, repairs (repair + wait + verification), damage (clean-up), agent, escalation, outage = ω × users × `t_restore_s`, and their total. For an escalated incident `t_restore_s` = elapsed at hand-over + T_h and `restored` is false.
- **Steps.** One `StepRecord` per step: `ticket` (step 0, belief = the prior), `test`, `repair`, `verify` (`pass`/`fail`), `rollback` (**an estimated clean-up charge for a new failure**, label `cleanup_estimated`, older files `cleanup`; nothing is executed and no agent rollback exists, DEVIATIONS 28), `escalate`. `belief` is what the arm acted on before the step. For a test: `eig_bits` and the cost; `runner_up` is the best other available test by gain per second, and `ratio_best`, `ratio_runner_up` the two ratios (for arms A and B the chosen test may rank below its runner-up, which is the point of logging both). The step costs add up to tests + repairs + damage + escalation; the agent and outage terms belong to the incident. `elapsed_s` is the time since injection when the step finished.
- **Side log of model calls.** `StepRecord` is unchanged. With `side={}` the runner fills `side[step_number]` with the provider's `last_call` (option `order`, `order_seed`, tokens, latency, retry and parse flags, `sampling`) for the step that follows each belief call of arms C and D. `run_batch` writes it as an extra key `model_call` in that step's line of `results/raw/steps/<mode>/<arm>.jsonl`.
- `run_batch(arms, taus, incidents, make_env, model, mode, results_dir, ...)` runs every arm at every τ on identical incidents (`arms` can be a function of τ, used for arm B, which is trained per τ) and writes `results_dir/incidents_<mode>.csv` and the step files. `incident_id` = `<mode>-<arm>-<tau>-<instance_id>-<seed>`; `experiments/e4_replay.py` gives each incident the seed 100000 + 1000 × (scoring instance index) + repetition, so the seed alone pairs the arms.

## How to run

```bash
uv run pytest tests/test_agent_belief.py tests/test_agent_env.py tests/test_agent_arms.py tests/test_agent_runner.py \
              tests/test_agent_leakage.py tests/test_agent_real_tables.py     # offline; also tests/test_cost_*.py
uv run python -m experiments.check_leakage                                    # bank vs tables vs matrix vs incidents
uv run python -m cost.calibrate                                               # needed for the repair waits and the verification update
uv run python -m experiments.e4_replay --arms A,B,E,Ex0.5,Ex2,Ex3 --taus 0.7,0.8,0.9,0.95 --n 20 --reading R2
#   --taus ...,schedule adds the cost-dependent threshold; --units plans with effort units; --reading R3 is the full R3 rerun;
#   --constants defaults to cost/constants_v1.1.json (published reading constants, no in-house timing)
```

Order of the campaign: `tools.bank` (E1) → `tools.likelihood` → `repair.matrix` (E2) → `cost.calibrate` → `check_leakage` → `e4_replay`. `e4_replay` runs the leakage check itself and stops on a leak. Arms C and D are built in Python with `ModelArm(name, provider, model, price_key)` (see `MODEL_ARMS.md`); they are not part of the command line.

## Choices where DESIGN 7 was ambiguous

1. "Escalate when the best test's EIG < 0.01 bit": read as *no available test* reaches 0.01 bit, the same for every arm (an arm that cycles a fixed order is not stopped just because its next tool is uninformative).
2. A repair is attempted before the K_max check: with the belief ≥ τ the agent repairs even after 20 tests.
3. "Wrong repair" means the repair targeted a cause that was not present, as the calibration analysis defines correctness; a wrong repair that restores service is wrong *and* the incident is restored.
4. After a successful repair that also broke something, `ReplayEnv` has already advanced the clock by the clean-up time, so `t_restore_s` includes it (rare).
5. The replay clock starts at the ticket check's seconds; the delay between injection and ticket is not recorded in E1, and it is the same for every arm.
6. Arm B follows `repair.arm_b` for failed repairs (the cause is removed from the leaf), not the likelihood update the exact arms use.

## Not verified yet

- `LiveEnv` ran in E5 on 2026-11-12 (54 live incidents, `results/incidents_live.csv`). The measurement-failure path (retry once, then raise) and the user count with the ticket (DEVIATIONS 27, 29) were checked live once. A live check of 12 incidents on 2026-12-05 (four faults, arms A, B and E, `results/live_check_20261205/`) ran with the changed code: 12 restored, no measurement failure, `n_users` at least 1 on every row. No command failed during it, so the retry itself was not triggered on the live network; that branch is tested against stubs (DEVIATIONS 32).
- Arms C and D were never run with an API key, so H4 (Jev) is not run. They ran on substitute models in replay, as exploratory arms: Qwen2.5-7B and Kev-0.8B locally, Sonnet 5.5 and Haiku 5.5 through the command line on 26 incidents (`MODEL_ARMS.md`, DEVIATIONS 21, 23 to 25). The mocks (`allow_mock=True`) are for dry runs only.
- Arms A, B, E and E x k ran on the real E1/E2 data in E4 (replay) and, for A, B and E, in E5 (live).
- Replay assumes a tool's output depends on the fault instance, not on earlier tests; E5 tests that live.
