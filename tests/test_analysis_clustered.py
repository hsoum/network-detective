"""Tests of the instance-clustered complementary analysis (resampling bank instances, not replays)."""

from __future__ import annotations                                       # type hints may name classes defined further down
import json                                                              # summary.json
import numpy as np                                                       # synthetic draws
import pandas as pd                                                      # tables
import pytest                                                            # test runner
from analysis import stats                                               # module under test
from analysis.__main__ import main                                       # command-line entry point

N_INST, N_REP = 6, 5                                                     # instances and replays per instance


def make_df(shift=-10.0, seed=0):                                        # synthetic table: arms A and E, one tau
    """Rows with instance_id; E is cheaper than A by `shift` plus noise, instances differ in level."""
    rng = np.random.default_rng(seed)                                    # fixed draws
    rows = []                                                            # all rows
    for arm, off in (("A", 0.0), ("E", shift)):                          # two arms
        for i in range(N_INST):                                          # each instance
            for r in range(N_REP):                                       # each replay
                rows.append({"incident_id": f"{arm}-{i}-{r}", "arm": arm, "tau": "0.9", "seed": 1000 * i + r, "fault_id": "f",  # identity
                             "instance_id": f"inst{i}", "cost_total_s": 100.0 + 20 * i + off + rng.normal(0, 3)})  # cost
    return pd.DataFrame(rows)                                            # the table


def test_cluster_diff_resamples_instances_not_replays():                 # 6 clusters, so the interval is built from 6 means
    df = make_df()                                                       # data
    res = stats.clustered_paired_diff(df, "E", "A", "0.9", n_boot=2000)  # clustered paired difference
    assert res["n_instances"] == N_INST                                  # six clusters
    assert res["mean_diff"] == pytest.approx(-10.0, abs=3.0)             # near the true shift
    assert res["n_favour_x"] + res["n_favour_y"] + res["n_ties"] == N_INST  # sign counts cover every instance
    assert res["n_favour_x"] == N_INST                                   # E cheaper everywhere
    assert len(res["instance_diffs"]) == N_INST                          # per-instance differences kept


def test_cluster_interval_is_wider_than_replay_interval_when_instances_vary():  # instance effect on the difference
    rng = np.random.default_rng(1)                                       # draws
    df = make_df(shift=0.0)                                              # no mean effect
    effect = {f"inst{i}": rng.normal(0, 15) for i in range(N_INST)}      # instance-specific effect for E
    df.loc[df["arm"] == "E", "cost_total_s"] += df.loc[df["arm"] == "E", "instance_id"].map(effect)  # shared across replays
    rep = stats.paired_diff(df, "E", "A", "0.9", n_boot=2000)            # replay-level interval
    clu = stats.clustered_paired_diff(df, "E", "A", "0.9", n_boot=2000)  # clustered interval
    assert (clu["hi"] - clu["lo"]) > (rep["hi"] - rep["lo"])             # clustering widens it


def test_cluster_wilcoxon_uses_instance_means():                         # the test has 6 pairs, not 30
    df = make_df()                                                       # data
    res = stats.clustered_paired_diff(df, "E", "A", "0.9", n_boot=200)   # result
    expected = float(stats.sp_stats.wilcoxon(np.array(res["instance_diffs"])).pvalue)  # test on the six values
    assert res["wilcoxon_p"] == pytest.approx(expected)                  # same number
    assert res["wilcoxon_p"] >= 2 / 2 ** N_INST - 1e-12                  # smallest possible p with six pairs


def test_cluster_arm_mean_interval():                                    # clustered interval of one arm
    df = make_df()                                                       # data
    res = stats.clustered_arm_mean(df, "A", "0.9", n_boot=1000)          # arm summary
    assert res["n_instances"] == N_INST and res["n"] == N_INST * N_REP   # counts
    assert res["lo"] <= res["cost_mean"] <= res["hi"]                    # point inside interval


