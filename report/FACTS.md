# Fact sheet for the report

Numbers and sources only. The report text is written by the team; nothing here is meant to be pasted
as prose. Every number comes from a file under `results/` and can be regenerated with the commands in
the top-level `README.md`. Costs are in seconds. Intervals are 95% bootstrap intervals (10,000
resamples, seed 20261014) unless stated.

Frozen on 2026-11-12. Session of the live runs: `20261112-003622-68537a` (NIKA commit 6b4f58a).

## 1. Problem description

| Fact | Value | Source |
|---|---|---|
| Scenario | NIKA `campus_lan`, emulated with Kathará on Docker | `docs/DESIGN.md` §3 |
| Faults studied | 9 (`contracts.MUST_FAULTS`) | `contracts.py` |
| Thresholds τ | 0.7, 0.8, 0.9, 0.95 and a cost-dependent schedule | DESIGN §6.6 |
| Cost unit | seconds: tests + repairs + damage + agent + escalation + outage | DESIGN §6.1 |

## 2. Key contributions (what was built and measured)

| Item | Value | Source |
|---|---|---|
| Observation bank (E1) | 60 instances: 27 tuning, 27 scoring, 6 healthy; 5 runs of every tool per instance | `results/bank/` |
| Invisible faults | 2 of 54 (both `link_packet_corruption` at 10%: one tuning, one scoring); excluded and counted | `results/tables_v1.json`, `results/raw/offline.log` |
| Failed resets in E1 | 0 | `results/bank/campaign.log` |
| Repair matrix (E2) | 117 planned jobs, 147 measured attempts: 45 correct repairs, 102 wrong repairs | `results/repair_matrix.csv` |
| Wrong repairs that still restored service | 17 of 102, all among the three link faults (loss, corruption, bottleneck) and two neighbours | same |
| Attempts that caused a new failure | 17 of 147 | same |
| Replay (E4) | 15,600 incidents = 6 arms × 5 thresholds × 520 (26 visible scoring instances × 20 replays), paired by seed | `results/incidents_replay.csv` |
| Live validation (E5) | 54 incidents = 9 faults × 2 × arms A, B, E at τ = 0.9; 0 failed, 0 invisible | `results/incidents_live.csv` |
| Sensitivity (E6) | 7 analyses | `results/sensitivity/` |
| Tests | 913 passed, 3 skipped, 1 expected failure | `pytest tests` |
| Deviations from the frozen design | 26 entries, each dated with its reason | `docs/DEVIATIONS.md` |

## 3. Existing similar works (numbers already checked in the research notes)

| Work | Number | Note |
|---|---|---|
| NIKA (arXiv 2512.16381) | detection 89.0 / 74.0 / 19.0%, localisation 68.7 / 36.0 / 5.5%, root cause 55.3 / 22.0 / 5.5% | no repair evaluation |
| AIOpsLab | best agent 59.32% overall, mitigation 54.55% | |
| RCACopilot | Micro-F1 0.766 | |
| Rish et al. 2005 | adaptive probing uses 60–75% fewer probes | compare with §6 below |

Check each number against the paper before citing; BibTeX keys are in `report/refs.bib`
(`nika2025`, `chen2025aiopslab`, `chen2024rcacopilot`, `rish2005`).

## 4. Methodology (values that the text needs)

| Quantity | Value | Source |
|---|---|---|
| Reading constants (R2) | a = 1.2 s, b_vs = 0.08 s per line, b_hh = 0.08 s per bit | `cost/constants_v1.1.json` |
| Escalation time T_h | 900 s (assumed) | same |
| Operator rate ρ_h | 50 USD per hour (assumed) | same |
| Outage weight ω | 1 (assumed) | same |
| Settling waits (95th percentile) | 0 s (three host/DNS-config repairs) to 29.5 s (incast); DNS service 12.1 s, OSPF 10.9 s, link faults 9.7–11.5 s | `results/calibration_v1.json` |
| Mean cost of a wrong repair | 31.7 s (gateway) to 73.9 s (incast) | same |
| Probability a repair causes a new failure | 0 (OSPF) to 0.30 (host DNS) | same |
| Median verification time | 1.15 s | same |
| Likelihood smoothing | α = 0.1, chosen by leave-one-instance-out log-loss (0.101 against 0.131, 0.180, 0.265) | `results/raw/chain.log` |
| Arms run | A fixed order, B decision tree, E exact Bayes, E×0.5, E×2, E×3 tempered | DESIGN §7 |

