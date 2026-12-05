"""Pure statistics on incident tables: bootstrap intervals, paired differences, Holm, summaries, calibration, replay vs live (DESIGN 9.1-9.2, 8)."""

from __future__ import annotations                                       # type hints may name classes defined further down
import numpy as np                                                       # arrays and seeded draws
import pandas as pd                                                      # data frames
from scipy import stats as sp_stats                                      # Wilcoxon signed-rank test
from contracts import MUST_FAULTS                                        # fault order of belief vectors

DEFAULT_SEED = 20261014                                                  # frozen bootstrap seed (DESIGN 9.2)
DEFAULT_N_BOOT = 10000                                                   # frozen number of bootstrap resamples
COMPONENTS = ["cost_tests_s", "cost_repairs_s", "cost_damage_s", "cost_agent_s", "cost_escalation_s", "cost_outage_s"]  # the six cost terms
METRIC_COLUMNS = (["n", "cost_mean", "cost_lo", "cost_hi"] + COMPONENTS + ["tests_mean", "repairs_mean", "wrong_per_100_repairs",  # columns of every summary
                  "first_repair_correct_rate", "escalation_rate", "restored_rate", "t_restore_mean"])  # rates and time
PLANNED = [("E vs A", "E", "A"), ("E vs B", "E", "B"), ("E vs Ex3", "E", "Ex3"), ("E vs Ex0.5", "E", "Ex0.5")]  # DESIGN 9.2 list, in order


def tau_text(tau) -> str:                                                # 0.9 or "0.9" or "0.90" -> "0.9"
    """Threshold as text, so a CSV column read as float and a text argument compare equal."""
    try:                                                                 # numbers and numeric text
        return str(float(tau))                                           # canonical spelling
    except (TypeError, ValueError):                                      # "schedule"
        return str(tau)                                                  # unchanged


def _with_tau(df: pd.DataFrame) -> pd.DataFrame:                         # frame -> copy whose tau column is text
    """Copy of df with the tau column normalised by tau_text."""
    out = df.copy()                                                      # leave the caller's frame alone
    out["tau"] = out["tau"].map(tau_text)                                # text thresholds
    return out                                                           # normalised copy


def _truth(value) -> bool:                                               # True/False/"True"/1/NaN -> bool
    """Read a flag that may have come through a CSV as text or as a missing value."""
    return str(value).strip().lower() in ("true", "1", "1.0")            # anything else, NaN included, is False


def _num(series: pd.Series) -> pd.Series:                                # column -> numbers, missing as NaN
    """Column as floats."""
    return pd.to_numeric(series, errors="coerce")                        # text that is not a number becomes NaN


def bootstrap_mean_ci(values, n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED, level: float = 0.95) -> tuple[float, float, float]:  # sample -> (mean, lo, hi)
    """Mean and percentile bootstrap interval; NaN entries are dropped, an empty sample gives three NaN."""
    v = np.asarray(values, dtype=float).ravel()                          # plain array
    v = v[~np.isnan(v)]                                                  # drop missing values
    if v.size == 0:                                                      # nothing to average
        return (float("nan"), float("nan"), float("nan"))                # undefined
    rng = np.random.default_rng(seed)                                    # seeded generator
    idx = rng.integers(0, v.size, size=(n_boot, v.size))                 # n_boot resamples of the indices
    means = v[idx].mean(axis=1)                                          # mean of each resample
    alpha = (1.0 - level) / 2.0                                          # mass in each tail
    lo, hi = np.percentile(means, [100 * alpha, 100 * (1 - alpha)])      # percentile interval
    return (float(v.mean()), float(lo), float(hi))                       # point estimate and interval


