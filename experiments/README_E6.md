# E6: sensitivity analyses (DESIGN 9.3)

`experiments/e6_sensitivity.py` runs the seven analyses of DESIGN 9.3 in replay. Inputs are the same as E4's
(bank, repair matrix, tables, calibration, constants). Outputs go to `<out-dir>/sensitivity/` and never touch
`<out-dir>/incidents_replay.csv`; the incident files and step logs of each run are kept in
`<out-dir>/sensitivity/raw/<run name>/`.

```bash
uv run python -m experiments.e6_sensitivity                       # all seven, tau 0.9, 20 replays, 200 draws
uv run python -m experiments.e6_sensitivity --items 2,6 --arms A,E --n 5
uv run python -m experiments.e6_sensitivity --items 4 --draws 20
```

Options: `--items` (1-7), `--tau` (default 0.9), `--n`, `--arms`, `--draws`, `--bank`, `--matrix`, `--tables`,
`--calibration`, `--constants`, `--out-dir`, `--real-clock`.

| Item | Function | File(s) in `sensitivity/` |
|---|---|---|
| 1 | `one_at_a_time` | `one_at_a_time.csv` (constant, value, arm, mean_cost, rank, ranking_changed) |
| 2 | `reading_r2_vs_r3` | `reading_r2_vs_r3.csv` |
| 3 | `decision_fragility` | `decision_fragility.csv`, `decision_fragility_summary.csv` |
| 4 | `cost_perturbation` | `cost_perturbation.csv`, `cost_perturbation_summary.csv` |
| 5 | `tau_schedule_vs_fixed` | `tau_schedule_vs_fixed.csv` |
| 6 | `units_vs_measured` | `units_vs_measured.csv` |
| 7 | `reading_scale` | `reading_scale.csv` (scale, arm, mean_cost, rank, best_arm, diff_vs_best, diff_lo, diff_hi, n_pairs) |

## How each item works

1. **One at a time.** `sweep_plan` reads `constants_v1.1.json`: each numeric constant goes to the values of its
   `sweep` field (multipliers are applied to the value), or to x0.5 and x2 when it has no range. Lists
   (`tau_bounds`, `tau_fixed`) are skipped. `K_max` and `J_max` are rounded to whole numbers of at least 1 and
   `settle_percentile` is capped at 100. Each run builds `CostModel(..., overrides={key: value})`, the model's own
   mechanism, so its label ends in `-sweep`. The agents replan under the swept constants. `t_tok` is swept through
   the input price (`reading_usd_per_mtok_in`), which only acts under reading R3, so those runs use R3 and are compared
   with their own `baseline_R3` rows. `ranking_changed` is True when the rank of any arm differs from the baseline.
   `settle_percentile` is read by `cost.calibrate`, not by the model, so sweeping it here leaves the costs unchanged.
2. **R2 versus R3.** Two full runs, `reading="R2"` and `reading="R3"`.
3. **Decision fragility.** One baseline run; every logged test step gives
   `ratio_best / ratio_runner_up - 1` (at least 0; infinite when the runner-up has ratio 0 or does not exist).
   The summary has quantiles per arm.
4. **Cost perturbation.** Each draw multiplies every tool's believed and charged test cost by an independent
   log-normal factor (median 1, sigma 0.5), through `PerturbedCostModel`. Draw `d` of seed `s` uses the random
   stream `s * 1000003 + d`. The summary counts the draws that keep the whole baseline ranking and the draws that
   keep the best arm.
5. **Schedule versus fixed tau.** One run with `schedule` and every fixed tau; `rank_of_tau` ranks the thresholds
   inside each arm.
6. **Units versus measured.** `use_effort_units=True` for choosing, scoring in seconds; `difference` is units minus
   measured.
7. **Reading scale.** The reading constants `a`, `b_vs` and `b_hh` are multiplied together by each scale (default
   0, 0.25, 0.5, 1, 2, 4, 8; a negative scale or an empty list is refused before anything runs), through the cost
   model's `overrides`. Every arm replays at the common tau and the agents replan under the scaled constants; the run
   of scale `m` is kept in `sensitivity/raw/reading_x<m>/`. The cheapest arm of each scale is `best_arm`;
   `diff_vs_best`, `diff_lo`, `diff_hi` and `n_pairs` come from `analysis.stats.paired_diff` (mean of arm minus best,
   paired by incident seed, 95% bootstrap interval with 2000 resamples and seed 20261014). The best arm's own row has
   0, 0, 0 and its number of incidents.

Ranks are competition ranks: 1 is the cheapest, equal costs share the lowest rank.

## Determinism and the CPU clock

The agent's own cost is its CPU time, which differs on every run. Sensitivity runs therefore use a clock that always
reads 0 (agent cost 0), so two runs give byte-identical files. The comparison between arms then leaves out the CPU
cost of thinking; pass `--real-clock` to include it.

## Tests

`uv run pytest tests/test_e6_sensitivity.py` (about 8 s, synthetic bank).
