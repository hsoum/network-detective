"""Replay limit: how many replayed incidents may have stale observations after a failed repair, and whether the conclusions depend on them.

Complementary analysis added after the registered one; it changes no registered number. Run: python -m analysis.replay_limit --results results --out DIR
"""

from __future__ import annotations                                       # type hints may name classes defined further down
import argparse                                                          # command-line options
import json                                                              # step lines and the JSON output
import sys                                                               # exit code
from pathlib import Path                                                 # file-system paths
import numpy as np                                                       # NaN handling
import pandas as pd                                                      # tables
from analysis import stats                                               # the registered statistics, reused as they are

LABEL = ("Complementary analysis added after the registered one (not in the registered plan): exposure of replayed incidents to "
         "stale observations after a failed repair. The registered results are unchanged.")  # printed in every output
PRIMARY_TAU = "0.9"                                                      # primary threshold
COMPARISONS = [("E vs A", "E", "A"), ("E vs B", "E", "B")]               # the two comparisons asked for
FAIL_LABEL = "fail"                                                      # label of a verification that did not pass


def read_steps(path) -> list[dict]:                                      # jsonl file -> step dicts without the bulky belief
    """Read one step log; a missing file gives an empty list."""
    p = Path(path)                                                       # file
    if not p.exists():                                                   # nothing recorded
        return []                                                        # empty
    out = []                                                             # lines kept
    with p.open(encoding="utf-8") as fh:                                 # stream the file
        for line in fh:                                                  # each line
            if line.strip():                                             # skip blanks
                r = json.loads(line)                                     # one step
                r.pop("belief", None)                                    # not needed here, saves memory
                out.append(r)                                            # keep
    return out                                                           # all steps


def read_steps_dir(folder) -> list[dict]:                                # folder of <arm>.jsonl -> all steps
    """All steps of all arms in a folder."""
    out = []                                                             # steps
    for f in sorted(Path(folder).glob("*.jsonl")):                       # each arm file
        out.extend(read_steps(f))                                        # add
    return out                                                           # all steps


def _by_incident(steps) -> dict:                                         # steps -> {incident: steps in file order}
    """Group step dicts by incident, keeping their order."""
    g: dict = {}                                                         # result
    for s in steps:                                                      # each step
        g.setdefault(s["incident_id"], []).append(s)                     # append in order
    return g                                                             # grouped


def post_failure_tests(steps) -> dict:                                   # steps -> {incident: tests run after its first failed verification}
    """Number of test steps after the first failed verification; incidents without a failed verification are left out."""
    out = {}                                                             # result
    for iid, seq in _by_incident(steps).items():                         # each incident
        first = next((i for i, s in enumerate(seq) if s["kind"] == "verify" and s.get("label") == FAIL_LABEL), None)  # first failure
        if first is not None:                                            # it failed at least once
            out[iid] = sum(1 for s in seq[first + 1:] if s["kind"] == "test")  # tests after it
    return out                                                           # counts


def add_exposure(df: pd.DataFrame, post: dict) -> pd.DataFrame:          # table, post-failure test counts -> table with flags
    """Add failed (a repair failed), post_tests (tests after the first failure) and exposed (failed and at least one later test)."""
    t = df.copy()                                                        # leave the caller's frame alone
    t["tau"] = t["tau"].map(stats.tau_text)                              # text thresholds
    t["failed"] = pd.to_numeric(t["n_failed_repairs"], errors="coerce").fillna(0) > 0  # at least one failed repair
    t["post_tests"] = t["incident_id"].map(post).fillna(0).astype(int)   # tests after the first failure
    t["post_tests"] = t["post_tests"].where(t["failed"], 0)              # only meaningful when a repair failed
    t["exposed"] = t["failed"] & (t["post_tests"] > 0)                   # observations after the failure may be stale
    return t                                                             # flagged table