def paired_diff(df: pd.DataFrame, arm_x: str, arm_y: str, tau, metric: str = "cost_total_s",  # table, two arms, threshold, column
                n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED) -> dict:  # -> summary of x minus y
    """Mean of (x minus y) over incidents paired on seed, with bootstrap interval and Wilcoxon p; unpaired seeds are dropped and counted."""
    d = _with_tau(df)                                                    # text thresholds
    d = d[d["tau"] == tau_text(tau)]                                     # only this threshold
    x = d[d["arm"] == arm_x].groupby("seed")[metric].mean()              # arm x by seed
    y = d[d["arm"] == arm_y].groupby("seed")[metric].mean()              # arm y by seed
    common = sorted(set(x.index) & set(y.index))                         # seeds present in both
    n_dropped = len(set(x.index) ^ set(y.index))                         # seeds in only one arm
    nan = float("nan")                                                   # shorthand
    if not common:                                                       # nothing paired
        return {"mean_diff": nan, "lo": nan, "hi": nan, "n_pairs": 0, "n_dropped": n_dropped, "wilcoxon_p": nan}  # empty result
    diff = (x.loc[common] - y.loc[common]).to_numpy(dtype=float)         # x minus y per seed
    mean, lo, hi = bootstrap_mean_ci(diff, n_boot, seed)                 # interval of the mean difference
    clean = diff[~np.isnan(diff)]                                        # differences that exist
    if clean.size == 0:                                                  # all missing
        p = nan                                                          # undefined
    elif np.all(clean == 0):                                             # identical arms: scipy cannot test this
        p = 1.0                                                          # no evidence of a difference
    else:                                                                # the usual case
        try:                                                             # the test may refuse very small samples
            p = float(sp_stats.wilcoxon(clean).pvalue)                   # two-sided signed-rank p-value
        except ValueError:                                               # not testable
            p = nan                                                      # undefined
    return {"mean_diff": mean, "lo": lo, "hi": hi, "n_pairs": len(common), "n_dropped": n_dropped, "wilcoxon_p": p}  # the result


def _per_instance(df: pd.DataFrame, arm: str, tau, metric: str) -> pd.Series:  # table, arm, threshold -> mean metric per bank instance
    """Mean of the metric over the replays of each bank instance for one arm and threshold."""
    d = _with_tau(df)                                                    # text thresholds
    d = d[(d["tau"] == tau_text(tau)) & (d["arm"] == arm)]               # this point only
    return _num(d[metric]).groupby(d["instance_id"]).mean()              # one mean per instance


def clustered_arm_mean(df: pd.DataFrame, arm: str, tau, metric: str = "cost_total_s",  # table, arm, threshold, column
                       n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED) -> dict:  # -> cluster bootstrap of the arm mean
    """Mean cost with an interval from resampling whole bank instances (all replays of a drawn instance go together)."""
    nan = float("nan")                                                   # shorthand
    if "instance_id" not in df.columns:                                  # no cluster information
        return {"n": 0, "n_instances": 0, "cost_mean": nan, "lo": nan, "hi": nan}  # nothing to cluster
    d = _with_tau(df)                                                    # text thresholds
    d = d[(d["tau"] == tau_text(tau)) & (d["arm"] == arm)]               # this point only
    means = _per_instance(df, arm, tau, metric)                          # one mean per instance
    _, lo, hi = bootstrap_mean_ci(means.to_numpy(dtype=float), n_boot, seed)  # resample instances, same seed convention
    return {"n": len(d), "n_instances": int(means.notna().sum()), "cost_mean": float(_num(d[metric]).mean()), "lo": lo, "hi": hi}  # replay-pooled mean, clustered interval


TIE_TOLERANCE_S = 0.05                                                   # a per-instance mean difference below this is measured agent CPU time noise, counted as a tie


def clustered_paired_diff(df: pd.DataFrame, arm_x: str, arm_y: str, tau, metric: str = "cost_total_s",  # table, two arms, threshold, column
                          n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED) -> dict:  # -> clustered summary of x minus y
    """Mean of per-instance mean differences (x minus y, paired on seed inside each instance) with a cluster bootstrap, sign count and Wilcoxon p on the instance means."""
    nan = float("nan")                                                   # shorthand
    empty = {"mean_diff": nan, "lo": nan, "hi": nan, "n_instances": 0, "n_favour_x": 0, "n_favour_y": 0, "n_ties": 0, "wilcoxon_p": nan, "instance_diffs": []}  # nothing to report
    if "instance_id" not in df.columns:                                  # no cluster information
        return empty                                                     # cannot cluster
    d = _with_tau(df)                                                    # text thresholds
    d = d[d["tau"] == tau_text(tau)].assign(_v=lambda t: _num(t[metric]))  # only this threshold, numeric metric
    x = d[d["arm"] == arm_x].groupby("seed")["_v"].mean()                # arm x by seed
    y = d[d["arm"] == arm_y].groupby("seed")["_v"].mean()                # arm y by seed
    common = sorted(set(x.index) & set(y.index))                         # seeds present in both
    if not common:                                                       # nothing paired
        return empty                                                     # nothing to report
    inst = d.drop_duplicates("seed").set_index("seed")["instance_id"]    # instance of each seed
    diff = pd.Series((x.loc[common] - y.loc[common]).to_numpy(dtype=float), index=common)  # x minus y per seed
    per = diff.groupby(inst.loc[common].to_numpy()).mean().dropna()      # mean difference of each instance
    arr = per.to_numpy(dtype=float)                                      # one value per instance
    if arr.size == 0:                                                    # all missing
        return empty                                                     # nothing to report
    mean, lo, hi = bootstrap_mean_ci(arr, n_boot, seed)                  # resample instances
    signed = np.where(np.abs(arr) < TIE_TOLERANCE_S, 0.0, arr)           # differences inside the timing noise decide nothing
    if np.all(signed == 0):                                              # identical arms: scipy cannot test this
        p = 1.0                                                          # no evidence of a difference
    else:                                                                # the usual case
        try:                                                             # the test may refuse very small samples
            p = float(sp_stats.wilcoxon(signed).pvalue)                  # two-sided signed-rank p-value on instance means, ties dropped
        except ValueError:                                               # not testable
            p = nan                                                      # undefined
    return {"mean_diff": mean, "lo": lo, "hi": hi, "n_instances": int(arr.size), "n_favour_x": int((signed < 0).sum()), "n_favour_y": int((signed > 0).sum()),  # sign counts: x favoured when it is cheaper
            "n_ties": int((signed == 0).sum()), "tie_tolerance_s": TIE_TOLERANCE_S, "wilcoxon_p": p, "instance_diffs": [float(v) for v in arr]}  # ties and the per-instance values


