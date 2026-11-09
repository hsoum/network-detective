"""Tests of the replay-limit exposure analysis (complementary analysis: stale observations after a failed repair)."""

from __future__ import annotations                                       # type hints may name classes defined further down
import json                                                              # step lines and the JSON output
from pathlib import Path                                                 # file-system paths
import pandas as pd                                                      # tables
from analysis import replay_limit as rl                                  # module under test

ARMS = ["A", "B", "E"]                                                   # three arms are enough
BASE = {"A": 300.0, "B": 250.0, "E": 150.0}                              # mean cost per arm


def make_df(mode="replay", n=10):                                        # synthetic incident table, seeds shared by the arms
    """n seeds per arm at tau 0.9; seed 3 has a failed repair in every arm, seed 4 only in arm B; seed 3 is costly."""
    rows = []                                                            # all rows
    for arm in ARMS:                                                     # each arm
        for s in range(n):                                               # each seed
            failed = 1 if (s == 3 or (s == 4 and arm == "B")) else 0     # failed repairs of this incident
            cost = BASE[arm] + 10.0 * s + (1000.0 if s == 3 else 0.0)    # seed 3 is expensive
            rows.append({"incident_id": f"{mode}-{arm}-0.9-f{s % 2}-{s}", "arm": arm, "tau": 0.9, "mode": mode, "seed": s,  # identity
                         "fault_id": f"f{s % 2}", "instance_id": f"i{s}", "cost_total_s": cost, "n_failed_repairs": failed,  # cost and safety
                         "n_wrong_repairs": failed, "n_tests": 3, "restored": True})  # outcome
    return pd.DataFrame(rows)                                            # table


def step(iid, kind, label="", name="x"):                                 # one step line
    return {"incident_id": iid, "step": 0, "kind": kind, "name": name, "label": label, "cost_s": 1.0}  # minimal record


def test_post_failure_tests_counts_tests_after_first_failed_verify():    # the core counting rule
    steps = [step("a", "ticket"), step("a", "test"), step("a", "repair"), step("a", "verify", "fail"),  # one test before, failure
             step("a", "test"), step("a", "test"), step("a", "repair"), step("a", "verify", "pass"),     # two after
             step("b", "test"), step("b", "repair"), step("b", "verify", "pass"),                         # never failed
             step("c", "repair"), step("c", "verify", "fail"), step("c", "repair"), step("c", "verify", "pass")]  # failed, no later test
    out = rl.post_failure_tests(steps)                                   # counts
    assert out["a"] == 2                                                 # two tests after the failure
    assert out["c"] == 0                                                 # failed but nothing after
    assert "b" not in out                                                # no failure, no entry


def test_post_failure_tests_ignores_later_failures_and_tests_before():   # only tests after the FIRST failure count, each once
    steps = [step("a", "verify", "fail"), step("a", "test"), step("a", "verify", "fail"), step("a", "test")]  # two failures
    assert rl.post_failure_tests(steps)["a"] == 2                        # both later tests counted once


def test_exposure_flags():                                               # failed, exposed columns
    df = make_df()                                                       # table
    post = {"replay-A-0.9-f1-3": 2, "replay-B-0.9-f1-3": 0, "replay-E-0.9-f1-3": 1, "replay-B-0.9-f0-4": 3}  # post-failure tests
    t = rl.add_exposure(df, post)                                        # flagged table
    assert t["failed"].sum() == 4                                        # four failed incidents
    assert t["exposed"].sum() == 3                                       # B seed 3 failed but ran no later test
    assert t.loc[t.seed == 0, "exposed"].sum() == 0                      # healthy incidents never exposed


def test_exposure_summary_shares():                                      # numbers per arm
    df = make_df()                                                       # table
    post = {"replay-A-0.9-f1-3": 2, "replay-B-0.9-f1-3": 0, "replay-E-0.9-f1-3": 1, "replay-B-0.9-f0-4": 3}  # post-failure tests
    s = rl.exposure_summary(rl.add_exposure(df, post))                   # summary
    a = s[(s.arm == "A") & (s.tau == "0.9")].iloc[0]                     # arm A
    assert a["n"] == 10 and a["n_failed"] == 1 and a["share_failed"] == 0.1  # one in ten
    assert a["n_exposed"] == 1 and a["share_exposed_of_failed"] == 1.0   # its only failed incident is exposed
    assert a["mean_post_tests_failed"] == 2.0                            # two post-failure tests
    assert abs(a["share_cost_exposed"] - 1330.0 / 4450.0) < 1e-9  # exposed cost over total cost
    assert a["share_wrong_exposed"] == 1.0                               # all wrong repairs come from exposed incidents
    b = s[(s.arm == "B") & (s.tau == "0.9")].iloc[0]                     # arm B
    assert b["n_failed"] == 2 and b["n_exposed"] == 1 and b["share_exposed_of_failed"] == 0.5  # one of two exposed
    assert b["mean_post_tests_failed"] == 1.5                            # (0 + 3) / 2
    allrow = s[(s.arm == "ALL") & (s.tau == "0.9")].iloc[0]              # pooled row
    assert allrow["n"] == 30 and allrow["n_exposed"] == 3                # pooled counts


