"""Arm A: the fixed test order is cheapest expected cost first, ties in catalogue order."""
import pytest                                                        # exception checks

from tools.arm_a import fixed_order                                  # function under test
from tools.catalog import TOOL_NAMES                                 # frozen catalogue order


def test_ascending_cost():                                           # the cheapest test comes first
    cost = {t: float(i) for i, t in enumerate(reversed(TOOL_NAMES))}  # catalogue order reversed: the last tool is the cheapest
    assert fixed_order(cost) == list(reversed(TOOL_NAMES))           # sorted by cost, so the reversed catalogue


def test_ties_follow_catalogue_order():                              # equal costs keep the DESIGN section 4 order
    cost = {t: 1.0 for t in TOOL_NAMES}                              # every tool costs the same
    assert fixed_order(cost) == list(TOOL_NAMES)                     # tie-break by TOOL_NAMES position


def test_mixed_costs_and_ties():                                     # a cheap tool jumps the queue, the rest keep their order
    cost = {t: 2.0 for t in TOOL_NAMES}                              # all equal ...
    cost["named_status"] = 0.1                                       # ... except one very cheap test
    cost["mtr_web"] = 9.0                                            # ... and one expensive test
    order = fixed_order(cost)                                        # the arm's fixed sequence
    assert order[0] == "named_status"                                # cheapest first
    assert order[-1] == "mtr_web"                                    # dearest last
    assert order[1:-1] == [t for t in TOOL_NAMES if t not in ("named_status", "mtr_web")]  # the rest in catalogue order


def test_subset_of_tools_is_allowed():                               # tools removed by the traffic cap are simply absent
    assert fixed_order({"ping_web": 2.0, "dig_name": 0.2}) == ["dig_name", "ping_web"]  # only the named tools are ordered, cheapest first


def test_unknown_tool_is_rejected():                                 # a typo must not pass silently
    with pytest.raises(ValueError):                                   # a misspelt tool name must raise
        fixed_order({"dig_nmae": 1.0})                                # dig_nmae is not in the catalogue