def clustered_planned(df: pd.DataFrame, tau, n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED) -> list[dict]:  # table, threshold -> clustered comparisons
    """The same comparisons as planned_comparisons, resampling instances, with Holm-adjusted Wilcoxon p-values."""
    if len(df) == 0:                                                     # nothing to compare
        return []                                                        # empty list
    d = _with_tau(df)                                                    # text thresholds
    present = set(d[d["tau"] == tau_text(tau)]["arm"])                   # arms that have rows at this tau
    out = []                                                             # reported comparisons
    for name, ax, ay in PLANNED + [("D vs C", "D", "C")]:                # same candidate list as the registered analysis
        if ax in present and ay in present:                              # both arms exist
            out.append({"name": name, "arm_x": ax, "arm_y": ay, **clustered_paired_diff(df, ax, ay, tau, n_boot=n_boot, seed=seed)})  # clustered statistics
    adjusted = holm({c["name"]: c["wilcoxon_p"] for c in out})           # Holm over the reported family
    for c in out:                                                        # attach adjusted values
        c["p_holm"] = adjusted[c["name"]]                                # adjusted p
    return out                                                           # the list


def holm(pvalues: dict) -> dict:                                         # {name: p} -> {name: adjusted p}
    """Holm step-down adjustment; NaN p-values are kept as NaN and not counted."""
    valid = {k: p for k, p in pvalues.items() if not np.isnan(p)}        # testable hypotheses
    m = len(valid)                                                       # size of the family
    out = {k: float("nan") for k in pvalues}                             # NaN stays NaN
    running = 0.0                                                        # largest adjusted value so far
    for rank, name in enumerate(sorted(valid, key=lambda k: valid[k])):  # smallest p first
        adjusted = min(1.0, (m - rank) * valid[name])                    # multiply by the number still untested
        running = max(running, adjusted)                                 # never decrease along the order
        out[name] = running                                              # store
    return out                                                           # adjusted values


def planned_comparisons(df: pd.DataFrame, tau, n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED) -> list[dict]:  # table, threshold -> list of comparisons
    """The DESIGN 9.2 comparisons at one tau (D vs C only when both arms exist), with Holm-adjusted p-values."""
    if len(df) == 0:                                                     # nothing to compare
        return []                                                        # empty list
    d = _with_tau(df)                                                    # text thresholds
    present = set(d[d["tau"] == tau_text(tau)]["arm"])                   # arms that have rows at this tau
    wanted = PLANNED + [("D vs C", "D", "C")]                            # candidate list
    out = []                                                             # reported comparisons
    for name, ax, ay in wanted:                                          # each candidate
        if ax in present and ay in present:                              # both arms exist
            res = paired_diff(df, ax, ay, tau, n_boot=n_boot, seed=seed)  # paired statistics
            out.append({"name": name, "arm_x": ax, "arm_y": ay, **res})  # keep with its name
    adjusted = holm({c["name"]: c["wilcoxon_p"] for c in out})           # Holm over the reported family
    for c in out:                                                        # attach adjusted values
        c["p_holm"] = adjusted[c["name"]]                                # adjusted p
    return out                                                           # the list


