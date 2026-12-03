"""The real result record carries every outcome DESIGN 9.1 lists, under the names the runner and the analysis use."""

import dataclasses                                                              # field names of the record
from contracts import IncidentResult                                            # the record under test
from tests.agent_synth import ExtendedResult                                    # the stand-in the offline tests were written against

DESIGN_9_1 = ("n_tests", "n_repairs", "n_wrong_repairs", "first_repair_correct", "repair_confidences",  # tests, repairs, wrong repairs, first repair correct, confidence at each repair
              "new_failures", "escalated", "restored", "t_restore_s")           # new failures, escalated, restored, time to restore


def names(cls) -> list[str]:                                                    # record class -> its field names in order
    """Field names of a dataclass."""
    return [f.name for f in dataclasses.fields(cls)]                            # declared order


def test_record_has_every_outcome_of_design_9_1():                              # nothing the analysis plan needs is missing
    assert [n for n in DESIGN_9_1 if n not in names(IncidentResult)] == []      # all nine are columns


def test_record_is_a_superset_of_the_test_stand_in():                           # the analysis was built against the stand-in's column names
    assert [n for n in names(ExtendedResult) if n not in names(IncidentResult)] == []  # every stand-in column exists in the real record


def test_identity_and_cost_blocks_come_first_and_unchanged():                   # CSV column order stays stable for the first 18 columns
    assert names(IncidentResult)[:18] == names(ExtendedResult)[:18]             # same names, same order


def test_record_has_no_defaults():                                              # a row with a forgotten outcome must fail loudly, not be filled silently
    assert all(f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING for f in dataclasses.fields(IncidentResult))  # every field is required
