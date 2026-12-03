"""Tests of report/make_tables.py: the page-width tables of the report, built from the analysis CSV files."""
import importlib.util                                                    # the script lives outside the packages
from pathlib import Path                                                 # paths
import pandas as pd                                                      # small input tables
import pytest                                                            # raises

ROOT = Path(__file__).resolve().parent.parent                            # repository root
spec = importlib.util.spec_from_file_location("make_tables", ROOT / "report" / "make_tables.py")  # load the script by path
mt = importlib.util.module_from_spec(spec)                               # module object
spec.loader.exec_module(mt)                                              # run its definitions


def summary() -> pd.DataFrame:                                           # a two-arm, two-threshold arm summary
    rows = [("A", "0.9", 94.4, 86.7, 102.0, 5.24, 5.1, 0.946, 0.0, 1.0), ("E", "0.9", 82.8, 76.1, 89.4, 1.83, 2.4, 0.975, 0.0, 1.0),  # primary threshold
            ("E", "0.7", 84.8, 78.2, 91.3, 1.61, 5.5, 0.94, 0.0, 1.0)]   # another threshold, must be left out
    cols = ["arm", "tau", "cost_mean", "cost_lo", "cost_hi", "tests_mean", "wrong_per_100_repairs", "first_repair_correct_rate", "escalation_rate", "restored_rate"]  # the columns used
    return pd.DataFrame(rows, columns=cols)                              # as the analysis writes it


def test_arm_table_keeps_only_the_primary_threshold_and_formats_the_interval():
    tex = mt.arm_table(summary(), "0.9")                                 # build
    assert tex.count(r"\\") == 3                                         # header row plus two arms
    assert "82.8 [76.1, 89.4]" in tex and "84.8" not in tex              # interval text, other threshold absent
    assert r"97.5\%" in tex                                              # rates shown as percentages


def test_arm_names_are_written_for_readers():
    assert mt.arm_label("Ex0.5") == r"E$\times$0.5" and mt.arm_label("A") == "A"  # the tempered arms get a times sign


def test_p_values_are_short():
    assert mt.p_text(5.2e-63) == r"$5 \times 10^{-63}$" and mt.p_text(0.917) == "0.92"  # scientific below 0.001, two decimals otherwise


def test_comparison_table_has_one_row_per_comparison():
    df = pd.DataFrame([{"name": "E vs A", "mean_diff": -11.6, "lo": -13.5, "hi": -9.9, "n_pairs": 520, "p_holm": 5e-63}])  # one comparison
    tex = mt.comparison_table(df)                                        # build
    assert "E $-$ A" in tex and "$-$11.6 [$-$13.5, $-$9.9]" in tex       # minus signs in math mode


def test_hypothesis_table_is_three_columns_wide():
    df = pd.DataFrame([{"hypothesis": "H0", "statement": "s", "rule": "r", "verdict": "supported", "evidence": "E vs A -11.60 [-13.47, -9.92] s"}])  # one row
    tex = mt.hypothesis_table(df)                                        # build
    assert tex.splitlines()[0].startswith(r"\begin{tabularx}{\linewidth}{llX}")  # id, verdict, wrapped evidence


def test_missing_threshold_is_an_error():
    with pytest.raises(ValueError, match="0.5"):                         # nothing to show
        mt.arm_table(summary(), "0.5")                                   # unknown threshold