def _summary_row(g: pd.DataFrame, n_boot: int, seed: int) -> dict:       # incidents of one group -> metrics
    """All summary metrics of one group of incidents."""
    mean, lo, hi = bootstrap_mean_ci(_num(g["cost_total_s"]), n_boot, seed)  # cost with interval
    row = {"n": len(g), "cost_mean": mean, "cost_lo": lo, "cost_hi": hi}  # first block
    for c in COMPONENTS:                                                 # each cost term
        row[c] = float(_num(g[c]).mean())                                # its mean
    n_rep = _num(g["n_repairs"]).fillna(0)                               # repairs per incident
    row["tests_mean"] = float(_num(g["n_tests"]).mean())                 # mean number of tests
    row["repairs_mean"] = float(n_rep.mean())                            # mean number of repairs
    total = float(n_rep.sum())                                           # all repairs of the group
    wrong = float(_num(g["n_wrong_repairs"]).fillna(0).sum())            # all wrong repairs
    row["wrong_per_100_repairs"] = wrong / total * 100.0 if total > 0 else float("nan")  # per 100 repairs, not per incident
    first = g.loc[n_rep > 0, "first_repair_correct"]                     # incidents that repaired
    first = first[first.notna()]                                         # with a recorded outcome
    row["first_repair_correct_rate"] = float(first.map(_truth).mean()) if len(first) else float("nan")  # share right
    row["escalation_rate"] = float(g["escalated"].map(_truth).mean())    # share escalated
    row["restored_rate"] = float(g["restored"].map(_truth).mean())       # share restored
    row["t_restore_mean"] = float(_num(g["t_restore_s"]).mean())         # mean time to restore
    return row                                                           # the metrics


def _summaries(df: pd.DataFrame, keys: list[str], n_boot: int, seed: int) -> pd.DataFrame:  # table, grouping columns -> summary table
    """One summary row per group; an empty input gives an empty table with the same columns."""
    d = _with_tau(df)                                                    # text thresholds
    rows = []                                                            # one dict per group
    if len(d):                                                           # skip grouping on an empty frame
        for key, g in d.groupby(keys, sort=False):                       # each group in order of appearance
            rows.append({**dict(zip(keys, key)), **_summary_row(g, n_boot, seed)})  # keys then metrics
    return pd.DataFrame(rows, columns=keys + METRIC_COLUMNS)             # fixed column order


def arm_summary(df: pd.DataFrame, n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED) -> pd.DataFrame:  # table -> one row per (arm, tau)
    """Cost with interval, cost terms, tests, repairs, safety, rates and time to restore for every (arm, tau)."""
    return _summaries(df, ["arm", "tau"], n_boot, seed)                  # group by arm and tau


def per_fault_summary(df: pd.DataFrame, n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED) -> pd.DataFrame:  # table -> one row per (arm, tau, fault)
    """The same metrics for every (arm, tau, fault_id)."""
    return _summaries(df, ["arm", "tau", "fault_id"], n_boot, seed)      # group also by fault


def _decisions(steps, truth: dict):                                      # step dicts, {incident: true fault} -> yields one tuple per repair
    """Yield (belief vector, index of repaired fault, index of true fault) for every repair step of a known incident."""
    for s in steps:                                                      # each step record
        if s["kind"] != "repair" or s["incident_id"] not in truth:       # only repairs of incidents we know
            continue                                                     # skip the rest
        fault = s["name"].removeprefix("repair_")                        # repair name -> fault name
        if fault not in MUST_FAULTS:                                     # a typo must not pass silently
            raise ValueError(f"unknown repair name {s['name']!r}")       # say which one
        yield s["belief"], MUST_FAULTS.index(fault), MUST_FAULTS.index(truth[s["incident_id"]])  # the decision


def repair_decisions(steps, truth: dict) -> tuple[np.ndarray, np.ndarray]:  # steps, truth -> (confidence, correct)
    """Confidence (belief in the repaired cause) and correctness of every repair step."""
    pairs = [(float(b[i]), i == t) for b, i, t in _decisions(steps, truth)]  # one pair per repair
    conf = np.array([p[0] for p in pairs], dtype=float)                  # confidences
    correct = np.array([p[1] for p in pairs], dtype=bool)                # outcomes
    return conf, correct                                                 # both arrays


def repair_beliefs(steps, truth: dict) -> tuple[np.ndarray, np.ndarray]:  # steps, truth -> (belief vectors, true index)
    """Belief vector at every repair step with the index of the true fault, for the Brier score."""
    rows = [(list(b), t) for b, _, t in _decisions(steps, truth)]        # vector and true index
    beliefs = np.array([r[0] for r in rows], dtype=float).reshape(len(rows), len(MUST_FAULTS))  # one row per repair
    return beliefs, np.array([r[1] for r in rows], dtype=int)            # and the true indices


