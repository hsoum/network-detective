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
| `demo/` | Hichem | The NIKA demo shown to Dr. Dutta on 5 October |

## Reproduce the results

The measured data is in `results/`, so the offline steps run without the lab. Run everything from the
repository root after `uv sync`.

```shell
uv run pytest tests -q                                                    # 913 tests, about one minute
uv run python -m experiments.check_leakage                                # tuning and scoring data are separate
uv run python -m experiments.e4_replay --taus 0.7,0.8,0.9,0.95,schedule   # E4: replay every arm on the scoring incidents
uv run python -m experiments.e6_sensitivity                               # E6: the seven sensitivity analyses (item 4 takes about 20 minutes)
uv run python -m analysis --results results --out results/analysis        # statistics, hypothesis verdicts, tables, figures
uv run python report/make_tables.py                                       # page-width tables for the report and the slides
(cd report && pdflatex main && bibtex main && pdflatex main && pdflatex main)   # the report
(cd slides && pdflatex deck && pdflatex deck)                             # the slides
```

The live measurements need the lab (Setup below) and take about ten hours on a laptop; every step
resumes from its own output file if it is interrupted.

```shell
experiments/start_night_run.sh            # E1 bank, likelihood tables, E2 repair matrix, calibration, E5 live validation
tail -f results/raw/chain.log             # progress; the last line is "CHAIN DONE"
```

Arms C and D run on local models and need an NVIDIA GPU with 8 GB; see `agent/MODEL_ARMS.md`,
section 3b, and `experiments/run_local_chain.sh`. Their answers are cached in
`results/local_*/belief_cache.jsonl`, so the replay can be repeated without a GPU.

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
