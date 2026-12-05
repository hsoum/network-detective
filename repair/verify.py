"""Checks after a repair: can the user reach the service, and did the repair break something that worked before?"""

from __future__ import annotations                                                          # type hints may name classes defined below
from lab import Lab                                                                         # one running NIKA session (type hint only)


def verify(lab: Lab, pc: str) -> bool:                                                      # does the user on this PC reach web99.local right now?
    """True when the user check on `pc` is ok: dig answers 10.200.0.7 and curl returns 200 within the limits of lab.py.

    A check that could not run raises lab.ExecFailure instead of returning False: "could not look" is not "still broken"."""
    return lab.user_check(pc).ok                                                            # label "ok" is the definition of "service works" (DESIGN section 5)


def new_failures(before: dict[str, bool], after: dict[str, bool]) -> tuple[str, ...]:       # probe items that a repair broke
    """Probe items healthy in `before` and broken in `after`, in probe order; an item missing from `after` is not counted."""
    return tuple(item for item, was_ok in before.items()                                    # walk the items of the first probe in their order
                 if was_ok and not after.get(item, True))                                   # healthy before, reported broken after