def reliability_table(conf, correct, bins: int = 10) -> pd.DataFrame:    # confidences, outcomes -> one row per bin
    """Equal-width bins on [0, 1]: count, mean confidence and accuracy; empty bins have NaN means. Confidence 1.0 is in the last bin."""
    c = np.asarray(conf, dtype=float)                                    # confidences
    k = np.asarray(correct, dtype=float)                                 # 1 right, 0 wrong
    which = np.minimum(np.floor(c * bins), bins - 1).astype(int) if c.size else np.array([], dtype=int)  # bin of each decision
    rows = []                                                            # one dict per bin
    for b in range(bins):                                                # each bin
        in_bin = which == b                                              # decisions falling in it
        n = int(in_bin.sum())                                            # how many
        rows.append({"bin_lo": b / bins, "bin_hi": (b + 1) / bins, "n": n,  # edges and count
                     "mean_conf": float(c[in_bin].mean()) if n else float("nan"),  # average confidence
                     "accuracy": float(k[in_bin].mean()) if n else float("nan")})  # share right
    return pd.DataFrame(rows)                                            # the table


def ece(conf, correct, bins: int = 10) -> float:                         # confidences, outcomes -> expected calibration error
    """Sum over bins of (share of decisions) x |accuracy - mean confidence|; NaN when there are no decisions."""
    t = reliability_table(conf, correct, bins)                           # binned data
    total = t["n"].sum()                                                 # all decisions
    if total == 0:                                                       # nothing to score
        return float("nan")                                              # undefined
    t = t[t["n"] > 0]                                                    # non-empty bins
    return float((t["n"] / total * (t["accuracy"] - t["mean_conf"]).abs()).sum())  # weighted gaps


def brier_multiclass(beliefs, true_index) -> float:                      # belief vectors, true class indices -> mean Brier score
    """Mean over decisions of the squared distance between the belief vector and the one-hot truth; NaN when empty."""
    b = np.asarray(beliefs, dtype=float)                                 # one row per decision
    if b.size == 0:                                                      # nothing to score
        return float("nan")                                              # undefined
    onehot = np.zeros_like(b)                                            # truth as a vector
    onehot[np.arange(len(b)), np.asarray(true_index, dtype=int)] = 1.0   # 1 at the true class
    return float(((b - onehot) ** 2).sum(axis=1).mean())                 # squared error, summed over classes, averaged


def replay_vs_live(df_replay: pd.DataFrame, df_live: pd.DataFrame, tau=None, n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED) -> pd.DataFrame:  # replay, live -> E5 check
    """Per (arm, fault): live mean cost and whether it lies inside the bootstrap interval of the replay mean."""
    cols = ["arm", "fault_id", "live_mean", "replay_mean", "replay_lo", "replay_hi", "inside", "n_live", "n_replay"]  # result columns
    if len(df_replay) == 0 or len(df_live) == 0:                         # one side missing
        return pd.DataFrame(columns=cols)                                # empty but typed
    rep, live = _with_tau(df_replay), _with_tau(df_live)                 # text thresholds
    if tau is not None:                                                  # compare at one threshold
        rep, live = rep[rep["tau"] == tau_text(tau)], live[live["tau"] == tau_text(tau)]  # filter both
    rows = []                                                            # one dict per pair
    for (arm, fault), lg in live.groupby(["arm", "fault_id"], sort=False):  # each live (arm, fault)
        rg = rep[(rep["arm"] == arm) & (rep["fault_id"] == fault)]       # the matching replay incidents
        if len(rg) == 0:                                                 # no replay to compare with
            continue                                                     # leave out
        mean, lo, hi = bootstrap_mean_ci(_num(rg["cost_total_s"]), n_boot, seed)  # replay mean with interval
        live_mean = float(_num(lg["cost_total_s"]).mean())               # live mean
        rows.append({"arm": arm, "fault_id": fault, "live_mean": live_mean, "replay_mean": mean,  # identity and means
                     "replay_lo": lo, "replay_hi": hi, "inside": bool(lo <= live_mean <= hi),  # interval check
                     "n_live": len(lg), "n_replay": len(rg)})            # counts
    return pd.DataFrame(rows, columns=cols)                              # the table


# ---------------------------------------------------------------- hypothesis verdicts (DESIGN 1)
TAUS_H1 = ("0.7", "0.8", "0.9", "0.95")                                  # the four thresholds of H1
FLOAT_SLACK = 1e-9                                                       # room for 1 - 0.9 not being exactly 0.1 in floating point