## 5. Code repository

Not yet public: the repository has no commits. The report needs a GitHub link that the lecturer can open.

## 6. Key results

### 6.1 Replay, τ = 0.9 (n = 520 per arm)

| Arm | Mean cost [95% CI] | Tests | Repairs | Wrong per 100 repairs | First repair correct | Escalated | Restored |
|---|---|---|---|---|---|---|---|
| A | 94.4 [86.7, 102.0] | 5.24 | 1.06 | 5.1 | 94.6% | 0% | 100% |
| B | 202.6 [160.4, 246.5] | 1.68 | 1.00 | 6.3 | 93.7% | 6.5% | 93.5% |
| E | 82.8 [76.1, 89.4] | 1.83 | 1.05 | 2.4 | 97.5% | 0% | 100% |
| E×0.5 | 88.4 [81.5, 95.2] | 3.13 | 1.05 | 2.2 | 97.7% | 0% | 100% |
| E×2 | 87.1 [80.1, 94.0] | 1.67 | 1.10 | 8.9 | 90.2% | 0% | 100% |
| E×3 | 87.7 [80.5, 94.8] | 1.50 | 1.14 | 12.0 | 90.2% | 0% | 100% |

Source: `results/analysis/tables/arm_summary.csv`. All thresholds: same file and Figure `cost_by_arm`.

- E against A uses 65% fewer tests (1.83 against 5.24). Rish et al. report 60–75% fewer probes.
- Cost split of E at τ = 0.9: tests 4.4, repairs 33.2, outage 45.2, escalation 0 (Figure `cost_components`).

### 6.2 Planned comparisons, τ = 0.9 (paired by seed, 520 pairs, Holm-adjusted Wilcoxon)

| Comparison | Mean difference [95% CI] | Adjusted p |
|---|---|---|
| E − A | −11.6 [−13.5, −9.9] | 5 × 10⁻⁶³ |
| E − B | −119.8 [−160.0, −81.4] | 0.92 |
| E − E×3 | −4.9 [−7.2, −2.8] | 8 × 10⁻⁸ |
| E − E×0.5 | −5.6 [−6.3, −5.0] | 1 × 10⁻⁸⁵ |

Source: `results/analysis/tables/planned_comparisons.csv`.

E − B: the mean gap is large but the rank test is not significant. B's mean is driven by escalations
(900 s each) on three faults: bottleneck 28%, corruption 22%, OSPF 13% of incidents; on the other six
faults B and E cost the same to within 0.1 s.

### 6.3 Hypotheses (decision rules frozen in DESIGN §2)

| ID | Verdict | Evidence |
|---|---|---|
| H0 | supported | E − A and E − B intervals both below 0 at τ = 0.9 |
| H1 | not supported | E keeps the promise at all four τ (2.4% wrong at τ = 0.9 and 0.95). E×3 breaks it at τ = 0.95 (12.0%, Wilson [9.6, 14.9] against 5%) but at τ = 0.9 its lower bound 9.6% is below the 10% promise, so the rule's "breaks at τ ≥ 0.9" is not met |
| H2 | supported, thin | only one of E's points lies inside E×2's range of wrong-repair rates (difference −0.07 s [−0.12, −0.03]); none inside E×3's |
| H3 | not supported | Spearman ρ = −0.10 [−0.60, 0.45] over 16 points (E, E×0.5, E×2, E×3 × four τ) |
| H4 | not run as registered | Jev is not available; see §6.7 for the local substitute |

Source: `results/analysis/tables/hypotheses.csv`, `h1_promise.csv`. A missed prediction is reported as a finding (DESIGN §2).

### 6.4 Calibration at τ = 0.9

| Arm | ECE | Brier | Repair decisions |
|---|---|---|---|
| A | 0.034 | 0.097 | 551 |
| B | 0.063 | 0.127 | 520 |
| E | 0.003 | 0.046 | 545 |
| E×0.5 | 0.009 | 0.040 | 545 |
| E×2 | 0.080 | 0.169 | 572 |
| E×3 | 0.111 | 0.234 | 592 |