def test_cluster_missing_instance_column_or_arm():                       # degrade, never crash
    df = make_df().drop(columns=["instance_id"])                         # no instance column
    assert stats.clustered_paired_diff(df, "E", "A", "0.9")["n_instances"] == 0  # nothing to cluster
    assert stats.clustered_paired_diff(make_df(), "E", "Zed", "0.9")["n_instances"] == 0  # unknown arm


def test_cluster_block_in_summary_and_registered_numbers_unchanged(tmp_path):  # CLI adds blocks, changes nothing else
    df = make_df()                                                       # data
    for c in stats.COMPONENTS:                                           # the summary needs every cost term
        df[c] = 1.0                                                      # constant
    df["n_repairs"], df["n_wrong_repairs"], df["n_tests"], df["t_restore_s"] = 1, 0, 2, 5.0  # counts and time
    df["first_repair_correct"], df["escalated"], df["restored"] = True, False, True  # flags
    df = pd.concat([df, df.assign(tau="0.7")], ignore_index=True)        # two thresholds
    res = tmp_path / "res"                                               # input folder
    res.mkdir()                                                          # make it
    df.to_csv(res / "incidents_replay.csv", index=False)                 # write
    assert main(["--results", str(res), "--out", str(tmp_path / "out"), "--n-boot", "200"]) == 0  # run
    s = json.loads((tmp_path / "out" / "summary.json").read_text())      # summary
    c = s["clustered"]                                                   # new block
    assert "complementary" in c["label"].lower() and c["n_instances"] == N_INST  # labelled
    assert [x["name"] for x in c["planned_comparisons"]] == ["E vs A"]   # planned ones present
    assert c["planned_comparisons"][0]["n_instances"] == N_INST          # clustered
    assert (tmp_path / "out" / "tables" / "clustered_comparisons.csv").is_file()  # table
    assert (tmp_path / "out" / "tables" / "clustered_arm_summary.csv").is_file()  # table
    assert "dependent" in s["hypotheses"]["H3"]["dependence_note"]       # H3 note
    assert "n_independent_arms" in s["hypotheses"]["H3"]                 # count of arms
    registered = {k: s[k] for k in ("arm_summary", "planned_comparisons")}  # registered numbers
    again = tmp_path / "out2"                                            # second run
    assert main(["--results", str(res), "--out", str(again), "--n-boot", "200"]) == 0  # rerun
    s2 = json.loads((again / "summary.json").read_text())                # its summary
    assert {k: s2[k] for k in registered} == registered                  # deterministic


def test_differences_below_the_timing_noise_are_ties_not_wins():                # two arms that act alike differ only by CPU-time noise
    rows = []                                                                    # incident rows
    noise = [3e-5, -2e-5, 5e-5, -4e-5, 1e-5, -6e-5]                              # microsecond-scale differences of the measured agent time
    for i, eps in enumerate(noise):                                              # six instances where both arms do the same thing
        rows.append({"arm": "E", "tau": "0.9", "seed": i, "instance_id": f"same{i}", "cost_total_s": 50.0 + eps})  # arm E
        rows.append({"arm": "B", "tau": "0.9", "seed": i, "instance_id": f"same{i}", "cost_total_s": 50.0})        # arm B
    for i in range(2):                                                           # two instances where E is really cheaper
        rows.append({"arm": "E", "tau": "0.9", "seed": 10 + i, "instance_id": f"diff{i}", "cost_total_s": 40.0})   # arm E
        rows.append({"arm": "B", "tau": "0.9", "seed": 10 + i, "instance_id": f"diff{i}", "cost_total_s": 90.0})   # arm B
    got = stats.clustered_paired_diff(pd.DataFrame(rows), "E", "B", "0.9", n_boot=200)  # clustered comparison
    assert (got["n_favour_x"], got["n_favour_y"], got["n_ties"]) == (2, 0, 6)    # noise decides nothing
    assert got["tie_tolerance_s"] == stats.TIE_TOLERANCE_S                       # the tolerance is stated in the output
