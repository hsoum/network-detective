"""The text both model arms read: options, truncation, observation format. Fixtures are real outputs from docs/RECON.md."""
import numpy as np                                                      # compare with numpy's own Generator
import pytest                                                           # parametrised cases and error checks

from agent import model_text as mt                                      # module under test
from contracts import MUST_FAULTS                                       # the nine causes

MTR_CORRUPTION = """Start: 2026-10-14T13:40:15+0000
HOST: pc_1_1_1_1                  Loss%   Snt   Last   Avg  Best  Wrst StDev
  1.|-- 10.1.1.1                   0.0%    20    2.0   2.1   1.7   2.6   0.3
  2.|-- 172.16.0.6                 0.0%    20    2.8   2.8   2.3   3.9   0.4
  3.|-- 172.16.0.3                 0.0%    20    4.0   4.0   3.4   5.2   0.4
  4.|-- 172.16.0.11                0.0%    20    4.4   4.6   3.8   6.8   0.7
  5.|-- 10.200.0.7                10.0%    20    4.7   5.1   4.3   6.2   0.6"""  # RECON.md 5.6(c): mtr under 8% corruption
OSPF_NEIGHBOURS = """Neighbor ID     Pri State           Up Time         Dead Time Address         Interface                        RXmtL RqstL DBsmL
172.16.0.1        1 Full/DR         17m27s            37.796s 172.16.0.1      eth0:172.16.0.0                      0     0     0
172.16.0.3        1 Full/DR         17m27s            37.795s 172.16.0.3      eth1:172.16.0.2                      0     0     0"""  # RECON.md 5.7(c): router_core_1 after ospf_neighbor_missing on router_dist_1_1
TICKET = """inet_ok
;; communications error to 10.200.0.2#53: connection refused
---
code=000 dns=0.000000 conn=0.000000 total=0.008149"""                   # tests/test_lab_user_check.py DNS_DOWN
HISTORY = [("mtr_web", "mtr -n -r -c 20 -i 0.2 10.200.0.7", MTR_CORRUPTION, "loss"),  # two observations in the shape ModelArm passes
           ("ospf_neighbors_path", "vtysh -c 'show ip ospf neighbor'", OSPF_NEIGHBOURS, "missing")]  # tool, command, raw output, label


def test_nine_options_lettered_in_fault_order():                        # the option list is fixed by the design
    lines = mt.option_lines()                                           # "A. sentence" lines
    assert len(lines) == len(MUST_FAULTS) == 9                          # one per Must fault
    assert [ln[:2] for ln in lines] == [f"{c}." for c in "ABCDEFGHI"]   # letters A to I in order
    assert [ln[3:] for ln in lines] == list(mt.OPTION_TEXT)             # sentences in MUST_FAULTS order


def test_option_sentences_are_single_lines_without_a_catch_all():       # Kadavath et al. 2022: no "none of the above"
    for text in mt.OPTION_TEXT:                                         # every sentence
        assert "\n" not in text and text.strip() == text and len(text) > 20  # one line, trimmed, a real sentence
        assert "none of the above" not in text.lower()                  # no escape option
    assert not any(t.lower().startswith(("other", "none", "something else")) for t in mt.OPTION_TEXT)  # no catch-all in disguise


def test_every_option_sentence_names_a_different_cause():               # duplicated sentences would make options indistinguishable
    assert len(set(mt.OPTION_TEXT)) == 9                                # all different


def test_truncate_keeps_first_40_lines_and_counts_the_rest():           # design brief: first 40 lines plus a marker
    text = "\n".join(f"line {i}" for i in range(1, 46))                 # 45 lines
    out = mt.truncate_output(text).splitlines()                         # result lines
    assert out[:40] == [f"line {i}" for i in range(1, 41)]              # the first 40, verbatim
    assert out[40] == "[truncated 5 lines]"                             # the exact marker format
    assert len(out) == 41                                               # nothing else