def wilson_interval(k: int, n: int, level: float = 0.95) -> tuple[float, float]:  # successes, trials -> (lo, hi)
    """Wilson score interval of a share; both bounds are NaN when there are no trials."""
    if n <= 0:                                                           # nothing observed
        return (float("nan"), float("nan"))                              # undefined
    z = float(sp_stats.norm.ppf(1.0 - (1.0 - level) / 2.0))              # normal quantile of the level (1.96 for 95%)
    p = k / n                                                            # observed share
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)                     # middle of the interval
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)  # half width
    return (float(max(0.0, centre - half)), float(min(1.0, centre + half)))  # kept inside [0, 1]


def h0_cost(df: pd.DataFrame, tau="0.9", n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED) -> dict:  # table -> H0 verdict
    """H0: E minus A and E minus B (mean cost, paired) at one tau; interval below 0 supports, above 0 refutes."""
    comps = []                                                           # one entry per comparison
    for name, other in (("E vs A", "A"), ("E vs B", "B")):               # the two comparisons of DESIGN 1
        res = paired_diff(df, "E", other, tau, n_boot=n_boot, seed=seed)  # paired statistics, E minus the other
        if res["n_pairs"] == 0:                                          # arm missing: nothing to decide
            verdict = "inconclusive"                                     # no evidence either way
        elif res["hi"] < 0:                                              # whole interval below zero
            verdict = "supported"                                        # E is cheaper
        elif res["lo"] > 0:                                              # whole interval above zero
            verdict = "refuted"                                          # E is dearer
        else:                                                            # interval contains zero
            verdict = "inconclusive"                                     # cannot tell
        comps.append({"name": name, "arm_x": "E", "arm_y": other, "mean_diff": res["mean_diff"], "lo": res["lo"], "hi": res["hi"],  # numbers
                      "n_pairs": res["n_pairs"], "verdict": verdict})    # and the verdict
    verdicts = [c["verdict"] for c in comps]                             # the two verdicts
    if "refuted" in verdicts:                                            # any refuted
        overall = "refuted"                                              # H0 is refuted
    elif all(v == "supported" for v in verdicts):                        # both supported
        overall = "supported"                                            # H0 is supported
    else:                                                                # the rest
        overall = "inconclusive"                                         # H0 is inconclusive
    return {"tau": tau_text(tau), "verdict": overall, "comparisons": comps}  # the result


def _repair_counts(df: pd.DataFrame, arm: str, tau: str) -> tuple[int, int]:  # table, arm, tau -> (repairs, wrong repairs)
    """Sum of repairs and of wrong repairs over the incidents of one arm and threshold."""
    g = df[(df["arm"] == arm) & (df["tau"] == tau)]                      # the incidents of this point
    return int(_num(g["n_repairs"]).fillna(0).sum()), int(_num(g["n_wrong_repairs"]).fillna(0).sum())  # both sums


def h1_promise(df: pd.DataFrame, taus=TAUS_H1, calibrated: str = "E", overconfident: str = "Ex3") -> dict:  # table -> H1 verdict and rows
    """H1: per (arm, tau) the wrong-repair rate per repair against the promise 1 - tau, with a Wilson interval and a status."""
    d = _with_tau(df)                                                    # text thresholds
    rows = []                                                            # one entry per arm and tau
    for arm in dict.fromkeys(d["arm"]):                                  # arms in order of appearance
        for tau in [tau_text(t) for t in taus]:                          # each threshold of H1
            n_rep, n_wrong = _repair_counts(d, arm, tau)                 # counts
            promise = round(1.0 - float(tau), 10)                        # promised wrong-repair rate, rounded so 1 - 0.9 is 0.1
            if n_rep == 0:                                               # the arm never repaired here
                rate, lo, hi, status = float("nan"), float("nan"), float("nan"), "no repairs"  # nothing to judge
            else:                                                        # there are repairs
                rate = n_wrong / n_rep                                   # realised rate per repair
                lo, hi = wilson_interval(n_wrong, n_rep)                 # 95% interval
                if rate <= promise + FLOAT_SLACK:                        # at or below the promise
                    status = "keeps"                                     # promise kept
                elif lo > promise + FLOAT_SLACK:                         # even the lower bound is above it
                    status = "breaks"                                    # promise broken
                else:                                                    # above but not clearly
                    status = "unclear"                                   # cannot tell
            rows.append({"arm": arm, "tau": tau, "n_repairs": n_rep, "n_wrong": n_wrong, "rate": rate, "lo": lo, "hi": hi,  # the row
                         "promise": promise, "status": status})          # promise and status
    def status_of(arm, tau):                                             # (arm, tau) -> status or None
        """Status of one row, None when the arm has no row."""
        hit = [r["status"] for r in rows if r["arm"] == arm and r["tau"] == tau]  # matching rows
        return hit[0] if hit else None                                   # the status
    keeps_all = all(status_of(calibrated, tau_text(t)) == "keeps" for t in taus)  # calibrated arm keeps at every tau
    high = [tau_text(t) for t in taus if float(t) >= 0.9 - FLOAT_SLACK]  # thresholds from 0.9 up
    breaks_high = len(high) > 0 and all(status_of(overconfident, t) == "breaks" for t in high)  # overconfident arm breaks at each of them
    return {"verdict": "supported" if keeps_all and breaks_high else "not supported", "rows": rows}  # the result