Source: `results/analysis/tables/calibration.csv`, Figure `reliability_diagram`.

### 6.5 Live validation against replay (τ = 0.9)

| Arm | Live mean (n = 18) | Replay mean (n = 520) | Live tests | Replay tests |
|---|---|---|---|---|
| A | 173.2 | 94.4 | 5.7 | 5.2 |
| B | 279.9 | 202.6 | 1.8 | 1.7 |
| E | 156.8 | 82.8 | 2.3 | 1.8 |

- Order of the arms is the same live and in replay (E, A, B).
- Sign of E − A agrees for 8 of 9 faults (not for OSPF).
- No per-fault live mean lies inside the replay interval; live is 1.1 to 4.3 times replay, except B on
  three faults where replay is higher because replay includes escalations that the two live incidents did not hit.
- Test and repair costs agree (E: tests 5.8 live against 4.4 replay, repairs 34.4 against 33.2). The gap is
  in the outage term: live time to restore 71.1 s against 37.6 s for E.
- Two traced examples (`host_incorrect_dns`, `dns_lookup_latency`): the live clock is at 15–17 s when the
  agent starts (replay: 8 s), and gains about 15 s between the last test and the verified repair
  (replay: about 1 s). Both are user checks and health probes run by the test harness. This was not
  decomposed for every fault, and there are only two live incidents per fault and arm.
- Consequence: replay supports comparisons between arms; it is not an estimate of absolute cost.

Source: `results/analysis/tables/replay_vs_live.csv`, Figure `replay_vs_live`, `results/raw/steps/live/`.

### 6.6 Sensitivity (τ = 0.9, replay)

| Analysis | Result | Source |
|---|---|---|
| One constant at a time (14 constants, 29 runs at their low and high values) | E is rank 1 in all 29 runs; the order of the other arms changes in 7 | `one_at_a_time.csv` |
| Escalation time 300 s / 1,800 s | E unchanged at 82.8 (it never escalates); B 118 / 329 | same |
| Outage weight 0 / 0.1 / 10 | E 38 / 42 / 489, rank 1 each time | same |
| Reading as a model (R3) instead of a human (R2) | E 79.2 against 82.8, rank 1 in both; A moves from rank 5 to 4 | `reading_r2_vs_r3.csv` |
| All three reading constants scaled together | E is cheapest at ×0, 0.25, 0.5, 1, 2 and 4. At ×8 E×2 is 0.6 s cheaper than E, interval [−1.6, 2.9] | `reading_scale.csv` |
| Random error on every test cost (log-normal, σ = 0.5, 200 draws) | E stays cheapest in 91% of draws; the full order of six arms survives in 33% | `cost_perturbation_summary.csv` |
| Cost-dependent τ schedule against fixed τ | no gain: E 82.82 (schedule) against 82.62 (τ = 0.8) and 82.79 (τ = 0.9); identical to τ = 0.9 for A, B, E×3 | `tau_schedule_vs_fixed.csv` |
| Planning in effort units instead of measured seconds | same order of arms; every arm costs more (A +33.3 s, E +3.9 s) | `units_vs_measured.csv` |
| Decision fragility (median relative cost error that flips the chosen test) | E 0.23, B 0.38, A 0 (A does not choose) | `decision_fragility_summary.csv` |

The reading-scale analysis was added after the main results were seen (DEVIATIONS 20); it is a
robustness check, not a planned analysis.

### 6.7 Arms C and D on local models

Substitute for H4 (DEVIATIONS 21), replay, same 520 incidents and seeds as §6.1. Exploratory, not the registered test.
Model for C and D-logprob: Qwen2.5-7B-Instruct, 4-bit, llama.cpp, temperature 0, seed 0, on the laptop GPU.

| Arm, τ = 0.9 | Mean cost [95% CI] | Tests | Wrong per 100 repairs | First repair correct | Escalated | Restored | ECE |
|---|---|---|---|---|---|---|---|
| E (reference) | 82.8 [76.1, 89.4] | 1.83 | 2.4 | 97.5% | 0% | 100% | 0.003 |
| C, written top-3 probabilities | 1,333.4 [1,241.6, 1,423.0] | 7.99 | 83.2 | 29.8% | 62.1% | 37.9% | 0.786 |
| D-logprob, probability of the answer letter | 1,071.1 [979.0, 1,162.4] | 1.16 | 79.5 | 30.2% | 49.8% | 50.2% | 0.780 |