@pytest.mark.parametrize("n", [1, 39, 40])                              # at or below the limit
def test_truncate_leaves_short_output_alone(n):                         # no marker when nothing is dropped
    text = "\n".join(f"line {i}" for i in range(n))                     # n lines
    assert mt.truncate_output(text) == text                             # unchanged


def test_truncate_marks_one_dropped_line():                             # N = 1 keeps the same format
    text = "\n".join(str(i) for i in range(41))                         # 41 lines
    assert mt.truncate_output(text).endswith("[truncated 1 lines]")     # literal "N lines" even for one


def test_truncate_cuts_a_huge_line_and_says_so():                       # one runaway line must not flood the prompt
    out = mt.truncate_output("x" * 5000)                                # a single 5000-character line
    assert len(out) < 500 and "[line cut at 400 characters]" in out     # bounded and explicit


@pytest.mark.parametrize("empty", ["", "\n", "  \n \n", None])          # nothing to read
def test_empty_output_is_stated(empty):                                 # an empty block would look like an omission
    assert mt.truncate_output(empty) == "(no output)"                   # explicit marker, also for None


def test_real_output_under_the_limit_is_verbatim():                     # real outputs are not altered
    assert mt.truncate_output(MTR_CORRUPTION) == MTR_CORRUPTION         # 7 lines
    assert mt.truncate_output(OSPF_NEIGHBOURS) == OSPF_NEIGHBOURS       # 3 lines, wide


def test_observation_block_has_tool_command_output_but_not_the_label():  # the parser label is not shown to the models
    block = mt.format_observation(2, HISTORY[1])                        # second observation
    assert block.splitlines()[:3] == ["Observation 2 - tool: ospf_neighbors_path", "Command: vtysh -c 'show ip ospf neighbor'", "Output:"]  # header lines
    assert OSPF_NEIGHBOURS in block                                     # raw output included
    assert "missing" not in block.split("Output:")[0]                   # the label text is not in the header


def test_label_never_reaches_the_state():                               # same, for the whole evidence block
    entry = ("t", "c", "out", "SECRET_LABEL")                           # a distinctive label
    assert "SECRET_LABEL" not in mt.state_text(TICKET, [entry])         # not shown


def test_history_is_numbered_in_order():                                # order of tests matters to the reader
    text = mt.format_observations(HISTORY)                              # two observations
    assert text.index("Observation 1 - tool: mtr_web") < text.index("Observation 2 - tool: ospf_neighbors_path")  # order kept


def test_empty_history_is_stated_not_omitted():                         # the model must know no test has run
    assert "None yet" in mt.format_observations([])                     # explicit text
    assert "None yet" in mt.format_observations(None)                   # None behaves like an empty list


def test_history_entry_needs_three_fields():                            # contract check with a helpful message
    with pytest.raises(ValueError, match="carry no evidence text"):     # too short, and the message says why
        mt.format_observation(1, ("tool", "command"))                   # no output field
    with pytest.raises(ValueError, match="carry no evidence text"):     # the (name, label) pairs the current runner keeps
        mt.state_text("ticket text", [("dig_name", "timeout")])         # label-only history is refused, never silently degraded


def test_state_text_has_context_ticket_and_observations():              # everything the models know
    state = mt.state_text(TICKET, HISTORY)                              # evidence block
    assert state.index("NETWORK") < state.index("TICKET") < state.index("OBSERVATIONS SO FAR")  # fixed order of the parts
    assert TICKET in state and "web99.local" in state                   # ticket text and design facts
    assert "Exactly one fault is present." in state                     # single-fault assumption stated


def test_state_text_is_deterministic():                                 # same input, same text, for arms C and D
    assert mt.state_text(TICKET, HISTORY) == mt.state_text(TICKET, list(HISTORY))  # no hidden state


