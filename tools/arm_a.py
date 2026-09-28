"""Arm A: the fixed test order, cheapest expected cost first (docs/DESIGN.md §7.2)."""

from __future__ import annotations                                   # type hints may name classes defined below

from tools.catalog import TOOL_NAMES                                 # the frozen catalogue order breaks ties


def fixed_order(cost_s: dict[str, float]) -> list[str]:              # tools sorted by ascending expected cost; ties keep catalogue order
    """Tools by ascending expected cost; ties keep the catalogue order."""
    unknown = [t for t in cost_s if t not in TOOL_NAMES]             # a misspelt tool name must not slip through silently
    if unknown:                                                      # at least one name is not in the catalogue
        raise ValueError(f"unknown tools in cost table: {unknown}")  # fail loudly
    return sorted(cost_s, key=lambda t: (cost_s[t], TOOL_NAMES.index(t)))  # cheapest first; equal costs in DESIGN §4 table order
