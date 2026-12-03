"""Read the files the E1 and E2 campaigns write (docs/DATA.md): bank instances, bank runs, repair matrix."""

from __future__ import annotations                          # type hints may name classes defined further down
import csv                                                  # the repair matrix is a CSV file
import gzip                                                 # runs.jsonl.gz is gzip-compressed
import json                                                 # one JSON object per line
from pathlib import Path                                    # file-system paths

MATRIX_COLUMNS = ("instance_id", "fault_id", "repair", "correct", "rep", "seconds", "changed", "settle_seconds",  # first columns: identity and the repair applied
                  "service_up", "new_failures", "verify_seconds", "rollback_seconds", "rollback_ok",    # outcome and timing columns
                  "cleanup_seconds", "ts")                                                              # every column docs/DATA.md promises for results/repair_matrix.csv


def as_bool(text: str) -> bool:                               # CSV text -> True or False
    """Read a CSV boolean written by Python (True/False) or by hand (true, 1, yes)."""
    return str(text).strip().lower() in ("true", "1", "yes")  # anything else counts as false


def find_bank_file(bank_dir: str | Path, name: str) -> Path:               # bank folder, plain file name -> path of the plain or .gz file
    """Locate a bank file by its plain name, accepting a .gz copy next to it (runs.jsonl or runs.jsonl.gz)."""
    base = Path(bank_dir)                                                  # the bank folder, results/bank by default
    for candidate in (base / name, base / (name + ".gz")):                 # plain first, then compressed
        if candidate.exists():                                             # found it
            return candidate                                               # the path to open
    raise FileNotFoundError(f"bank file {name}[.gz] not found in {base}")  # fail loudly, never guess


def iter_jsonl(path: str | Path):                           # file path -> generator of dicts
    """Yield every line of a .jsonl or .jsonl.gz file as one dict, lazily."""
    path = Path(path)                                       # accept str or Path
    opener = gzip.open if path.suffix == ".gz" else open    # gzip files need gzip.open (it reads concatenated members as one stream)
    with opener(path, "rt", encoding="utf-8") as f:         # text mode, UTF-8
        for line in f:                                      # one JSON object per line
            if line.strip():                                # skip blank lines
                yield json.loads(line)                      # parse the object


def read_jsonl(path: str | Path) -> list[dict]:             # file path -> list of dicts
    """Read every line of a .jsonl or .jsonl.gz file as one dict."""
    return list(iter_jsonl(path))                           # all objects, in file order


def read_instances(bank_dir: str | Path) -> list[dict]:                  # bank folder -> instance dicts
    """All fault instances measured in E1; a later line for the same instance replaces an earlier one (a re-run), as in tools.store."""
    latest: dict[str, dict] = {}                                         # instance_id -> its last line
    for rec in iter_jsonl(find_bank_file(bank_dir, "instances.jsonl")):  # file order
        latest[rec["instance_id"]] = rec                                 # keep the newest
    return list(latest.values())                                         # in first-seen order


def read_runs(bank_dir: str | Path) -> list[dict]:                       # bank folder -> run dicts
    """All tool runs measured in E1; a repeated (instance, tool, rep) keeps its last copy and a truncated last gzip member is ignored."""
    latest: dict[tuple, dict] = {}                                       # (instance_id, tool, rep) -> its last row
    try:                                                                 # a campaign killed mid-write leaves a damaged last member
        for row in iter_jsonl(find_bank_file(bank_dir, "runs.jsonl")):   # file order
            latest[(row["instance_id"], row["tool"], row["rep"])] = row  # a re-run of the instance replaces the old rows
    except (EOFError, gzip.BadGzipFile, json.JSONDecodeError):           # keep what was readable before the damage
        pass                                                             # the instance has no line in instances.jsonl, so it will be measured again
    return list(latest.values())                                         # in first-seen order


def read_matrix(path: str | Path) -> list[dict]:                                                        # CSV path -> typed row dicts
    """Read results/repair_matrix.csv with typed fields; new_failures becomes a tuple of probe items."""
    with open(path, newline="", encoding="utf-8") as f:                                                 # CSV with a header row
        reader = csv.DictReader(f)                                                                      # rows as dicts of text
        missing = [c for c in MATRIX_COLUMNS if c not in (reader.fieldnames or [])]                     # columns the file lacks
        if missing:                                                                                     # the file does not follow docs/DATA.md
            raise ValueError(f"{path} lacks columns {missing}")                                         # name them
        rows = []                                                                                       # typed rows
        for raw in reader:                                                                              # one repair attempt per row
            rows.append({                                                                               # typed copy of the row
                "instance_id": raw["instance_id"], "fault_id": raw["fault_id"], "repair": raw["repair"],  # identity text
                "correct": as_bool(raw["correct"]), "rep": int(float(raw["rep"])),                      # repair targets the true fault; repetition
                "seconds": float(raw["seconds"]), "changed": as_bool(raw["changed"]),                   # repair time; found something to change
                "settle_seconds": float(raw["settle_seconds"]), "service_up": as_bool(raw["service_up"]),  # wait; verified
                "new_failures": tuple(x for x in raw["new_failures"].split(";") if x),                  # probe items broken by the repair
                "verify_seconds": float(raw["verify_seconds"]), "rollback_seconds": float(raw["rollback_seconds"]),  # times
                "rollback_ok": as_bool(raw["rollback_ok"]), "cleanup_seconds": float(raw["cleanup_seconds"]),  # clean-up
                "ts": float(raw["ts"] or 0.0)})                                                         # Unix start time
    return rows                                                                                         # every attempt, in file order