def test_order_validation():                                            # a permutation of 0..8 or nothing
    assert mt.check_order(None) == tuple(range(9))                      # default is MUST_FAULTS order
    assert mt.check_order(range(8, -1, -1)) == tuple(range(8, -1, -1))  # reversed is fine
    for bad in [(0, 1, 2), (0,) * 9, tuple(range(1, 10))]:              # too short, repeats, out of range
        with pytest.raises(ValueError):                                 # all rejected
            mt.check_order(bad)                                         # the call under test


def test_permuted_order_moves_sentences_with_their_letters():           # letter A shows order[0]
    order = tuple(range(8, -1, -1))                                     # reversed
    lines = mt.option_lines(order)                                      # lettered lines
    assert lines[0] == f"A. {mt.OPTION_TEXT[8]}" and lines[8] == f"I. {mt.OPTION_TEXT[0]}"  # ends swapped


def test_option_criteria_keys():                                        # Jev's criteria map
    assert list(mt.option_criteria()) == list("ABCDEFGHI")              # letters by default
    assert list(mt.option_criteria(keys="names")) == list(MUST_FAULTS)  # or fault ids
    assert list(mt.option_criteria().values()) == list(mt.OPTION_TEXT)  # same sentences either way
    with pytest.raises(ValueError):                                     # typo guard
        mt.option_criteria(keys="numbers")                              # unknown style


def test_estimate_tokens_rounds_up():                                   # a guard must not under-count
    assert mt.estimate_tokens("") == 0 and mt.estimate_tokens("abcd") == 1 and mt.estimate_tokens("abcde") == 2  # 4 characters per token, rounded up


# ---- per-call option order -------------------------------------------------------------------------------------
def test_no_seed_keeps_the_fixed_order():                               # dry runs and sensitivity runs
    assert mt.order_from_seed(None) == tuple(range(9))                  # MUST_FAULTS order
    assert mt.order_from_seed(None, default=tuple(range(8, -1, -1))) == tuple(range(8, -1, -1))  # or the provider's own fixed order
    assert mt.draw_order(None) == (tuple(range(9)), None)               # and there is no seed to log


def test_seed_draws_the_permutation_from_numpys_generator():            # DESIGN: a numpy Generator seeded by the caller
    for seed in (0, 1, 7, 12345, 2 ** 40):                              # small and large seeds
        order, logged = mt.draw_order(seed)                             # the order and the seed as logged
        assert order == tuple(int(i) for i in np.random.default_rng(seed).permutation(9)) and logged == seed  # exactly numpy's draw
        assert sorted(order) == list(range(9))                          # a real permutation: every fault shown once


def test_tuple_seed_is_incident_seed_and_step():                        # seeded by (incident seed, step)
    order, logged = mt.draw_order((1007, 3))                            # incident 1007, step 3
    assert order == tuple(int(i) for i in np.random.default_rng([1007, 3]).permutation(9)) and logged == (1007, 3)  # numpy's draw from the pair
    assert mt.order_from_seed([1007, 3]) == order                       # a list means the same
    assert mt.order_from_seed((1007, 4)) != order and mt.order_from_seed((1008, 3)) != order  # another step or incident shuffles again


def test_same_seed_same_order_and_numpy_integers_work():                # reproducible, whatever the integer type
    assert mt.order_from_seed(5) == mt.order_from_seed(5) == mt.order_from_seed(np.int64(5))  # same seed, same order
    assert mt.order_from_seed((np.int64(5), np.int32(2))) == mt.order_from_seed((5, 2))  # numpy integers inside a tuple too


def test_orders_differ_between_steps():                                 # the order is not fixed within an incident
    orders = {mt.order_from_seed((7, step)) for step in range(60)}      # sixty steps of one incident
    assert len(orders) > 55                                             # 9! = 362,880 permutations: repeats are rare


@pytest.mark.parametrize("bad", [-1, (1, -2), (), [], 1.5, "7", True, (1, True), object()])  # things that are not seed material
def test_bad_seeds_are_refused(bad):                                    # numpy takes non-negative integers only
    with pytest.raises(ValueError, match="order_seed"):                 # a clear message
        mt.order_from_seed(bad)                                         # the call under test
