# AI Network Detective

Computer Networks final project, ESILV, 2026. Supervisor: Dr. Hrishikesh Dutta.
Team: Aboubakr Hichem SOUMATI, Sid Ahmed MEKIRI, Yuba OUHRAICHOU, Amani BRAHIMI.

When a service breaks on a campus network, our agent finds the cause, repairs it once it is confident enough, and
checks from the user's PC that the service is back. It picks each test by the information that test brings per
second, and it counts the whole incident in seconds: the tests, the repairs, the waits, the wrong repairs and the
time every affected user stays offline. It runs on [NIKA](https://github.com/sands-lab/nika), which emulates a
20-container campus network and injects faults into it. NIKA stops at the diagnosis. The repair, the verification
and the cost model are ours.

This folder is our repository at the end of the project, without its Git history.

**Contents:** [1. See the results](#1-see-the-results-nothing-to-install) ·
[2. Key results](#2-key-results) · [3. Run it](#3-run-it) · [4. Folder map](#4-folder-map) ·
[5. Where each number comes from](#5-where-each-number-comes-from) · [6. Not in this folder](#6-not-in-this-folder)

## 1. See the results (nothing to install)

| Open | What it is |
|---|---|
| `report/AI_Network_Detective_Report.pdf` | the report, as handed in on 10 December 2026 |
| `slides/AI_Network_Detective_Defense.pptx` | the defense slides of 11 December 2026, with the speaker notes |
| `demo/index.html` | the demo page: double-click it. It is one file and loads nothing from the internet |
| `results/analysis/figures/` | every figure, as PNG and PDF |
| `results/analysis/tables/` | every table, as CSV and LaTeX |

The demo page has four tabs:

1. **Network view**: the lab in 3D (its 20 hosts and their cables). Choose an incident and press space: the agent's
   terminal on the right prints each command, its result and what the agent now believes, and the map shows where
   the suspected causes sit. Drag to turn, scroll to zoom.
2. **Incident player**: one recorded incident step by step: the ticket, each test, the belief over the nine
   possible causes, the repair, the user check, and the cost split into its terms. "Compare with" puts two agents
   side by side on the same incident.
3. **Results**: the charts of the report and one card per hypothesis.
4. **Evidence**: the source files with their hash, the known limits, the commands to reproduce, and the log of
   every change to the method.

Press `n` (or the **Notes** button) for the longer explanations. `demo/README.md` describes the page in full.

## 2. Key results

The numbers come from `results/analysis/` and match the report. "Replay" means that recorded measurements of
the live lab are played back to the agent: 26 scoring fault instances, each replayed 20 times, so 520 incidents
per arm, all at the repair threshold τ = 0.9.

| Arm | How it chooses | Mean cost per incident (s) [95% CI] | Tests | Wrong repairs / 100 | Restored |
|---|---|---|---|---|---|
| A | fixed order, cheapest test first | 97.4 [89.6, 105.2] | 5.24 | 5.1 | 100.0% |
| B | cost-sensitive decision tree | 205.4 [163.3, 249.2] | 1.68 | 6.3 | 93.5% |
| **E** | **exact Bayes belief, next test by information gain per second (ours)** | **85.6 [78.9, 92.3]** | **1.83** | **2.4** | **100.0%** |
| E×0.5 | E with an under-confident belief | 91.3 [84.2, 98.2] | 3.13 | 2.2 | 100.0% |
| E×2 | E with an over-confident belief | 89.9 [82.8, 96.9] | 1.67 | 8.9 | 100.0% |
| E×3 | E with a more over-confident belief | 90.5 [83.2, 97.8] | 1.50 | 12.0 | 100.0% |

| Hypothesis | Verdict | Number behind it |
|---|---|---|
| H0: choosing by information per second is cheaper than A and B | supported | E − A = −11.8 s [−13.7, −10.1]; E − B = −119.8 s [−160.0, −81.4] |
| H1: a calibrated belief keeps wrong repairs within 1 − τ, a miscalibrated one does not | not supported | E keeps the promise at all four τ, but E×3 only clearly breaks it at τ = 0.95 (unclear at 0.9) |
| H2: at an equal wrong-repair rate, E costs no more | supported | E against E×2: −0.07 s [−0.12, −0.03], one comparable point |
| H3: the promise gap grows with the calibration error | not supported | ρ = −0.10 [−0.60, 0.45] over 16 points |
| H4: Jev's typed probabilities are better calibrated than verbalised ones | not run | Jev was not available (see below) |

How far these numbers go:

- **One recorded bench.** The intervals above treat each replay as one incident. Counted per instance (26 of
  them), they are wider: E − A [−18.0, −6.6] s and E − B [−212.2, −41.6] s. E is cheaper than B on 7 instances
  and ties on the other 19, so that gain rests on a few instances.
- **Live costs are higher.** On the running lab (54 incidents, 18 per arm) the mean costs were E 156.8 s,
  A 173.2 s and B 279.9 s, and E, A and B restored 18, 18 and 17 incidents. Replay keeps the order of the arms,
  but it underestimates absolute cost, so we use it to compare arms, not to predict a real incident's cost.
- **Model arms are exploratory.** Jev was not available, so the language-model arms ran on substitutes: Qwen2.5-7B
  and Kev-0.8B locally, Sonnet 5.5 and Haiku 5.5 on 26 incidents. All of them cost much more than E (at τ = 0.9,
  Sonnet 936.3 s and Haiku 1115.4 s against 88.6 s for E on the same incidents).
- Every change to the frozen method is dated in `docs/DEVIATIONS.md` (32 entries). The report's discussion
  (section 7) lists the other limits.

## 3. Run it

We ran everything on Windows with WSL2 (Ubuntu 24.04), Python 3.12.3, uv 0.9.9 and Docker 29.4.1, and checked this folder from scratch with Python 3.13.9. Levels 3.1 and
3.2 only need Python, so any system works. We ran level 3.3 on WSL2 only.

| Level | Needs | Time |
|---|---|---|
| 3.1 Tests, replay and analysis | Python ≥ 3.12 and [uv](https://docs.astral.sh/uv/getting-started/installation/) | about five minutes |
| 3.2 Demo page with live replay | the same | starts at once |
| 3.3 A real fault in the live lab | Docker and NIKA | a few minutes to set up |

Run every command from this folder unless it says otherwise.

### 3.1 Tests, replay and analysis (no lab needed)

The measurements of the live lab are recorded in `results/`, so this level runs on any laptop.

```shell
uv sync                                                                            # install the pinned versions (uv.lock) into .venv
uv run pytest tests -q                                                             # the test suite, about three minutes
uv run python -m experiments.check_leakage                                         # check that tuning and scoring data never mix
uv run python -m experiments.e4_replay --taus 0.7,0.8,0.9,0.95,schedule --out-dir rerun   # replay all six arms at five thresholds, under a minute
uv run python -m analysis --results rerun --out rerun/analysis                     # statistics, verdicts, tables and figures, about 20 seconds
```

What you should see:

- `pytest`: 1195 passed, 3 skipped, 17 deselected, 1 xfailed. The deselected tests need the live lab (see 3.3).
  The expected failure is in `tests/test_e6_sensitivity.py`, and its reason is written next to it.
- `e4_replay`: `rerun/incidents_replay.csv` with 15,600 rows (26 instances × 20 replays × 6 arms × 5 thresholds).
- `analysis`: `rerun/analysis/tables/hypotheses.csv` gives the same five verdicts as the table above, and
  `rerun/analysis/tables/arm_summary.csv` the same costs. Every incident makes the same decisions as the
  recorded one. Only the agent's own computing time is measured again, so the mean costs differ by less than
  0.001 s.

Writing to `rerun/` leaves the recorded `results/` untouched, so you can compare the two folders. The recorded
`results/analysis/` also contains the exploratory model arms. To rebuild it exactly, add their cached results:

```shell
uv run python -m analysis --results results --out results/analysis \
    --extra results/local_chat:C=C-qwen,D=D-logprob --extra results/local_kev:D=D-kev
```

Optional: `uv run python -m experiments.e6_sensitivity` reruns the seven sensitivity analyses into
`results/sensitivity/` (about 20 minutes), and `uv run python report/make_results_tables.py` rewrites the report's
tables (`report/tables/res_*.tex`) and figures (`report/figures/reg_*`) from `results/`.

### 3.2 Demo page with live replay

```shell
uv run python -m demo.serve                     # then open http://127.0.0.1:8765/  (use --port 0 if the port is taken)
```

The badge at the top right turns to "Live replay". In the incident player, type any seed or press "Random seed":
the project's own code (`agent/runner.py`) then runs that incident on the spot instead of reading a recorded trace.

To rebuild `demo/index.html` from the results, run `uv run python -m demo.build`. The step traces it needs are
included (`results/raw/steps/` and the `raw/` folders of the model arms), and the build gives the same file byte
for byte.

### 3.3 A real fault in the live lab

This level needs Docker running (on Windows: Docker Desktop with WSL2 integration) and NIKA next to this folder.
NIKA is a separate project; we use it at commit `6b4f58a` and never edit it.

```shell
git clone https://github.com/sands-lab/nika ~/nika        # NIKA's code, outside this folder
cd ~/nika
git checkout 6b4f58a                                       # the commit we used
uv sync --extra kathara                                    # NIKA and its Kathará backend, in NIKA's own .venv
cp .env.example .env                                       # NIKA's settings files, as its own README asks
cp config/nika.example.yaml config/nika.yaml
```

If NIKA is somewhere else than `~/nika`, set `export NIKA_HOME=/path/to/nika`. Then, back in this folder:

```shell
uv run python -c "from faults.reset import fresh_session; print(fresh_session(None))"   # start, harden and check a lab: prints its session id
uv run python -m demo.serve --live-session <SESSION_ID>                                  # the demo page, attached to that lab
```

`fresh_session` starts the 20-container `campus_lan` lab (about one minute). It also hardens it: it stops DHCP
renewals on the two user PCs from undoing a DNS fault. Then it waits until every health check passes. Do not
start the lab with a plain `nika env run campus_lan -s s` for our experiments: that lab is not hardened.

On the **Network view**, the red **INJECT LIVE** button injects the fault chosen in the list into the real lab
(the same call as our live experiment). It waits until the user's check fails, then lets the chosen arm (A, B
or E) diagnose and repair the real network, and shows every step as it happens. At the end it resets the lab
and says whether it is healthy again. A DNS fault takes a few seconds before the ticket opens; a link fault
(loss, corruption, bottleneck) can take up to about two minutes. These runs are demonstrations: they are written
to `demo/live_runs/` and never to `results/`.

Other things you can do with a running lab:

```shell
uv run pytest tests -m live --session <SESSION_ID>          # the tests that touch the real lab
experiments/start_night_run.sh                              # the whole live campaign from a fresh lab, about ten hours
tail -f results/raw/chain.log                               # its progress; the last line is "CHAIN DONE"
```

The night run writes into `results/` and skips the work already recorded there, so to measure again from scratch,
run it on a copy of this folder. `docs/SOP.md` gives the campaign step by step, with what each step reads and
writes.

If something goes wrong:

- **After Docker restarts**, the lab containers stop and do not come back. Start a new lab with `fresh_session`
  and use its new id. `nika session ps` can still list old sessions as "running"; `docker ps` shows what really
  runs.
- **Only one job at a time** may use a lab: the demo page, the live tests and the campaign all inject faults.
- **To stop the lab**: `cd ~/nika && .venv/bin/nika session close --session_id <SESSION_ID> -y`.

## 4. Folder map

| Path | Owner | Content |
|---|---|---|
| `faults/` | Yuba | inject and clear the nine faults (eight from NIKA, plus our own `tc netem` loss), ground truth, reset, fresh lab |
| `tools/` | Amani | one function per diagnostic test, the test timings, the likelihood tables, the observation bank (E1) |
| `repair/` | Sid Ahmed | one repair per fault, the user's service check, new-failure detection, the repair matrix (E2) |
| `agent/` | Hichem | belief update, next test by information gain per second, repair at τ, arms A to E and the model arms |
| `cost/` | Hichem | the cost model in seconds and its calibration |
| `contracts.py`, `lab.py` | everyone | the records passed between the folders; access to the running lab |
| `experiments/` | everyone | E4 replay, E5 live validation, E6 sensitivity, the leakage check, the run scripts |
| `analysis/` | everyone | statistics, hypothesis verdicts, tables and figures (`python -m analysis`) |
| `results/` | everyone | the recorded data and the analysis output (`results/README.md`; the fields are in `docs/DATA.md`) |
| `demo/` | Hichem | the demo page, its build script and its server |
| `docs/` | everyone | `DESIGN.md` (the frozen method), `DEVIATIONS.md` (every dated change), `SOP.md` (run order), `DATA.md` (data fields), `RECON.md` (what we measured on the lab before the design) |
| `report/` | everyone | the report PDF, its tables and figures, and the scripts that write them |
| `slides/` | everyone | the defense slides |
| `cost-model-report/` | Hichem | the interim report on the cost model (October 2026) |
| `tests/` | everyone | the automated tests |

The folders `agent/`, `analysis/`, `cost/`, `demo/`, `faults/`, `repair/`, `tools/` and `results/` each have their
own README.

## 5. Where each number comes from

| Number | File |
|---|---|
| cost, tests, wrong repairs and restores per arm and threshold | `results/analysis/tables/arm_summary.csv` |
| the same, counted per instance | `results/analysis/tables/clustered_arm_summary.csv`, `clustered_comparisons.csv` |
| E − A, E − B and the other planned comparisons | `results/analysis/tables/planned_comparisons.csv` |
| hypothesis verdicts H0 to H4 | `results/analysis/tables/hypotheses.csv`, `results/analysis/summary.json` |
| calibration (ECE, reliability) | `results/analysis/tables/calibration.csv`, `reliability.csv` |
| one row per replayed incident (15,600) | `results/incidents_replay.csv` |
| one row per live incident (54) | `results/incidents_live.csv`; replay against live in `results/analysis/tables/replay_vs_live.csv` |
| model arms | `results/local_chat/`, `results/local_kev/`, `results/claude_cli/`, `results/claude_cli_haiku/` |
| sensitivity analyses | `results/sensitivity/*.csv` |
| measurements the replay is built from | `results/bank/` (observation bank), `results/repair_matrix.csv`, `results/calibration_v1.json` |

## 6. Not in this folder

- The Git history of the repository.
- NIKA itself (see 3.3).
- `results/sensitivity/raw/`: 2.6 GB of per-run logs of the sensitivity analyses. Their results are in
  `results/sensitivity/`, and 3.1 shows how to recompute them.
- Runs of the demo's live mode: they are demonstrations, not results.
- Our drafts and working notes for the report.