- Paired difference E − C: −1,250.6 [−1,338.1, −1,161.7]; E − D-logprob: −988.3 [−1,077.9, −899.3] (520 pairs each).
- Per fault (τ = 0.9): both arms get the first repair right on `dns_service_down` (98%, 100%) and `dns_lookup_latency` (98%, 98%),
  and on 0% of gateway, bottleneck, corruption, loss and OSPF incidents. `host_incorrect_dns`: C 32%, D-logprob 50%; incast: C 22%, D-logprob 13%.
- First repair tried: a DNS repair (service down or lookup latency) in 374 of 493 incidents with a repair for C and 402 of 520 for D-logprob.
- Mean confidence at the first repair is 0.91 to 1.00 on every fault, including the faults where it is always wrong.
- Escalations: C 215 after three failed repairs and 108 after 20 tests; D-logprob 259 after three failed repairs.
- Other thresholds: C 1,311 to 1,759 s, D-logprob 1,013 to 1,085 s; no threshold brings wrong repairs below 78 per 100.
- The agent's own cost (measured model time) is small: C 7.9 s, D-logprob 0.8 s per incident.
- A partial trial on the first 56 pairs had shown D-logprob level with E: those incidents were DNS faults only (the run goes fault by fault).
- 13,020 distinct questions were answered; identical questions were served from the cache.

Source: `results/local_chat/incidents_replay.csv`, `results/analysis/tables/arm_summary.csv`, `extra_comparisons.csv`, `calibration.csv`
(analysis run with `--extra results/local_chat:C=C-qwen,D=D-logprob --extra results/local_kev:D=D-kev`).

Arm D on Kev-0.8B v1.0 (served with its default calibration temperature 2.35, `results/local_kev/`): at every threshold (0.7, 0.8, 0.9, 0.95, schedule) all 520 incidents ran the 20-test limit and escalated; no repair was ever made. Mean cost 2,235.8 s [2,189.9, 2,281.8]; E − D-kev: −2,153.0 [−2,199.4, −2,106.9]; model time 24.5 s per incident. ECE is undefined (no repair decision). The variant `KEV_TEMPERATURE=1.0` (raw probabilities) was not run.

H3 with the local arms (exploratory, `summary.json` → `h3_exploratory`): Spearman ρ = 0.67 [0.27, 0.91] over 24 points (the 16 registered points plus C-qwen and D-logprob at four τ; D-kev has no repair, so no point). The registered H3 is unchanged: ρ = −0.10, 16 points.

**Arm C on a vendor model (sample).** `claude-sonnet-5-5` through the `claude -p` command line (subscription, no API key), one replay of each of the 26 visible scoring instances, same prompt and parser as arm C above (DEVIATIONS 23). Exploratory.

| Arm, τ = 0.9, same 26 incidents | Mean cost (s) | Tests | Wrong repairs | First repair correct | Escalated |
|---|---|---|---|---|---|
| E (reference) | 85.7 | 1.73 | see §6.1 | 96.2% | 0 of 26 |
| A (fixed order) | 95.2 | 5.12 | see §6.1 | 92.3% | 0 of 26 |
| C on Sonnet 5.5 | 894.9 | 9.12 | 0 of 16 repairs | 16 of 16 | 10 of 26 |
| C on Haiku 5.5 | 1,074.5 | 10.19 | 0 of 14 repairs | 14 of 14 | 12 of 26 |
| C on Qwen2.5-7B | 1,406.8 | 8.08 | see above | 28% | 65% |
| D-logprob on Qwen2.5-7B | 1,155.0 | 1.46 | see above | 27% | 54% |