def _row(g: pd.DataFrame, arm: str, tau: str) -> dict:                   # incidents of one group -> exposure numbers
    """Shares and means for one (arm, tau) group of a flagged table."""
    cost = pd.to_numeric(g["cost_total_s"], errors="coerce")             # costs
    wrong = pd.to_numeric(g["n_wrong_repairs"], errors="coerce").fillna(0)  # wrong repairs
    n, nf, ne = len(g), int(g["failed"].sum()), int(g["exposed"].sum())  # counts
    nan = float("nan")                                                   # shorthand
    return {"arm": arm, "tau": tau, "n": n, "n_failed": nf, "share_failed": nf / n if n else nan,  # failed repairs
            "n_exposed": ne, "share_exposed_of_failed": ne / nf if nf else nan,  # failed and ran more tests
            "share_exposed_of_all": ne / n if n else nan,                # exposed over all incidents
            "mean_post_tests_failed": float(g.loc[g["failed"], "post_tests"].mean()) if nf else nan,  # per failed incident
            "mean_post_tests_exposed": float(g.loc[g["exposed"], "post_tests"].mean()) if ne else nan,  # per exposed incident
            "share_cost_exposed": float(cost[g["exposed"]].sum() / cost.sum()) if cost.sum() else nan,  # cost carried
            "share_cost_failed": float(cost[g["failed"]].sum() / cost.sum()) if cost.sum() else nan,  # cost carried by failed incidents
            "share_wrong_exposed": float(wrong[g["exposed"]].sum() / wrong.sum()) if wrong.sum() else nan,  # wrong repairs carried
            "share_wrong_failed": float(wrong[g["failed"]].sum() / wrong.sum()) if wrong.sum() else nan}  # by failed incidents


def exposure_summary(t: pd.DataFrame) -> pd.DataFrame:                   # flagged table -> one row per (arm, tau) plus pooled ALL rows
    """Exposure numbers per arm and threshold, and pooled over arms (arm ALL) for each threshold."""
    rows = []                                                            # result rows
    for (arm, tau), g in t.groupby(["arm", "tau"], sort=True):           # each arm and threshold
        rows.append(_row(g, str(arm), str(tau)))                         # its numbers
    for tau, g in t.groupby("tau", sort=True):                           # pooled over arms
        rows.append(_row(g, "ALL", str(tau)))                            # its numbers
    return pd.DataFrame(rows)                                            # table


def _ranking(d: pd.DataFrame) -> list[str]:                              # table at one tau -> arms from cheapest to dearest
    """Arms ordered by mean total cost."""
    m = pd.to_numeric(d["cost_total_s"], errors="coerce").groupby(d["arm"]).mean().sort_values(kind="stable")  # mean per arm
    return [str(a) for a in m.index]                                     # names in order


def _compare(d: pd.DataFrame, tau: str, n_boot: int) -> dict:            # table -> the two comparisons, registered functions
    """E vs A and E vs B (paired on seed, and clustered by instance) using the registered functions."""
    out = {}                                                             # result
    present = set(d["arm"])                                              # arms in the table
    for name, x, y in COMPARISONS:                                       # each comparison
        if x not in present or y not in present:                         # arm missing
            continue                                                     # skip
        p = stats.paired_diff(d, x, y, tau, n_boot=n_boot)               # paired on seed
        c = stats.clustered_paired_diff(d, x, y, tau, n_boot=n_boot)     # clustered on instance
        out[name] = {**p, "clustered": {k: v for k, v in c.items() if k != "instance_diffs"}}  # both, without the long list
    return out                                                           # comparisons


