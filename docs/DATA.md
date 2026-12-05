# Data dictionary

Every file the experiments write, with its fields. Times are seconds, sizes are bytes, timestamps
are Unix seconds. JSONL = one JSON object per line; `.jsonl.gz` = the same, gzip-compressed.
Files under `results/raw/` are ignored by git; everything else under `results/` is committed.

## results/bank/instances.jsonl — one line per fault instance measured in E1

| Field | Type | Meaning |
|---|---|---|
| instance_id | str | `<fault_id>__<ticket_pc>__<host>-<intf>__<severity>`, or `healthy__<n>` |
| fault_id | str | one of `contracts.MUST_FAULTS`, or `healthy` |
| split | str | `tuning` (seed < 1000), `scoring` (seed ≥ 1000) or `healthy` |
| seed | int | seed the instance was drawn from |
| ticket_pc | str | PC whose user check is the ticket |
| host, intf | str | where the fault went (`intf` empty when not a link fault) |
| params | object | injection parameters as passed (`--set` values or our loss helper's) |
| n_users | int | PCs whose user check failed right after injection (outage term, §6.5); at least 1 for a visible instance (ticket PC counted, DEVIATIONS 27) |
| visible | bool | at least one of up to 5 user checks on the ticket PC was abnormal (DESIGN §3.5) |
| ticket_label | str | label of the first abnormal user check (`lab.UserCheck.label`), `ok` when invisible |
| ticket_output | str | raw output of that user check |
| ticket_seconds | float | wall-clock time of that user check |
| injected_at | float | Unix time of injection |
| persisted | bool | the fault was still visible after the last tool run (no self-healing) |
| reset_ok | bool | reset reached a healthy network (health probe passed) |

A line may be followed by a later line for the same `instance_id`; every reader (`cost.bank_io.read_instances`) keeps the newest.
Three lines are corrections appended on 2026-12-05 by `experiments/fix_bank_users.py` (DEVIATIONS 27); they carry two extra fields:

| Field | Type | Meaning |
|---|---|---|
| n_users_recorded | int | the value of the original line (0), kept as evidence; the original line stays in the file |
| n_users_corrected_by | str | the script that wrote the corrected line (`experiments/fix_bank_users.py`) |

The file therefore has 63 lines for 60 instances.

## results/bank/runs.jsonl.gz — one line per tool run in E1

| Field | Type | Meaning |
|---|---|---|
| instance_id | str | instance the run belongs to |
| fault_id, split | str | copied from the instance, so the file is usable on its own |
| tool | str | tool name from the frozen catalogue (`tools/README.md`) |
| rep | int | 0 … K−1, order of the run within the instance |
| label | str | outcome label from the tool's parser |
| seconds | float | wall-clock time around `docker exec`, all vantage hosts included |
| lines, tokens | int | output size (tokens under tiktoken `cl100k_base`) |
| bytes_sent, hops | int | traffic sent by the test and router hops it crossed |
| output | str | raw output, exactly as printed |
| ts | float | Unix time the run started |

## results/repair_matrix.csv — one row per repair attempt in E2

| Field | Type | Meaning |
|---|---|---|
| instance_id, fault_id | str | the fault actually present |
| repair | str | repair applied, named by the fault it targets (`repair_<fault_id>`) |
| correct | bool | repair targets the true fault |
| rep | int | repetition |
| seconds | float | repair time, localisation included |
| changed | bool | the repair found something to change |
| settle_seconds | float | wait before verification |
| service_up | bool | verification passed |
| new_failures | str | `;`-separated probe items broken by the repair (empty when none) |
| verify_seconds | float | time of the verification check |
| rollback_seconds | float | time to undo the repair (0 when verification passed) |
| rollback_ok | bool | the probe after rollback matches the pre-repair state |
| cleanup_seconds | float | time to clear new failures (0 when none) |
| ts | float | Unix time the attempt started |

## results/incidents_<mode>.csv — one `contracts.IncidentResult` per row (E4 replay, E5 live)

Columns are the dataclass fields in order. `results/raw/steps/<mode>/<arm>.jsonl` holds the
matching `contracts.StepRecord` lines. Two columns are easy to misread:

- `restored` is true when the ticket user's check passed after one of the agent's own repairs. It does not say that the rest of the
  network is healthy: `new_failures` counts repairs that broke something, and the agent never undoes a repair (DEVIATIONS 28).
- the step of kind `rollback` is an estimated clean-up charge (c_dmg), not an executed operation. Its label is `cleanup_estimated`
  (`cleanup` in step files written before 2026-12-05). Live, its seconds are the calibration's `c_dmg_s` for that repair; in replay they
  come from the repair matrix.

Other result folders with the same columns and the same replay incidents, all exploratory (agent/MODEL_ARMS.md; DEVIATIONS 21 to 25):

| Folder | Rows | What |
|---|---|---|
| `results/local_chat/` | 5,200 | arms C (Qwen2.5-7B, verbal) and D-logprob, 5 thresholds × 520 |
| `results/local_kev/` | 2,600 | arm D on Kev-0.8B, 5 thresholds × 520 |
| `results/claude_cli/`, `results/claude_cli_haiku/` | 26 each | arm C on Sonnet 5.5 and Haiku 5.5, τ = 0.9, one replay per visible scoring instance |
| `.../lowtau/` | 104 each | the same 26 incidents at τ = 0.5, 0.6, 0.7, 0.8 |

Each holds a `belief_cache.jsonl` with the model answers, so a replay does not call the model again. Their `n_users` and outage term
were brought in line with the corrected bank by `experiments/fix_outage_users.py` (DEVIATIONS 27).

## results/analysis/ — written by `python -m analysis`

`summary.json` and `tables/*.csv|tex`; keys and tables are described in `analysis/README.md`, including the instance-clustered
tables `clustered_comparisons` and `clustered_arm_summary` (DEVIATIONS 30).

## cost/constants_v1.1.json — frozen cost-model constants (docs/DESIGN.md §6.7)

Written once at the freeze and never edited; a change creates the next version (`constants_v1.2.json`) and a
DEVIATIONS.md entry.

## Limits of the data

- The statistics describe one recorded bench: 26 visible scoring instances (60 instances in the bank, 27 scoring of which 1 invisible),
  each replayed 20 times with shared recorded measurements. Replay-level intervals mostly reflect replay-to-replay variation; the
  clustered analysis (instances as the unit) gives wider intervals and, for E against E×3, an interval that includes 0 (DEVIATIONS 30).
- Live validation is small: 54 incidents (9 faults × 2 × arms A, B, E at τ = 0.9). Replay underestimates absolute live costs: in
  `results/analysis/tables/replay_vs_live.csv` no per-fault live mean lies inside its replay interval. Replay supports comparisons between
  arms, not absolute cost.
- `restored` is not "the whole network is healthy" (see above).
- The measurement-failure path (retry once, then end the incident; DEVIATIONS 29) was checked live once. A live check of 12 incidents on 2026-12-05 (four faults, arms A, B and E, `results/live_check_20261205/`) ran with the changed code: 12 restored, no measurement failure, `n_users` at least 1 on every row. No command failed during it, so the retry itself was not triggered on the live network; that branch is tested against stubs.
- Intermittent faults: `n_users` of the corrected instances is a lower bound (DEVIATIONS 27).
- Substitute-model arms (Qwen2.5-7B, Kev-0.8B, Sonnet 5.5, Haiku 5.5) are exploratory. H4 (Jev) was not run.
