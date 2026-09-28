"""Read and write the E1 bank files: instances.jsonl and runs.jsonl.gz (docs/DATA.md)."""

from __future__ import annotations                                   # type hints may name classes defined below
import gzip                                                          # runs.jsonl.gz is a gzip file made of one member per instance
import json                                                          # one JSON object per line
import os                                                            # fsync, so a finished instance is on disk before the next starts
from pathlib import Path                                             # file-system paths

INSTANCES = "instances.jsonl"                                        # one line per fault instance, written when the instance is finished
RUNS = "runs.jsonl.gz"                                               # one line per tool run, appended as a new gzip member per instance


def append_instance(bank_dir: Path, record: dict) -> None:          # add one finished instance; this line is the "complete" marker (resume key)
    """Append one finished instance to instances.jsonl; this line marks the instance complete."""
    bank_dir.mkdir(parents=True, exist_ok=True)                      # create results/bank on the first write
    with open(bank_dir / INSTANCES, "a", encoding="utf-8") as f:     # append mode: earlier lines are never touched
        f.write(json.dumps(record) + "\n")                           # one JSON object per line
        f.flush()                                                    # hand it to the operating system ...
        os.fsync(f.fileno())                                         # ... and to the disk


def append_runs(bank_dir: Path, rows: list[dict]) -> None:           # add all runs of one instance as one new gzip member, written in a single call
    """Append all runs of one instance to runs.jsonl.gz as one new gzip member."""
    bank_dir.mkdir(parents=True, exist_ok=True)                      # create results/bank on the first write
    payload = "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")  # one line per run
    blob = gzip.compress(payload)                                    # a complete member built in memory first, so a kill cannot leave half of it
    with open(bank_dir / RUNS, "ab") as f:                           # append: concatenated gzip members form a valid gzip file
        f.write(blob)                                                # one write call for the whole member
        f.flush()                                                    # hand it to the operating system ...
        os.fsync(f.fileno())                                         # ... and to the disk before the instance line is written


def load_instances(bank_dir: Path) -> list[dict]:                    # every finished instance, in file order; a later line replaces an earlier one
    """Every finished instance in file order; a later line for the same id replaces an earlier one."""
    path = Path(bank_dir) / INSTANCES                                # results/bank/instances.jsonl
    if not path.exists():                                            # nothing measured yet
        return []                                                    # an empty bank
    latest: dict[str, dict] = {}                                     # instance_id -> its last line (a re-run replaces the old measurement)
    for line in path.read_text(encoding="utf-8").splitlines():       # one JSON object per line
        if line.strip():                                             # skip blank lines
            rec = json.loads(line)                                   # parse the instance record
            latest[rec["instance_id"]] = rec                         # keep the newest line for this instance
    return list(latest.values())                                     # in first-seen order


def load_runs(bank_dir: Path) -> list[dict]:                         # every tool run; a repeated (instance, tool, rep) keeps its last copy
    """Every tool run; a repeated (instance, tool, rep) keeps its last copy and a damaged tail is ignored."""
    path = Path(bank_dir) / RUNS                                     # results/bank/runs.jsonl.gz
    if not path.exists():                                            # nothing measured yet
        return []                                                    # an empty bank
    latest: dict[tuple[str, str, int], dict] = {}                    # (instance_id, tool, rep) -> its last row
    try:                                                             # a campaign killed mid-write leaves a truncated last member
        with gzip.open(path, "rt", encoding="utf-8") as f:           # members are read back as one stream
            for line in f:                                           # one JSON object per line
                if line.strip():                                     # skip blank lines
                    row = json.loads(line)                           # parse the run record
                    latest[(row["instance_id"], row["tool"], row["rep"])] = row  # a re-run of the instance replaces the old rows
    except (EOFError, gzip.BadGzipFile, json.JSONDecodeError):       # keep what was readable before the damage
        pass                                                         # the instance has no line in instances.jsonl, so it will be measured again
    return list(latest.values())                                     # in first-seen order


def done_instance_ids(bank_dir: Path) -> set[str]:                   # instances already complete: the campaign skips them
    """Ids of the instances that are complete, which the campaign skips."""
    return {rec["instance_id"] for rec in load_instances(bank_dir)}  # the instance line is written last, so its presence means complete
