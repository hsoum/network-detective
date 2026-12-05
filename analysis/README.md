# analysis

Turns the result files of the experiments into the tables, figures and numbers quoted in the report
(DESIGN 9.1-9.2). It only reads `results/`; it never changes it.

## How to run

    python -m analysis --results results --out results/analysis --tau 0.9 --n-boot 10000

    python -m analysis --results results --out results/analysis --extra results/local_chat:C=C-qwen,D=D-logprob --extra results/local_kev:D=D-kev

- `--results`: folder holding `incidents_replay.csv`. Optional: `incidents_live.csv` and `raw/steps/replay/<arm>.jsonl`.
- `--out`: where everything is written (created if needed).
- `--tau`: the main threshold. The planned comparisons, the cost-term figure, the heatmap and the calibration use this one.
- `--n-boot`: number of bootstrap resamples (seed fixed at 20261014, so two runs give identical files).
- `--extra DIR:ARM=LABEL[,ARM=LABEL...]` (repeatable): adds arms from another replay folder. `DIR` must hold
  `incidents_replay.csv` (and optionally `raw/steps/replay/`); each listed `ARM` is taken from it and renamed `LABEL`.
  Arms not listed are ignored. The added arms appear in every table and figure, in the calibration and in the H1 and H3 rows.
  Example: `results/local_chat:C=C-qwen,D=D-logprob` and `results/local_kev:D=D-kev`.
  A bad spec (no colon, no `ARM=LABEL`, folder or file missing, arm not in the folder, a label that is already an arm
  name or used twice) prints why and exits with code 2 before anything is written.

If `incidents_replay.csv` is missing or empty, or `--tau` is not in the data, the command prints why and exits with code 2.
A missing optional input is skipped with a printed note naming it.

## What it writes

`summary.json`: every headline number (strict JSON, missing values are `null`): settings, one entry per arm and
threshold, the planned comparisons, calibration per arm, replay-vs-live, the `hypotheses` block, `extra_comparisons`, `h3_exploratory`
and `clustered`. Quote the report text from here.

New keys (DEVIATIONS 30), all complementary to the registered analysis, which is unchanged:

- `clustered`: `label`, `unit` (bank instance), `n_instances` (26), `tau`, `planned_comparisons` (one entry per planned comparison with
  `mean_diff`, `lo`, `hi`, `n_instances`, `n_favour_x`, `n_favour_y`, `n_ties`, `tie_tolerance_s`, `wilcoxon_p`, `p_holm`),
  `instance_diffs` (the per-instance mean differences behind each comparison) and `arm_summary` (cost mean with an interval from
  resampling instances, per arm and threshold).
- `hypotheses.H3.n_independent_arms` (4) and `hypotheses.H3.dependence_note`: the 16 (arm, tau) points reuse the same incidents, so the
  interval is descriptive.

`tables/` (each as `.csv` for reading and `.tex` for pasting into LaTeX):
- `arm_summary`: per arm and threshold, mean cost with 95% interval, the six cost terms, tests, repairs,
  wrong repairs per 100 repairs, first-repair-correct rate, escalation rate, restored rate, time to restore.
- `per_fault_summary`: the same, split by fault.
- `planned_comparisons`: E against A, B, Ex3, Ex0.5 (and D against C when both exist): mean cost difference
  (first arm minus second, so negative means the first is cheaper), interval, Wilcoxon p and Holm-adjusted p.
- `extra_comparisons` (only with `--extra`): E against each added label, same columns as `planned_comparisons`, Holm-adjusted
  over the added labels only. The four planned comparisons and their p-values do not change when `--extra` is used.
- `clustered_comparisons`: the planned comparisons with the instance as the unit. Differences are paired on seed inside an instance,
  averaged per instance and bootstrapped over instances (same seed and `--n-boot`); `n_favour_x`, `n_favour_y` and `n_ties` count
  instances; the Wilcoxon p (Holm-adjusted) is computed on the per-instance values. A per-instance mean difference below
  `TIE_TOLERANCE_S` = 0.05 s (`stats.py`) is a tie: two arms that take the same decisions differ only by measured agent CPU time
  (`cost_agent_s`), so this noise must not decide a sign or a rank. When every difference is a tie, p is 1.
- `clustered_arm_summary`: per arm and threshold, the mean cost over all replays with the interval from resampling instances.
- `hypotheses`: H0 to H4 with the verdict and the numbers behind it (rules in DESIGN section 1). H0 uses tau 0.9. H1, H2 and H3
  use the data as read, extra arms included in the H1 and H3 rows. H2 compares E with Ex2 and Ex3 only. H3 uses the ECE of
  each repair-making arm among E, Ex0.5, Ex2, Ex3 and the added arms at each threshold, so it needs step logs; without them
  it says "not enough points". Arms A and B are left out of H3 (A has the same belief as E; B's belief is tree leaf frequencies).
  H4 reads "not run": it needs a Jev API key, which the project never had; the substitute-model arms do not decide it (DEVIATIONS 21, 26).
  The H3 row carries `n_independent_arms` and `dependence_note` in `summary.json`.
- `h1_promise`: per arm and threshold (0.7, 0.8, 0.9, 0.95), repairs, wrong repairs, rate, 95% Wilson interval, the promise
  1 - tau and the status (keeps, breaks, unclear, no repairs).
- `calibration`: per arm, expected calibration error, Brier score and number of repair decisions (needs step logs).
- `reliability`: the binned confidence-versus-accuracy data behind the reliability diagram (needs step logs).
- `replay_vs_live`: per arm and fault, whether the live mean cost lies inside the replay interval (needs live file).

`figures/` (each as `.pdf` for the report and `.png` for slides): `cost_by_arm`, `cost_components`,
`safety_vs_cost`, `per_fault_heatmap`, and when the optional inputs exist `reliability_diagram` and `replay_vs_live`.

The code is split in three files: `stats.py` (calculations), `figures.py` (drawing), `__main__.py` (reading files and writing outputs).

## Replay limit on failed repairs

    python -m analysis.replay_limit --results results --out results/analysis

Complementary, exploratory (DEVIATIONS 31). Writes `replay_limit.json` and `replay_limit_table.csv`: per arm and threshold, the
incidents with a failed repair, those that ran a test after it (exposed to initial-state observations), the cost they carry, the
comparisons recomputed without the exposed seeds, and the live incidents with a failed repair. It reuses the functions of
`stats.py` and changes no registered number.

## Wording limits

- The registered intervals resample replays. The 520 replays of an arm come from 26 bank instances (20 replays each, sharing recorded
  measurements), so those intervals mostly describe replay-to-replay variation. Describe conclusions as holding for this recorded bench
  of 26 instances, and prefer the `clustered` numbers when a statement is about instances.
- The registered Wilcoxon p-value of E against B is not reproducible between runs (0.917 on 2026-11-12, 0.65 on 2026-12-05 with the
  same mean difference and interval): most pairs are ties decided by microsecond differences of `cost_agent_s`. The registered verdict
  uses the bootstrap interval, which is stable. Do not quote that p-value.
- E against E×3: the registered interval excludes 0, the clustered one does not (−4.90 s [−12.45, +0.14]), so "E cheaper than E×3" does
  not hold at instance level.
