# Run order of the whole campaign

Every step needs the output of the steps before it, so keep this order. Each command below is shown once, with a comment saying what it does. Commands that touch the lab need a running NIKA session (written `<SESSION_ID>`); only one lab job may run at a time.

## 1. Observation bank (E1)

Injects every fault instance, runs the 15 tests five times, resets the lab, and writes the bank. It takes about four hours and can be restarted: finished instances are skipped.

```bash
uv run python -m tools.bank --session <SESSION_ID>   # E1 bank -> results/bank (add --list first to see the plan)
```

## 2. Likelihood tables

Builds the table of how often each test result appears under each fault, from the tuning split only.

```bash
uv run python -m tools.likelihood   # results/bank -> results/tables_v1.json
```

## 3. Repair matrix (E2)

Tries every repair on every fault and records whether service comes back and how long it takes.

```bash
uv run python -m repair.matrix --session <SESSION_ID>   # E2 -> results/repair_matrix.csv (add --dry-run to see the attempts)
```

## 4. Calibration

Turns the bank and the repair matrix into the settling waits and clean-up times used by the cost model.

```bash
uv run python -m cost.calibrate   # bank + repair matrix -> results/calibration_v1.json
```

## 5. Leakage check

Makes sure no tuning data reached the scoring side. Run it before any experiment that scores arms.

```bash
uv run python -m experiments.check_leakage   # reads bank, tables, matrix and incidents; exit code is non-zero on a leak
```

## 6. Replay experiment (E4)

All arms on the recorded scoring incidents, at every threshold, 20 replays each. No lab is needed.

```bash
uv run python -m experiments.e4_replay   # bank + matrix -> results/incidents_replay.csv and raw/steps/replay/
```

## 7. Live validation (E5)

Arms A, B and E on the real network, 9 faults times 2 incidents, tau 0.9. Look at the plan first, then run. A restart skips the attempts already in the table.

```bash
uv run python -m experiments.e5_live --session <SESSION_ID> --dry-run   # print the plan, touch nothing
uv run python -m experiments.e5_live --session <SESSION_ID>             # live run -> results/incidents_live.csv, raw/e5_live.log
```

## 8. Sensitivity runs (E6)

The variations of the frozen method listed in the design (reading effort, effort units, and so on).

```bash
uv run python -m experiments.e6_sensitivity   # sensitivity runs -> results/ (not yet written when this note was made)
```

## 9. Analysis

Tables and plots for the report from the result files above.

```bash
uv run python -m analysis   # result files -> tables and figures (not yet written when this note was made)
```

## Rules for the whole campaign

- Do not start a step while another lab job is running.
- Never edit files in `results/` by hand; rerun the step instead.
- If a step stops half-way, run the same command again: finished work is kept.