def _frontier_diff(e_rate, e_cost, o_rate, o_cost) -> tuple[float, int]:  # two point sets -> (mean cost difference, points compared)
    """Mean of E's cost minus the other arm's frontier cost, interpolated at E's rates inside the other arm's rate range."""
    e_rate, e_cost = np.asarray(e_rate, dtype=float), np.asarray(e_cost, dtype=float)  # E points
    o_rate, o_cost = np.asarray(o_rate, dtype=float), np.asarray(o_cost, dtype=float)  # other points
    keep_o = ~(np.isnan(o_rate) | np.isnan(o_cost))                      # other points that exist
    keep_e = ~(np.isnan(e_rate) | np.isnan(e_cost))                      # E points that exist
    if not keep_o.any() or not keep_e.any():                             # one side has no points
        return float("nan"), 0                                           # nothing to compare
    xs = np.unique(o_rate[keep_o])                                       # distinct rates, sorted
    ys = np.array([o_cost[keep_o][o_rate[keep_o] == x].mean() for x in xs])  # equal rates share their mean cost
    er, ec = e_rate[keep_e], e_cost[keep_e]                              # E points that exist
    inside = (er >= xs[0] - FLOAT_SLACK) & (er <= xs[-1] + FLOAT_SLACK)  # no extrapolation outside the other arm's range
    if not inside.any():                                                 # E is outside the whole range
        return float("nan"), 0                                           # not comparable
    return float((ec[inside] - np.interp(er[inside], xs, ys)).mean()), int(inside.sum())  # mean difference and count


def h2_frontier(df: pd.DataFrame, calibrated: str = "E", others=("Ex2", "Ex3"), n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED) -> dict:  # table -> H2 verdict
    """H2: cost of the calibrated arm minus the overconfident arm's cost-safety frontier at the same wrong-repair rates; bootstrap over seeds."""
    d = _with_tau(df)                                                    # text thresholds
    arms = [calibrated] + [o for o in others if o in set(d["arm"])]      # arms that exist
    taus = sorted({t for t in d[d["arm"].isin(arms)]["tau"] if t.replace(".", "", 1).isdigit()}, key=float)  # numeric thresholds only (the cost-dependent schedule has no single tau)
    seeds = sorted(set(d[d["arm"].isin(arms)]["seed"]))                  # incident seeds, the unit of resampling
    pos = {s: i for i, s in enumerate(seeds)}                            # seed -> column
    keys = [(a, t) for a in arms for t in taus]                          # one point per arm and tau
    wrong, reps, cost, ninc = (np.zeros((len(keys), len(seeds))) for _ in range(4))  # per point, per seed sums
    for i, (a, t) in enumerate(keys):                                    # fill every point
        g = d[(d["arm"] == a) & (d["tau"] == t)]                         # its incidents
        for s, r, w, c in zip(g["seed"], _num(g["n_repairs"]).fillna(0), _num(g["n_wrong_repairs"]).fillna(0), _num(g["cost_total_s"])):  # each incident
            j = pos[s]                                                   # its column
            reps[i, j] += r                                              # repairs
            wrong[i, j] += w                                             # wrong repairs
            cost[i, j] += 0.0 if np.isnan(c) else c                      # cost
            ninc[i, j] += 1.0                                            # incident count
    def points(c):                                                       # seed weights -> {arm: (rates, costs)}
        """Wrong-repair rate and mean cost of every point under the given seed weights."""
        r, w, k, n = reps @ c, wrong @ c, cost @ c, ninc @ c             # weighted sums per point
        with np.errstate(divide="ignore", invalid="ignore"):             # empty points give NaN, not a warning
            rate, mean = np.where(r > 0, w / np.where(r > 0, r, 1), np.nan), np.where(n > 0, k / np.where(n > 0, n, 1), np.nan)  # rate and cost
        out = {}                                                         # per arm
        for a in arms:                                                   # each arm
            idx = [keys.index((a, t)) for t in taus]                     # its points
            out[a] = (rate[idx], mean[idx])                              # rates and costs
        return out                                                       # all arms
    full = points(np.ones(len(seeds)))                                   # the data as observed
    rng = np.random.default_rng(seed)                                    # seeded generator
    boots = {o: [] for o in others}                                      # bootstrap differences per other arm
    if arms and calibrated in set(d["arm"]) and len(seeds) > 0:          # something to resample
        for _ in range(n_boot):                                          # each resample
            c = np.bincount(rng.integers(0, len(seeds), size=len(seeds)), minlength=len(seeds)).astype(float)  # how often each seed is drawn
            pts = points(c)                                              # points under these weights
            for o in others:                                             # each other arm
                if o in pts:                                             # it exists
                    diff, cnt = _frontier_diff(*pts[calibrated], *pts[o])  # frontier difference
                    if cnt > 0:                                          # comparable in this resample
                        boots[o].append(diff)                            # keep
    entries = []                                                         # one entry per other arm
    for o in others:                                                     # each requested other arm
        if o in full and calibrated in full:                             # both exist
            mean, cnt = _frontier_diff(*full[calibrated], *full[o])      # observed difference
        else:                                                            # the other arm is absent
            mean, cnt = float("nan"), 0                                  # nothing to compare
        if cnt == 0:                                                     # no comparable point
            entries.append({"arm": o, "verdict": "not comparable", "mean_diff": float("nan"), "lo": float("nan"), "hi": float("nan"), "n_points": 0})  # say so
            continue                                                     # next arm
        lo, hi = (float(x) for x in np.percentile(boots[o], [2.5, 97.5])) if boots[o] else (float("nan"), float("nan"))  # percentile interval
        verdict = "not supported" if lo > 0 else "supported"             # interval wholly above 0 is the only failure
        entries.append({"arm": o, "verdict": verdict, "mean_diff": mean, "lo": lo, "hi": hi, "n_points": cnt})  # the entry
    verdicts = [e["verdict"] for e in entries]                           # per-arm verdicts
    if "not supported" in verdicts:                                      # any arm beats E at equal rate
        overall = "not supported"                                        # H2 fails
    elif "supported" in verdicts:                                        # at least one comparable, none against
        overall = "supported"                                            # H2 holds
    else:                                                                # nothing comparable
        overall = "not comparable"                                       # cannot judge
    return {"verdict": overall, "arms": entries}                         # the result


