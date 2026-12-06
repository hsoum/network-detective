# AI Network Detective

Computer Networks final project, ESILV, Dr. Hrishikesh Dutta, 2026.

An agent that finds out why a network is broken, repairs it only when it is sure enough,
checks that the service works again, and counts the cost of every step in seconds. It runs
on [NIKA](https://github.com/sands-lab/nika), which breaks a virtual campus network on
purpose. NIKA stops at the diagnosis; repair, verification and cost are what we add.

**Team:** Hichem Soumati, Sid Ahmed Mekiri, Yuba Ouhraichou, Amani Brahimi.

## Layout

| Folder | Owner | What goes there |
|---|---|---|
| `contracts.py` | Everyone | The records each stream hands to the next (draft, agreed at the kick-off call) |
| `faults/` | Yuba | Inject and clear the 9 Must faults, our own `tc netem` loss fault, ground truth, reset |
| `tools/` | Amani | One function per diagnostic tool, timings, the likelihood table |
| `repair/` | Sid Ahmed | One repair per fault, the service check, new-failure detection |
| `agent/` | Hichem | Belief update, next test by information gain ÷ cost, repair at τ, the arms A to E and the local-model arms C and D |
| `cost/` | Hichem | The frozen cost model, in seconds |
| `experiments/` | Everyone | E4 replay, E5 live validation, E6 sensitivity, the leakage check, the run scripts |
| `analysis/` | Everyone | Statistics, hypothesis verdicts, tables and figures (`python -m analysis`) |
| `results/` | Everyone | Measured data: the bank, the repair matrix, one CSV row per incident, the analysis output |
| `docs/` | Everyone | `DESIGN.md` (frozen method), `DEVIATIONS.md` (every change, dated), `SOP.md` (how to run the lab), `EXPERIMENT_PAPER.md` (internal study paper for the team, not the hand-in report) |
| `report/` | Everyone | Final report (LaTeX), its fact sheet `FACTS.md` and the page-width tables |
| `slides/` | Everyone | Presentation of 11 December (LaTeX Beamer) |
| `cost-model-report/` | Hichem | Interim report on the cost model, 2 October |
| `demo/` | Hichem | The demo page (`demo/index.html`: 3D network view, incident player, results, evidence; see `demo/README.md`) and the NIKA demo script shown to Dr. Dutta on 5 October |

## Reproduce the results

The measured data is in `results/`, so the offline steps run without the lab. Run everything from the
repository root after `uv sync`.

```shell
uv run pytest tests -q                                                    # 1,173 passed, 3 skipped, 1 expected failure (17 live tests deselected), about two minutes
uv run python -m experiments.check_leakage                                # tuning and scoring data are separate
uv run python -m experiments.e4_replay --taus 0.7,0.8,0.9,0.95,schedule   # E4: replay every arm on the scoring incidents
uv run python -m experiments.e6_sensitivity                               # E6: the seven sensitivity analyses (item 4 takes about 20 minutes)
uv run python -m analysis --results results --out results/analysis        # statistics, hypothesis verdicts, tables, figures
uv run python report/make_tables.py                                       # page-width tables for the report and the slides
(cd report && pdflatex main && bibtex main && pdflatex main && pdflatex main)   # the report
(cd slides && pdflatex deck && pdflatex deck)                             # the slides
```

The analysis command above rewrites `results/analysis` with the registered arms (A, B, E, E x 0.5, E x 2, E x 3) only. The committed
`results/analysis` also holds the exploratory model arms; to rebuild it exactly, add the `--extra` flags of the recipe below.

The live measurements need the lab (Setup below) and take about ten hours on a laptop; every step
resumes from its own output file if it is interrupted.

```shell
experiments/start_night_run.sh            # E1 bank, likelihood tables, E2 repair matrix, calibration, E5 live validation
tail -f results/raw/chain.log             # progress; the last line is "CHAIN DONE"
```

A fresh E1 campaign counts the ticket PC among the affected users (DEVIATIONS 27), so it does not need `experiments.fix_bank_users` or
`experiments.fix_outage_users`. Those two scripts exist for data recorded before 2026-12-05, such as the bank of 2026-11-12. Both print what
they would change and write nothing unless `--apply` is given. `fix_bank_users` appends corrected lines and keeps the original ones;
`fix_outage_users` rewrites `n_users`, the outage term and the total of the affected rows in place (the dry run prints every old and new
value; the earlier tables are in the git history). Run them before E4, E6 and the analysis:

```shell
uv run python -m experiments.fix_bank_users                               # dry run: bank instances that are visible but list 0 users
uv run python -m experiments.fix_bank_users --apply                       # appends one corrected line per instance to results/bank/instances.jsonl
uv run python -m experiments.fix_outage_users results/local_chat/incidents_replay.csv results/local_kev/incidents_replay.csv \
    results/claude_cli/incidents_replay.csv results/claude_cli_haiku/incidents_replay.csv \
    results/claude_cli/lowtau/incidents_replay.csv results/claude_cli_haiku/lowtau/incidents_replay.csv   # dry run: tables of arms that cannot be replayed offline
uv run python -m experiments.fix_outage_users --apply <the same six files>   # recompute their outage term and total from the corrected bank
```

The main replay (`results/incidents_replay.csv`) and E6 are not corrected by `fix_outage_users`: rerun E4, E6 and the analysis after the
bank is corrected (the log of the 2026-12-05 rerun is `results/raw/recompute_20261205.log`). On the committed data all of this is done.

## Reproducing the exploratory model arms

These arms are exploratory and are not the registered test of H4 (Jev was not available): arms C and D on Qwen2.5-7B-Instruct
(`results/local_chat/`) and on Kev-0.8B (`results/local_kev/`), and arm C on Sonnet 5.5 and Haiku 5.5 through the Claude Code command line
on 26 incidents (`results/claude_cli/`, `results/claude_cli_haiku/`, and their `lowtau/` folders). They need hardware or access that the
offline steps above do not: a GPU with 8 GB for the local models, a Claude Code subscription for the command-line arms. Details:
`agent/MODEL_ARMS.md`, sections 3b and 3c.

```shell
setsid nohup experiments/run_local_chain.sh >> results/raw/local_chain.log 2>&1 < /dev/null &   # Qwen2.5-7B (llama.cpp container nd-llama) then Kev-0.8B (checkout in ~/nd-local/kev)
uv run python -m experiments.e4_replay --arms C --taus 0.9 --n 1 --claude-cli-model claude-sonnet-5-5 \
    --belief-cache results/claude_cli/belief_cache.jsonl --out-dir results/claude_cli          # 26 incidents, one replay per visible scoring instance
uv run python -m experiments.e4_replay --arms C --taus 0.9 --n 1 --claude-cli-model claude-haiku-5-5 \
    --belief-cache results/claude_cli_haiku/belief_cache.jsonl --out-dir results/claude_cli_haiku
uv run python -m experiments.e4_replay --arms C --taus 0.5,0.6,0.7,0.8 --n 1 --claude-cli-model claude-sonnet-5-5 \
    --belief-cache results/claude_cli/belief_cache.jsonl --out-dir results/claude_cli/lowtau   # lower thresholds, cached answers reused (same for Haiku)
uv run python -m analysis --results results --out results/analysis \
    --extra results/local_chat:C=C-qwen,D=D-logprob --extra results/local_kev:D=D-kev           # adds the local arms to every table and figure
```

The command-line arms cannot pin the sampling temperature, so a rerun without the cache can answer differently. The cached answers
(`results/*/belief_cache.jsonl`, also for the local models) let the replay be repeated without a GPU or a subscription: run the same
commands and the stored beliefs are used. The `lowtau/` folders are the same 26 incidents at τ = 0.5, 0.6, 0.7 and 0.8 with the cached
answers (DEVIATIONS 25). After a rerun on a bank recorded before 2026-12-05, apply `fix_outage_users` to these tables as shown above.

## Limits

- The statistics describe one recorded bench: 26 visible scoring instances, each replayed 20 times with shared recorded measurements.
  Replay-level intervals mostly reflect replay-to-replay variation; the instance-clustered analysis is wider and, for E against
  E x 3, includes 0 (DEVIATIONS 30, `analysis/README.md`).
- Live validation is small (54 incidents) and replay underestimates absolute live costs: no per-fault live mean lies inside its replay
  interval (`results/analysis/tables/replay_vs_live.csv`). Replay supports comparisons between arms, not absolute cost.
- `restored` means the ticket user's check passed after one of the agent's own repairs. The rest of the network may still carry new failures
  (DEVIATIONS 28); the agent never undoes a repair.
- The measurement-failure path (a command that did not run is retried once, then ends the incident; DEVIATIONS 29) was checked live once. A live check of 12 incidents on 2026-12-05 (four faults, arms A, B and E, `results/live_check_20261205/`) ran with the changed code: 12 restored, no measurement failure, `n_users` at least 1 on every row. No command failed during it, so the retry itself was not triggered on the live network; that branch is tested against stubs.
- After a repair that changes the network without ending the incident, replay still serves observations recorded on the initial
  state. 2.6% of the replays at threshold 0.9 run a test after a failed repair (81 of 3,120). The gap between E and A does not depend on
  them; the size of the gap between E and B does (DEVIATIONS 31, `results/analysis/replay_limit.json`). Four live incidents had a failed
  repair, too few to validate these paths.
- H4 (Jev) was not run. The model arms above are substitutes and exploratory.
- The user count of intermittent faults is a lower bound (DEVIATIONS 27).

## Setup

NIKA lives next to this repository, not inside it. Everyone uses the same commit.

```shell
git clone https://github.com/sands-lab/nika ~/nika        # NIKA's code, outside this repo
cd ~/nika                                                  # work inside NIKA's folder
git checkout 6b4f58a                                       # the commit the whole team uses
uv sync --extra kathara                                    # install NIKA and the Kathará backend into .venv
source .venv/bin/activate                                  # put the nika command on your PATH
cp .env.example .env                                       # API key file, stays on your laptop
cp config/nika.example.yaml config/nika.yaml               # run settings file
nika env run campus_lan -s s                               # start the 20-container campus network
```

You need Docker running (Docker Desktop with WSL2 integration on Windows), Python 3.12 or
newer, uv and git.

## Rules

- One branch per person; another teammate reviews each pull request before it merges.
- Our code calls NIKA; nobody edits NIKA's code.
- API keys stay in your local `.env`, which git ignores.
- A task is done when it runs from a fresh clone with one command written in its folder's
  README, has been tried on all 9 Must faults (or the README names the ones that fail), and
  its output is committed.

## The 9 Must faults

`dns_service_down` · `host_incorrect_dns` · `dns_lookup_latency` · random loss (our own
`tc netem` rule) · `link_packet_corruption` · `ospf_neighbor_missing` ·
`host_incorrect_gateway` · `link_capacity_bottleneck` · `incast_traffic_network_limitation`
