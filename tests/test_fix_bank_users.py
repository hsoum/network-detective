"""experiments/fix_bank_users.py: visible instances recorded with zero users get one corrective line, idempotently."""

import json                                                           # one JSON object per line
from experiments import fix_bank_users as fx                          # module under test
from cost import bank_io                                              # the readers every consumer uses

ROWS = [{"instance_id": "a", "visible": True, "n_users": 0, "seed": 1},   # visible with zero users: to correct
        {"instance_id": "b", "visible": True, "n_users": 2, "seed": 2},   # fine
        {"instance_id": "c", "visible": False, "n_users": 0, "seed": 3}]  # invisible, zero users is right


def make(tmp_path):                                                   # a tmp bank folder with ROWS
    (tmp_path / "instances.jsonl").write_text("".join(json.dumps(r) + "\n" for r in ROWS), encoding="utf-8")  # the original file
    return tmp_path                                                   # the folder


def test_dry_run_changes_nothing_and_lists_the_instance(tmp_path, capsys):  # default is a dry run
    bank = make(tmp_path)                                             # tmp bank
    before = (bank / "instances.jsonl").read_bytes()                  # original bytes
    assert fx.main(["--bank", str(bank)]) == 0                        # runs without --apply
    assert (bank / "instances.jsonl").read_bytes() == before          # file untouched
    out = capsys.readouterr().out                                     # what was printed
    assert "a" in out and "n_users 0 -> 1" in out and "b" not in out.replace("bank", "")  # only a is listed


def test_apply_appends_a_line_and_keeps_the_original(tmp_path):       # evidence stays in the file
    bank = make(tmp_path)                                             # tmp bank
    before = (bank / "instances.jsonl").read_bytes()                  # original bytes
    fx.main(["--bank", str(bank), "--apply"])                         # correct
    after = (bank / "instances.jsonl").read_bytes()                   # new bytes
    assert after.startswith(before) and len(after.splitlines()) == 4  # original lines kept, one appended
    new = {r["instance_id"]: r for r in bank_io.read_instances(bank)} # the newest line wins
    assert new["a"]["n_users"] == 1 and new["a"]["n_users_recorded"] == 0  # corrected, old value kept
    assert new["a"]["n_users_corrected_by"] == "experiments/fix_bank_users.py"  # who corrected it
    assert new["b"]["n_users"] == 2 and new["c"]["n_users"] == 0      # the others are unchanged
    assert len(bank_io.read_instances(bank)) == 3                     # still three instances


def test_apply_twice_is_idempotent(tmp_path):                         # a second run changes nothing
    bank = make(tmp_path)                                             # tmp bank
    fx.main(["--bank", str(bank), "--apply"])                         # first correction
    once = (bank / "instances.jsonl").read_bytes()                    # bytes after it
    fx.main(["--bank", str(bank), "--apply"])                         # second run
    assert (bank / "instances.jsonl").read_bytes() == once            # nothing appended