def h3_gap(df: pd.DataFrame, ece_map: dict, n_boot: int = DEFAULT_N_BOOT, seed: int = DEFAULT_SEED) -> dict:  # table, {(arm, tau): ECE} -> H3 verdict
    """H3: Spearman rho between ECE and (realised - promised wrong-repair rate) over the (arm, tau) points; bootstrap over points."""
    d = _with_tau(df)                                                    # text thresholds
    points = []                                                          # usable points
    for (arm, tau), e in ece_map.items():                                # each given ECE
        tau = tau_text(tau)                                              # canonical threshold
        if not tau.replace(".", "", 1).isdigit():                        # the cost-dependent schedule promises no single rate
            continue                                                     # left out
        n_rep, n_wrong = _repair_counts(d, arm, tau)                     # counts
        if n_rep == 0 or e is None or np.isnan(e):                       # no repairs or no ECE
            continue                                                     # cannot be used
        points.append({"arm": arm, "tau": tau, "ece": float(e), "gap": n_wrong / n_rep - round(1.0 - float(tau), 10)})  # realised minus promised
    nan = float("nan")                                                   # shorthand
    if len(points) < 3:                                                  # too few for a correlation
        return {"verdict": "not enough points", "rho": nan, "lo": nan, "hi": nan, "n_points": len(points), "points": points}  # say so
    x, y = np.array([p["ece"] for p in points]), np.array([p["gap"] for p in points])  # the two variables
    rho = float(sp_stats.spearmanr(x, y).statistic)                      # observed rank correlation (NaN if one variable is constant)
    rng = np.random.default_rng(seed)                                    # seeded generator
    boots = []                                                           # bootstrap correlations
    for _ in range(n_boot):                                              # each resample of the points
        idx = rng.integers(0, len(points), size=len(points))            # points drawn with replacement
        if np.unique(x[idx]).size < 2 or np.unique(y[idx]).size < 2:     # a constant variable has no correlation
            continue                                                     # skip this resample
        boots.append(float(sp_stats.spearmanr(x[idx], y[idx]).statistic))  # its rho
    lo, hi = (float(v) for v in np.percentile(boots, [2.5, 97.5])) if boots else (nan, nan)  # percentile interval
    supported = (not np.isnan(rho)) and rho > 0 and (not np.isnan(lo)) and lo > 0  # positive and interval excludes zero
    return {"verdict": "supported" if supported else "not supported", "rho": rho, "lo": lo, "hi": hi, "n_points": len(points), "points": points}  # the result