def exclusion_bound(t: pd.DataFrame, tau: str = PRIMARY_TAU, n_boot: int = stats.DEFAULT_N_BOOT) -> dict:  # flagged table -> conclusions with and without exposed incidents
    """Recompute the arm ranking and E-vs-A / E-vs-B at tau with every seed excluded from all arms when any arm was exposed on it."""
    tau = stats.tau_text(tau)                                            # text threshold
    d = t[t["tau"] == tau]                                               # this threshold
    seeds = set(d["seed"])                                               # all seeds
    bad = set(d.loc[d["exposed"], "seed"])                               # seeds exposed in at least one arm
    kept = d[~d["seed"].isin(bad)]                                       # the rest, in every arm
    return {"tau": tau, "n_seeds_full": len(seeds), "n_seeds_excluded": len(bad), "n_seeds_kept": len(seeds - bad),  # counts
            "excluded_seeds": sorted(int(s) for s in bad),               # which ones
            "ranking_full": _ranking(d), "ranking_kept": _ranking(kept) if len(kept) else [],  # cheapest first
            "mean_cost_full": {str(a): float(v) for a, v in pd.to_numeric(d["cost_total_s"], errors="coerce").groupby(d["arm"]).mean().items()},  # per arm
            "mean_cost_kept": {str(a): float(v) for a, v in pd.to_numeric(kept["cost_total_s"], errors="coerce").groupby(kept["arm"]).mean().items()},  # per arm
            "diffs_full": _compare(d, tau, n_boot), "diffs_kept": _compare(kept, tau, n_boot) if len(kept) else {}}  # comparisons


def _after(seq: list[dict]) -> tuple[int, list[str]]:                    # steps of one incident -> (tests after first failure, short description of what followed)
    """What the incident did after its first failed verification."""
    first = next(i for i, s in enumerate(seq) if s["kind"] == "verify" and s.get("label") == FAIL_LABEL)  # first failure
    tail = seq[first + 1:]                                               # later steps
    desc = []                                                            # text per step
    for s in tail:                                                       # each later step
        if s["kind"] == "test":                                          # a test: name and label
            desc.append(f"test:{s['name']}:{s.get('label', '')}")        # e.g. test:dig_name:ok
        elif s["kind"] in ("verify", "rollback"):                        # check result or clean-up
            desc.append(f"{s['kind']}:{s.get('label', '')}")             # e.g. verify:pass
        else:                                                            # repair
            desc.append(f"{s['kind']}:{s['name']}")                      # e.g. repair:repair_x
    return sum(1 for s in tail if s["kind"] == "test"), desc             # count and text


def live_side(live: pd.DataFrame, replay: pd.DataFrame, live_steps) -> dict:  # live table, replay table, live steps -> on-network evidence
    """Same shares for live incidents, and each live incident with a failed repair next to the replay mean of its arm and fault."""
    post = post_failure_tests(live_steps)                                # post-failure tests per live incident
    lt = add_exposure(live, post)                                        # flagged live table
    rt = add_exposure(replay, {})                                        # replay table (flags not needed here)
    groups = _by_incident(live_steps)                                    # steps per live incident
    by_arm = {}                                                          # per-arm counts
    for arm, g in lt.groupby("arm"):                                     # each arm
        by_arm[str(arm)] = {"n": len(g), "n_failed": int(g["failed"].sum()), "n_exposed": int(g["exposed"].sum())}  # counts
    items = []                                                           # failed live incidents
    for r in lt[lt["failed"]].itertuples(index=False):                   # each failed live incident
        seq = groups.get(r.incident_id, [])                              # its steps
        has_fail = any(s["kind"] == "verify" and s.get("label") == FAIL_LABEL for s in seq)  # step log shows the failure
        n_post, after = _after(seq) if has_fail else (None, [])          # what followed
        ref = rt[(rt["arm"] == r.arm) & (rt["fault_id"] == r.fault_id) & (rt["tau"] == r.tau)]  # replay incidents of this arm, fault and tau
        cost = pd.to_numeric(ref["cost_total_s"], errors="coerce")       # their costs
        fref = ref[ref["failed"]]                                        # those that also had a failed repair
        items.append({"incident_id": r.incident_id, "arm": r.arm, "fault_id": r.fault_id, "cost_total_s": float(r.cost_total_s),  # identity and cost
                      "n_tests": int(r.n_tests), "n_failed_repairs": int(r.n_failed_repairs), "n_wrong_repairs": int(r.n_wrong_repairs),  # counts
                      "restored": bool(stats._truth(r.restored)),        # final outcome
                      "post_failure_tests": n_post, "after_failure": after,  # what happened next
                      "replay_n_same_arm_fault": int(len(ref)), "replay_mean_cost_same_arm_fault": float(cost.mean()) if len(ref) else float("nan"),  # replay mean
                      "replay_n_failed_same_arm_fault": int(len(fref)),  # replay incidents with a failure, same arm and fault
                      "replay_mean_cost_failed_same_arm_fault": float(pd.to_numeric(fref["cost_total_s"], errors="coerce").mean()) if len(fref) else float("nan")})  # their mean
    return {"n_live": len(lt), "n_failed": int(lt["failed"].sum()), "n_exposed": int(lt["exposed"].sum()),  # totals
            "share_failed": float(lt["failed"].mean()) if len(lt) else float("nan"), "by_arm": by_arm, "incidents": items}  # shares and list