def test_exclusion_drops_seed_from_all_arms():                           # paired exclusion
    df = make_df()                                                       # table
    post = {"replay-A-0.9-f1-3": 2, "replay-B-0.9-f1-3": 0, "replay-E-0.9-f1-3": 1, "replay-B-0.9-f0-4": 3}  # exposed: seed 3 (A,E), seed 4 (B)
    t = rl.add_exposure(df, post)                                        # flagged
    out = rl.exclusion_bound(t, "0.9", n_boot=200)                       # bound
    assert out["n_seeds_full"] == 10 and out["n_seeds_excluded"] == 2 and out["n_seeds_kept"] == 8  # seeds 3 and 4 go
    assert out["ranking_full"][0] == "E" and out["ranking_kept"][0] == "E"  # E cheapest in both
    assert out["ranking_full"] == ["E", "B", "A"] and out["ranking_kept"] == ["E", "B", "A"]  # ordering by mean cost
    full, kept = out["diffs_full"]["E vs A"], out["diffs_kept"]["E vs A"]  # comparisons
    assert abs(full["mean_diff"] - (-150.0)) < 1e-9 and abs(kept["mean_diff"] - (-150.0)) < 1e-9  # constant gap by construction
    assert kept["n_pairs"] == 8                                          # eight paired seeds remain


def test_exclusion_without_exposure_changes_nothing():                   # empty exclusion
    t = rl.add_exposure(make_df(), {})                                   # nobody exposed
    out = rl.exclusion_bound(t, "0.9", n_boot=100)                       # bound
    assert out["n_seeds_excluded"] == 0                                  # nothing dropped
    assert out["diffs_full"]["E vs B"]["mean_diff"] == out["diffs_kept"]["E vs B"]["mean_diff"]  # identical


def test_live_side_lists_failed_incidents_with_replay_reference():       # live evidence next to replay means
    rep = make_df("replay")                                              # replay table
    live = make_df("live", n=3)                                          # live table: seed 3 absent, so make a failure by hand
    live.loc[(live.arm == "A") & (live.seed == 1), "n_failed_repairs"] = 1  # one live failure
    live["repair_log"] = "[]"                                            # column the real table has
    steps = [step("live-A-0.9-f1-1", "test"), step("live-A-0.9-f1-1", "repair", name="repair_f1"), step("live-A-0.9-f1-1", "verify", "fail"),  # failure
             step("live-A-0.9-f1-1", "test", "ok", "dig_name"), step("live-A-0.9-f1-1", "repair", name="repair_f1"), step("live-A-0.9-f1-1", "verify", "pass")]  # after
    out = rl.live_side(live, rep, steps)                                 # live section
    assert out["n_live"] == 9 and out["n_failed"] == 1                   # honest small count
    row = out["incidents"][0]                                            # the one failed incident
    assert row["arm"] == "A" and row["fault_id"] == "f1" and row["post_failure_tests"] == 1  # identity and counts
    assert row["after_failure"] == ["test:dig_name:ok", "repair:repair_f1", "verify:pass"]  # what happened next
    assert row["replay_mean_cost_same_arm_fault"] > 0 and row["replay_n_same_arm_fault"] > 0  # reference exists
    assert out["by_arm"]["A"]["n_failed"] == 1                           # per-arm count


def test_main_writes_labelled_json_and_csv(tmp_path):                    # command line
    res = tmp_path / "results"                                           # fake results folder
    (res / "raw" / "steps" / "replay").mkdir(parents=True)               # step folders
    (res / "raw" / "steps" / "live").mkdir(parents=True)                 # step folders
    rep = make_df("replay")                                              # replay table
    rep["repair_log"] = "[]"                                             # column
    rep.to_csv(res / "incidents_replay.csv", index=False)                # replay incidents
    live = make_df("live", n=3)                                          # live table
    live["repair_log"] = "[]"                                            # column
    live.to_csv(res / "incidents_live.csv", index=False)                 # live incidents
    for arm in ARMS:                                                     # one step file per arm
        lines = [step(f"replay-{arm}-0.9-f1-3", "verify", "fail"), step(f"replay-{arm}-0.9-f1-3", "test")]  # seed 3 fails then tests
        (res / "raw" / "steps" / "replay" / f"{arm}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")  # replay
        (res / "raw" / "steps" / "live" / f"{arm}.jsonl").write_text("", encoding="utf-8")  # empty live steps
    out = tmp_path / "out"                                               # output folder
    assert rl.main(["--results", str(res), "--out", str(out), "--n-boot", "100"]) == 0  # success
    j = json.loads((out / "replay_limit.json").read_text(encoding="utf-8"))  # JSON
    assert "complementary" in j["label"].lower() and "registered" in j["label"]  # labelled
    assert j["exclusion_bound"]["n_seeds_excluded"] == 1                 # seed 3 excluded
    t = pd.read_csv(out / "replay_limit_table.csv")                      # table
    assert "label" in t.columns and t["label"].str.lower().str.contains("complementary").all()  # labelled rows
    assert not list(res.rglob("replay_limit*"))                          # nothing written into results
