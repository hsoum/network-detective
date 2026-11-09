"""Report figures: one function per figure, each writes a PDF and a PNG and returns both paths (DESIGN 9.1-9.2)."""

from __future__ import annotations                                       # type hints may name classes defined further down
import hashlib                                                           # stable hash (the built-in hash changes between runs)
from pathlib import Path                                                 # file-system paths
import matplotlib                                                        # plotting library
matplotlib.use("Agg")                                                    # no display needed
import matplotlib.pyplot as plt                                          # figure creation
from matplotlib.lines import Line2D                                      # hand-made legend entries
import numpy as np                                                       # arrays
import pandas as pd                                                      # tables
from analysis.stats import COMPONENTS, tau_text                          # shared names and tau spelling

PALETTE = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#000000"]  # colour-blind-safe (Okabe-Ito)
EXTRA_PALETTE = ["#882255", "#117733", "#332288", "#AA4499", "#999933", "#44AA99", "#88CCEE", "#CC6677", "#661100", "#6699CC", "#AA7744", "#DDAA33"]  # Tol muted set, none equal to a PALETTE colour
ARM_ORDER = ["A", "B", "C", "D", "E", "Ex0.5", "Ex2", "Ex3"]             # fixed arm order so colours match across figures
MARKERS = ["o", "s", "^", "D", "v"]                                      # one marker per threshold in safety_vs_cost
COST_LABEL = "Mean cost per incident (s)"                                # y-axis label of the cost figures


_UNSEEN: dict = {}                                                       # unseen arm name -> colour already handed out in this run


def _arm_color(arm: str) -> str:                                         # arm name -> colour
    """The same arm always gets the same colour; an unseen name gets the EXTRA_PALETTE colour its hash points to, or the next free one."""
    if arm in ARM_ORDER:                                                 # known arm
        return PALETTE[ARM_ORDER.index(arm) % len(PALETTE)]              # fixed colour
    if arm not in _UNSEEN:                                               # first time we see this name
        start = int(hashlib.md5(arm.encode("utf-8")).hexdigest(), 16) % len(EXTRA_PALETTE)  # preferred slot, same on every run
        taken = set(_UNSEEN.values())                                    # colours already in use
        for k in range(len(EXTRA_PALETTE)):                              # walk forward from the preferred slot
            colour = EXTRA_PALETTE[(start + k) % len(EXTRA_PALETTE)]     # candidate
            if colour not in taken:                                      # free
                break                                                    # use it (when all are taken the last candidate is reused)
        _UNSEEN[arm] = colour                                            # remember it
    return _UNSEEN[arm]                                                  # stable for the rest of the run


def _arms(values) -> list[str]:                                          # arm names -> unique, in ARM_ORDER first
    """Distinct arms, known ones in the fixed order, others after them."""
    seen = list(dict.fromkeys(values))                                   # distinct, in order of appearance
    ordered = sorted(seen, key=lambda a: (ARM_ORDER.index(a) if a in ARM_ORDER else len(ARM_ORDER), a))  # fixed order
    for a in ordered:                                                    # hand out colours in this order, so a run always colours the same way
        _arm_color(a)                                                    # registers unseen names
    return ordered                                                       # known arms first, others alphabetical


def _taus(values) -> list[str]:                                          # thresholds -> unique text, numbers first then 'schedule'
    """Distinct thresholds as text, sorted numerically, non-numbers last."""
    texts = list(dict.fromkeys(tau_text(v) for v in values))             # distinct text
    def key(t):                                                          # sort key
        """Numbers by value, other words after them."""
        try:                                                             # numeric threshold
            return (0, float(t), t)                                      # by value
        except ValueError:                                               # 'schedule'
            return (1, 0.0, t)                                           # last
    return sorted(texts, key=key)                                        # sorted


def _need_rows(df, what: str) -> None:                                   # frame, name -> raises if empty
    """Refuse to draw a blank figure."""
    if df is None or len(df) == 0:                                       # nothing to draw
        raise ValueError(f"no data to draw for {what}")                  # clear error


def _save(fig, out_path) -> tuple[Path, Path]:                           # figure, path -> (pdf, png)
    """Write both formats next to each other (any suffix of out_path is replaced), close the figure, return the paths."""
    base = Path(out_path).with_suffix("")                                # drop a suffix such as .png
    base.parent.mkdir(parents=True, exist_ok=True)                       # create the folder
    pdf, png = base.with_suffix(".pdf"), base.with_suffix(".png")        # the two files
    fig.tight_layout()                                                   # fit labels
    fig.savefig(pdf, metadata={"CreationDate": None, "ModDate": None})   # no date inside, so identical bytes each run
    fig.savefig(png, dpi=150, metadata={"Software": None})               # fixed resolution
    plt.close(fig)                                                       # never leave a figure open
    return pdf, png                                                      # where they are


