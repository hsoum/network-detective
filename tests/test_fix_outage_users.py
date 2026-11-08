"""Offline tests of experiments/fix_outage_users.py: incident tables follow the corrected user count of the bank."""

import json                                                                  # bank lines
import pandas as pd                                                          # incident tables
from experiments import fix_outage_users as fx                               # the script under test


def _bank(tmp_path, users):                                                  # tmp folder, {instance: users} -> bank folder
    bank = tmp_path / "bank"                                                 # folder of the bank
    bank.mkdir()                                                             # create it
    lines = [json.dumps({"instance_id": i, "n_users": n, "visible": True}) for i, n in users.items()]  # one line per instance
    (bank / "instances.jsonl").write_text("\n".join(lines) + "\n")           # the instance file
    return bank                                                              # where it is


def _table(tmp_path):                                                        # tmp folder -> incident table with one stale row
    rows = [{"incident_id": "x1", "instance_id": "a", "n_users": 0, "t_restore_s": 50.0, "cost_outage_s": 0.0, "cost_total_s": 80.0},   # stale: the bank says 1 user
            {"incident_id": "x2", "instance_id": "b", "n_users": 2, "t_restore_s": 10.0, "cost_outage_s": 20.0, "cost_total_s": 45.0}]  # already consistent
    path = tmp_path / "incidents_replay.csv"                                 # the table file
    pd.DataFrame(rows).to_csv(path, index=False)                             # write it
    return path                                                              # where it is


def test_dry_run_reports_and_changes_nothing(tmp_path):                      # default mode
    bank, path = _bank(tmp_path, {"a": 1, "b": 2}), _table(tmp_path)         # bank corrected, table stale
    before = path.read_text()                                                # file content
    assert fx.main(["--bank", str(bank), str(path)]) == 0                    # dry run
    assert path.read_text() == before                                        # untouched


def test_apply_recomputes_outage_and_total_of_stale_rows_only(tmp_path):     # the correction itself
    bank, path = _bank(tmp_path, {"a": 1, "b": 2}), _table(tmp_path)         # bank corrected, table stale
    assert fx.main(["--bank", str(bank), "--apply", str(path)]) == 0         # write
    got = pd.read_csv(path).set_index("incident_id")                         # read back
    assert got.loc["x1", "n_users"] == 1 and got.loc["x1", "cost_outage_s"] == 50.0 and got.loc["x1", "cost_total_s"] == 130.0  # omega 1 x 1 user x 50 s added
    assert got.loc["x2", "cost_outage_s"] == 20.0 and got.loc["x2", "cost_total_s"] == 45.0                                    # the consistent row is unchanged


def test_second_apply_changes_nothing(tmp_path):                             # idempotence
    bank, path = _bank(tmp_path, {"a": 1, "b": 2}), _table(tmp_path)         # bank corrected, table stale
    fx.main(["--bank", str(bank), "--apply", str(path)])                     # first write
    once = path.read_text()                                                  # content after it
    fx.main(["--bank", str(bank), "--apply", str(path)])                     # second write
    assert path.read_text() == once and fx.stale_rows(pd.read_csv(path), fx.bank_users(bank)).sum() == 0  # same bytes, nothing stale