- Sonnet 5.5 never made a wrong repair: all 16 repairs were right at the first attempt, mean stated confidence 0.92.
- It escalated 10 of 26 incidents, all after the 20-test limit without reaching τ = 0.9: every bottleneck, loss and OSPF incident (3 each) and 1 of 2 corruption incidents.
- On the five other faults it restored service every time; cost 21.9 s (host DNS) to 147.4 s (gateway, 7.3 tests).
- Agent cost: 65.5 s of model time per incident (263 calls, 6.5 s each, no parse failure, no retry).
- Haiku 5.5 (`claude-haiku-5-5`, same 26 incidents, DEVIATIONS 24): no wrong repair either (14 of 14 right, mean confidence 0.91); 12 escalations, all after the 20-test limit: every bottleneck, corruption, loss and OSPF incident and 1 of 3 incast incidents. It solved the gateway fault in 1.0 test (37.1 s) where Sonnet used 7.3 (147.4 s). Model time 68.3 s per incident (291 calls, 6.1 s each, no parse failure). Source: `results/claude_cli_haiku/`.
- Limits: 26 incidents, one replay per instance, no interval; each call carries the command line's own scaffolding tokens; sampling could not be pinned.

**Lower thresholds for the two vendor models (exploratory).**

| τ | Sonnet 5.5: cost (s) | tests | wrong / repairs | escalated | Haiku 5.5: cost (s) | tests | wrong / repairs | escalated | E: cost (s) |
|---|---|---|---|---|---|---|---|---|---|
| 0.5 | 220.1 | 1.3 | 10 / 36 | 1 | 116.9 | 0.5 | 5 / 31 | 0 | — |
| 0.6 | 284.8 | 4.5 | 5 / 30 | 2 | 118.0 | 0.8 | 4 / 30 | 0 | — |
| 0.7 | 520.7 | 5.5 | 1 / 23 | 5 | 128.3 | 1.4 | 3 / 30 | 0 | 85.3 |
| 0.8 | 674.1 | 7.3 | 1 / 20 | 7 | 154.5 | 2.9 | 3 / 30 | 0 | 85.5 |
| 0.9 | 894.9 | 9.1 | 0 / 16 | 10 | 1,074.5 | 10.2 | 0 / 14 | 12 | 85.7 |

- Same 26 incidents; E has 1 wrong repair in 27 at each of its thresholds. τ = 0.5 and 0.6 are not thresholds of the frozen design (DEVIATIONS 25).
- Haiku restores all 26 incidents at every threshold from 0.5 to 0.8; its wrong repairs are on OSPF (3), loss (1) and corruption (1) at τ = 0.5.
- Sonnet at τ = 0.5: 6 of its 10 wrong repairs are on the three gateway incidents (one escalates after three failed repairs), 3 on OSPF, 1 on bottleneck.
- Wrong repairs against the promise 1 − τ: Haiku 3 of 30 at τ = 0.8 (promise 20%) and 5 of 31 at τ = 0.5 (promise 50%); Sonnet 10 of 36 at τ = 0.5.

Source: `results/claude_cli/lowtau/`, `results/claude_cli_haiku/lowtau/`.

Source: `results/claude_cli/incidents_replay.csv`, `results/claude_cli/belief_cache.jsonl`.

## 7. Discussion: points the numbers support and limits to state

- Reading constants come from studies of menus and text, not command output (gap G1). Handled by the
  sweeps in §6.6, not removed.
- Escalation time, operator rate and outage weight are assumptions. E's cost does not depend on the first two.
- Replay under-states absolute cost (§6.5).
- Two packet-corruption instances at 10% were invisible to the user checks and are excluded.
- The three link faults share one physical repair, so a "wrong" repair among them often restores service (17 cases in E2).
- 26 scoring instances carry all 520 replays per arm: the intervals describe replay variation on those
  instances, not a new sample of networks.
- H1 and H3 were not supported; H2 rests on one comparable point.
- No comparison with the published agents of §3 on the same incidents: those works report detection and
  root-cause accuracy, this project reports cost and wrong repairs after a repair is applied.

## 8. Figures and tables ready for the report

Figures (`results/analysis/figures/*.pdf`): `cost_by_arm`, `safety_vs_cost`, `cost_components`,
`reliability_diagram`, `per_fault_heatmap`, `replay_vs_live`.
Tables (`results/analysis/tables/*.tex`): `arm_summary`, `planned_comparisons`, `hypotheses`,
`h1_promise`, `calibration`, `per_fault_summary`, `reliability`, `replay_vs_live`.