def _select_tau(df: pd.DataFrame, tau, what: str) -> pd.DataFrame:       # table, tau -> rows of that tau
    """Rows at one threshold; ValueError when there are none."""
    rows = df[df["tau"].map(tau_text) == tau_text(tau)]                  # compare as text
    _need_rows(rows, f"{what} at tau {tau_text(tau)}")                   # unknown tau
    return rows                                                          # selected rows


def cost_by_arm(summary: pd.DataFrame, out_path) -> tuple[Path, Path]:   # arm_summary, path -> (pdf, png)
    """Bars of mean cost with bootstrap interval, one group per threshold and one bar per arm."""
    _need_rows(summary, "cost_by_arm")                                   # empty input
    taus, arms = _taus(summary["tau"]), _arms(summary["arm"])            # groups and bars
    width = 0.8 / len(arms)                                              # bar width
    fig, ax = plt.subplots(figsize=(7, 4))                               # one panel
    drawn = set()                                                        # arms already in the legend
    for j, t in enumerate(taus):                                         # each group
        for i, arm in enumerate(arms):                                   # each bar
            r = summary[(summary["arm"] == arm) & (summary["tau"].map(tau_text) == t)]  # the row, if any
            if len(r) == 0:                                              # this arm was not run at this tau
                continue                                                 # no bar
            r = r.iloc[0]                                                # the row
            err = [[max(r["cost_mean"] - r["cost_lo"], 0.0)], [max(r["cost_hi"] - r["cost_mean"], 0.0)]]  # below and above
            ax.bar(j + (i - (len(arms) - 1) / 2) * width, r["cost_mean"], width, yerr=np.nan_to_num(err), capsize=2,  # one bar
                   color=_arm_color(arm), label=arm if arm not in drawn else None)  # label once per arm
            drawn.add(arm)                                               # now in the legend
    ax.set_xticks(range(len(taus)))                                      # one tick per group
    ax.set_xticklabels(taus)                                             # threshold names
    ax.set_xlabel("Confidence threshold tau")                            # x axis
    ax.set_ylabel(COST_LABEL)                                            # y axis
    ax.legend(frameon=False, ncol=min(len(arms), 6), loc="lower center", bbox_to_anchor=(0.5, 1.0))  # arm colours, in rows above the plot: never over a bar
    return _save(fig, out_path)                                          # write and close


def cost_components(summary: pd.DataFrame, tau, out_path) -> tuple[Path, Path]:  # arm_summary, tau, path -> (pdf, png)
    """Stacked bars of the six cost terms, one bar per arm, at one threshold."""
    _need_rows(summary, "cost_components")                               # empty input
    rows = _select_tau(summary, tau, "cost_components")                  # this threshold only
    arms = _arms(rows["arm"])                                            # bars
    fig, ax = plt.subplots(figsize=(7, 4))                               # one panel
    bottom = np.zeros(len(arms))                                         # running top of each stack
    for k, comp in enumerate(COMPONENTS):                                # each cost term
        vals = np.array([float(rows[rows["arm"] == a].iloc[0][comp]) for a in arms])  # its mean per arm
        vals = np.nan_to_num(vals)                                       # missing counts as zero
        ax.bar(arms, vals, bottom=bottom, color=PALETTE[k], label=comp.removeprefix("cost_").removesuffix("_s"))  # stack it
        bottom += vals                                                   # raise the stack
    ax.set_xlabel("Arm")                                                 # x axis
    ax.set_ylabel(COST_LABEL)                                            # y axis
    ax.legend(title="Cost term", frameon=False)                          # terms
    return _save(fig, out_path)                                          # write and close


def safety_vs_cost(summary: pd.DataFrame, out_path) -> tuple[Path, Path]:  # arm_summary, path -> (pdf, png)
    """One point per arm and threshold: mean cost (x) against wrong repairs per 100 repairs (y)."""
    _need_rows(summary, "safety_vs_cost")                                # empty input
    pts = summary.dropna(subset=["wrong_per_100_repairs"])               # arms that never repaired have no safety value
    _need_rows(pts, "safety_vs_cost (no repairs in the data)")           # all undefined
    taus = _taus(summary["tau"])                                         # marker per threshold
    fig, ax = plt.subplots(figsize=(6, 4))                               # one panel
    for r in pts.itertuples():                                           # each point
        m = MARKERS[taus.index(tau_text(r.tau)) % len(MARKERS)]          # marker of its threshold
        ax.scatter(r.cost_mean, r.wrong_per_100_repairs, marker=m, s=45, color=_arm_color(r.arm))  # the point
    arm_keys = [Line2D([], [], marker="o", linestyle="", color=_arm_color(a), label=a) for a in _arms(pts["arm"])]  # colour = arm
    tau_keys = [Line2D([], [], marker=MARKERS[i % len(MARKERS)], linestyle="", color="grey", label=f"tau {t}") for i, t in enumerate(taus)]  # shape = tau
    ax.legend(handles=arm_keys + tau_keys, frameon=False, fontsize=8)    # both keys
    ax.set_xlabel(COST_LABEL)                                            # x axis
    ax.set_ylabel("Wrong repairs per 100 repairs")                       # y axis
    return _save(fig, out_path)                                          # write and close


