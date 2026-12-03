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
| n_users | int | PCs whose user check failed right after injection (outage term, §6.5) |
| visible | bool | at least one of up to 5 user checks on the ticket PC was abnormal (DESIGN §3.5) |
| ticket_label | str | label of the first abnormal user check (`lab.UserCheck.label`), `ok` when invisible |
| ticket_output | str | raw output of that user check |
| ticket_seconds | float | wall-clock time of that user check |
| injected_at | float | Unix time of injection |
| persisted | bool | the fault was still visible after the last tool run (no self-healing) |
| reset_ok | bool | reset reached a healthy network (health probe passed) |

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
matching `contracts.StepRecord` lines.

## cost/constants_v1.1.json — frozen cost-model constants (docs/DESIGN.md §6.7)

Written once at the freeze and never edited; a change creates the next version (`constants_v1.2.json`) and a
DEVIATIONS.md entry.
