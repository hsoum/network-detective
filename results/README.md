# results/

One CSV row per finished incident, in the `IncidentResult` shape from `contracts.py`, plus the
tool timings and the failed-repair log. Raw per-run logs go in `results/raw/`, which git ignores.
The fields of every file are in `docs/DATA.md`.

| Path | What it holds |
|---|---|
| `bank/` | E1 observation bank (`instances.jsonl`, `runs.jsonl.gz`, `campaign.log`). `instances.jsonl` keeps the original lines and three appended corrections of 2026-12-05 (DEVIATIONS 27); readers keep the newest line per instance |
| `tables_v1.json`, `repair_matrix.csv`, `calibration_v1.json` | likelihood tables, E2 repair matrix, calibration of the cost model |
| `incidents_replay.csv`, `incidents_live.csv` | E4 replay (15,600 rows) and E5 live validation (54 rows) |
| `sensitivity/` | E6, seven analyses |
| `analysis/` | `python -m analysis` output: `summary.json`, `tables/`, `figures/`; includes the instance-clustered tables |
| `local_chat/`, `local_kev/`, `claude_cli/`, `claude_cli_haiku/` (and `lowtau/`) | exploratory model arms with their cached answers; see `agent/MODEL_ARMS.md` |
| `faults_selftest.csv` | acceptance test of the fault injector (27 rows) |

State: frozen 2026-11-12, corrected 2026-12-05 (DEVIATIONS 27 to 30). Recorded data are never edited by hand: a correction is a script with a
dry run: `experiments/fix_bank_users.py` appends corrected lines and keeps the original ones; `experiments/fix_outage_users.py` rewrites
`n_users`, the outage term and the total of the affected rows in place and prints every old and new value (the earlier tables are in the
git history). The log of the 2026-12-05 rerun of
E4, E6 and the analysis is `raw/recompute_20261205.log`.