def reliability_diagram(tables: dict, out_path) -> tuple[Path, Path]:    # {arm: reliability_table}, path -> (pdf, png)
    """Accuracy against mean confidence per bin for each arm, with the diagonal of perfect calibration."""
    if not tables:                                                       # no arms
        raise ValueError("no reliability tables to draw")                # clear error
    fig, ax = plt.subplots(figsize=(5, 5))                               # square panel
    ax.plot([0, 1], [0, 1], linestyle="--", color="grey", label="perfect")  # the diagonal
    for arm in _arms(tables):                                            # each arm
        t = tables[arm].dropna(subset=["mean_conf", "accuracy"])         # non-empty bins
        ax.plot(t["mean_conf"], t["accuracy"], marker="o", color=_arm_color(arm), label=arm)  # its curve
    ax.set_xlim(0, 1)                                                    # full range
    ax.set_ylim(0, 1)                                                    # full range
    ax.set_xlabel("Mean confidence in the repaired cause")               # x axis
    ax.set_ylabel("Share of repairs that were right")                    # y axis
    ax.legend(frameon=False)                                             # arms
    return _save(fig, out_path)                                          # write and close


def per_fault_heatmap(per_fault: pd.DataFrame, tau, out_path) -> tuple[Path, Path]:  # per_fault_summary, tau, path -> (pdf, png)
    """Arm by fault grid of mean cost at one threshold."""
    _need_rows(per_fault, "per_fault_heatmap")                           # empty input
    rows = _select_tau(per_fault, tau, "per_fault_heatmap")              # this threshold only
    arms, faults = _arms(rows["arm"]), list(dict.fromkeys(rows["fault_id"]))  # grid sides
    grid = np.full((len(arms), len(faults)), np.nan)                     # missing cells stay NaN
    for r in rows.itertuples():                                          # fill from the table
        grid[arms.index(r.arm), faults.index(r.fault_id)] = r.cost_mean  # one cell
    fig, ax = plt.subplots(figsize=(8, 4))                               # one panel
    image = ax.imshow(grid, cmap="viridis", aspect="auto")               # colour-blind-safe scale
    ax.set_xticks(range(len(faults)))                                    # one tick per fault
    ax.set_xticklabels(faults, rotation=45, ha="right", fontsize=8)      # long names tilted
    ax.set_yticks(range(len(arms)))                                      # one tick per arm
    ax.set_yticklabels(arms)                                             # arm names
    top = np.nanmax(grid) if not np.all(np.isnan(grid)) else 0.0         # largest cell, for text colour
    for (i, j), v in np.ndenumerate(grid):                               # write the number in each cell
        if not np.isnan(v):                                              # only existing cells
            ax.text(j, i, f"{v:.0f}", ha="center", va="center", fontsize=7, color="white" if v < top / 2 else "black")  # readable on both ends
    ax.set_xlabel("Fault")                                               # x axis
    ax.set_ylabel("Arm")                                                 # y axis
    fig.colorbar(image, ax=ax, label="Mean cost per incident (s)")       # scale with unit
    return _save(fig, out_path)                                          # write and close


def replay_vs_live_plot(rvl: pd.DataFrame, out_path) -> tuple[Path, Path]:  # replay_vs_live table, path -> (pdf, png)
    """Live mean cost against replay mean cost with the replay interval; points outside it are crossed."""
    _need_rows(rvl, "replay_vs_live_plot")                               # empty input
    fig, ax = plt.subplots(figsize=(5, 5))                               # square panel
    top = float(max(rvl["live_mean"].max(), rvl["replay_hi"].max()))     # axis limit
    ax.plot([0, top], [0, top], linestyle="--", color="grey", label="live = replay")  # agreement line
    for arm in _arms(rvl["arm"]):                                        # each arm
        r = rvl[rvl["arm"] == arm]                                       # its comparisons
        err = [(r["replay_mean"] - r["replay_lo"]).clip(lower=0), (r["replay_hi"] - r["replay_mean"]).clip(lower=0)]  # interval sides
        ax.errorbar(r["replay_mean"], r["live_mean"], xerr=err, fmt="o", color=_arm_color(arm), capsize=2, label=arm)  # points with interval
    out = rvl[~rvl["inside"].astype(bool)]                               # live mean outside the replay interval
    ax.scatter(out["replay_mean"], out["live_mean"], marker="x", s=90, color="black", zorder=5, label="outside interval")  # crossed
    ax.set_xlabel("Replay mean cost (s)")                                # x axis
    ax.set_ylabel("Live mean cost (s)")                                  # y axis
    ax.legend(frameon=False, fontsize=8)                                 # keys
    return _save(fig, out_path)                                          # write and close