def _clean(x):                                                           # nested value -> JSON-safe value
    """NaN to None, numpy numbers to Python numbers."""
    if isinstance(x, dict):                                              # mapping
        return {str(k): _clean(v) for k, v in x.items()}                 # recurse
    if isinstance(x, (list, tuple)):                                     # sequence
        return [_clean(v) for v in x]                                    # recurse
    if isinstance(x, (np.floating, float)):                              # decimal
        return None if np.isnan(x) else float(x)                         # NaN is not JSON
    if isinstance(x, np.integer):                                        # whole number
        return int(x)                                                    # plain int
    if isinstance(x, np.bool_):                                          # flag
        return bool(x)                                                   # plain bool
    return x                                                             # unchanged


def main(argv=None) -> int:                                              # command line -> exit code
    """Read results, write replay_limit.json and replay_limit_table.csv into --out (never into results)."""
    ap = argparse.ArgumentParser(description="Exposure of replayed incidents to stale observations after a failed repair")  # parser
    ap.add_argument("--results", default="results", help="results folder (read only)")  # input
    ap.add_argument("--out", required=True, help="folder for the outputs")  # output
    ap.add_argument("--tau", default=PRIMARY_TAU, help="primary threshold for the bound")  # threshold
    ap.add_argument("--n-boot", type=int, default=stats.DEFAULT_N_BOOT)  # resamples
    a = ap.parse_args(argv)                                              # options
    res, out = Path(a.results), Path(a.out)                              # folders
    replay = pd.read_csv(res / "incidents_replay.csv")                   # replay incidents
    post = post_failure_tests(read_steps_dir(res / "raw" / "steps" / "replay"))  # post-failure tests, replay
    t = add_exposure(replay, post)                                       # flagged
    summary = exposure_summary(t)                                        # per arm and tau
    live_path = res / "incidents_live.csv"                               # live incidents
    live = live_side(pd.read_csv(live_path), replay, read_steps_dir(res / "raw" / "steps" / "live")) if live_path.exists() else None  # live part
    missing = [i for i in t.loc[t["failed"], "incident_id"] if i not in post]  # failed incidents whose step log shows no failed verification
    doc = {"label": LABEL, "primary_tau": stats.tau_text(a.tau), "n_replay_incidents": len(t),  # header
           "failed_without_failed_verify_step": len(missing),            # consistency of csv and steps
           "summary": summary.to_dict("records"), "exclusion_bound": exclusion_bound(t, a.tau, a.n_boot), "live": live}  # content
    out.mkdir(parents=True, exist_ok=True)                               # create the folder
    (out / "replay_limit.json").write_text(json.dumps(_clean(doc), indent=2) + "\n", encoding="utf-8")  # the JSON
    table = summary.copy()                                               # small table
    table.insert(0, "label", LABEL)                                      # label on every row
    table.to_csv(out / "replay_limit_table.csv", index=False)            # the CSV
    return 0                                                             # success


if __name__ == "__main__":                                               # run as a script or with -m
    sys.exit(main())                                                     # exit code
