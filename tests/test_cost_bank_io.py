"""Readers of the E1 bank and the E2 repair matrix (cost/bank_io.py): file names, re-run semantics, damaged files, typing."""

import gzip                                                 # runs.jsonl.gz
import json                                                 # one JSON object per line
from pathlib import Path                                    # file-system paths
import pytest                                               # fixtures, raises, importorskip
from cost import bank_io                                    # module under test
from agent_synth import build_world                         # a synthetic bank written in the documented format


def write_gz_members(path: Path, members: list[list[dict]]) -> None:                             # path, rows per member -> gzip file with one member per list
    """Write rows as one gzip member per list, concatenated, as the E1 campaign appends them."""
    with open(path, "wb") as f:                                                                  # binary append of members
        for rows in members:                                                                     # one member per instance
            f.write(gzip.compress("".join(json.dumps(r) + "\n" for r in rows).encode("utf-8")))  # a complete member


def test_find_bank_file_accepts_plain_and_compressed_names(tmp_path):                     # plain and compressed names are found
    (tmp_path / "runs.jsonl.gz").write_bytes(b"")                                         # compressed name only
    (tmp_path / "instances.jsonl").write_text("", encoding="utf-8")                       # plain name only
    assert bank_io.find_bank_file(tmp_path, "runs.jsonl").name == "runs.jsonl.gz"         # falls back to the .gz copy
    assert bank_io.find_bank_file(tmp_path, "instances.jsonl").name == "instances.jsonl"  # plain name first
    with pytest.raises(FileNotFoundError, match="nothing.jsonl"):                         # never guess
        bank_io.find_bank_file(tmp_path, "nothing.jsonl")                                 # absent


def test_a_later_instance_line_replaces_an_earlier_one(tmp_path):                                       # a later instance line replaces an earlier one
    rows = [{"instance_id": "a", "n_users": 1}, {"instance_id": "b", "n_users": 1}, {"instance_id": "a", "n_users": 2}]  # instance a was re-measured
    (tmp_path / "instances.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows) + "\n", encoding="utf-8")  # with a blank line at the end
    got = bank_io.read_instances(tmp_path)                                                              # read
    assert [(r["instance_id"], r["n_users"]) for r in got] == [("a", 2), ("b", 1)]                      # newest wins, first-seen order


def test_a_repeated_instance_tool_rep_keeps_its_last_copy(tmp_path):                         # a repeated (instance, tool, rep) keeps its last copy
    first = [{"instance_id": "a", "tool": "t", "rep": r, "label": "old"} for r in range(2)]  # first measurement of instance a
    again = [{"instance_id": "a", "tool": "t", "rep": 0, "label": "new"}]                    # a re-run of repetition 0
    write_gz_members(tmp_path / "runs.jsonl.gz", [first, again])                             # two members
    got = {(r["rep"]): r["label"] for r in bank_io.read_runs(tmp_path)}                      # by repetition
    assert got == {0: "new", 1: "old"}                                                       # the re-run replaced rep 0 only


def test_a_truncated_last_gzip_member_is_ignored(tmp_path):                                             # a truncated last gzip member is ignored
    good = [{"instance_id": "a", "tool": "t", "rep": r, "label": "ok"} for r in range(3)]               # a complete member
    broken = [{"instance_id": "b", "tool": "t", "rep": r, "label": "ok"} for r in range(3)]             # a member we will damage
    write_gz_members(tmp_path / "runs.jsonl.gz", [good, broken])                                        # two members
    blob = (tmp_path / "runs.jsonl.gz").read_bytes()                                                    # the file
    (tmp_path / "runs.jsonl.gz").write_bytes(blob[:-12])                                                # the campaign was killed while writing the last member
    got = bank_io.read_runs(tmp_path)                                                                   # read what is readable
    assert {r["instance_id"] for r in got} >= {"a"} and all(r["instance_id"] in ("a", "b") for r in got)  # the complete member survives


def test_read_matrix_types_the_fields_as_the_campaign_writes_them(tmp_path):                            # the matrix reader types the fields as the campaign writes them
    header = ",".join(bank_io.MATRIX_COLUMNS)                                                           # DATA.md columns
    row = "i1,f1,repair_f1,True,2,3.250,False,12.000,True,a;b,1.500,0.0,,4.5,1700000000.0"              # rollback_ok is empty: no rollback exists
    path = tmp_path / "repair_matrix.csv"                                                               # file
    path.write_text(header + "\n" + row + "\n", encoding="utf-8")                                       # write
    (got,) = bank_io.read_matrix(path)                                                                  # one row
    assert got["correct"] is True and got["rep"] == 2 and got["seconds"] == 3.25 and got["changed"] is False  # typed
    assert got["new_failures"] == ("a", "b") and got["service_up"] is True and got["cleanup_seconds"] == 4.5  # items split on ';'
    assert got["rollback_ok"] is False and got["rollback_seconds"] == 0.0                               # an empty cell reads as false


def test_an_empty_new_failures_cell_is_an_empty_tuple(tmp_path):                                        # an empty new_failures cell is an empty tuple
    header = ",".join(bank_io.MATRIX_COLUMNS)                                                           # DATA.md columns
    path = tmp_path / "m.csv"                                                                           # file
    path.write_text(header + "\ni1,f1,repair_f1,False,0,1.0,True,5.0,False,,1.5,0.0,,0.0,0.0\n", encoding="utf-8")  # no new failures
    assert bank_io.read_matrix(path)[0]["new_failures"] == ()                                           # nothing broke


def test_the_readers_agree_with_the_tools_package_on_a_synthetic_bank(tmp_path):         # the readers agree with the tools package on a synthetic bank
    store = pytest.importorskip("tools.store")                                           # Amani's reader, if present
    world = build_world(tmp_path / "w")                                                  # a bank in the documented format
    assert bank_io.read_instances(world["bank"]) == store.load_instances(world["bank"])  # same instances, same order
    assert bank_io.read_runs(world["bank"]) == store.load_runs(world["bank"])            # same runs, same order


def test_corrected_line_with_extra_keys_replaces_the_original(tmp_path):                                # a corrected re-line with extra fields wins
    rows = [{"instance_id": "a", "visible": True, "n_users": 0},                                        # as first recorded
            {"instance_id": "a", "visible": True, "n_users": 1, "n_users_recorded": 0, "n_users_corrected_by": "x"}]  # appended correction
    (tmp_path / "instances.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")  # the file
    got = bank_io.read_instances(tmp_path)                                                              # read
    assert len(got) == 1 and got[0]["n_users"] == 1 and got[0]["n_users_recorded"] == 0                 # newest line wins, extra keys kept
