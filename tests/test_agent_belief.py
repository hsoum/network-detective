"""Belief arithmetic: entropy, Bayes update, tempering and information gain, against exact numbers."""

import numpy as np                                                                            # arrays
import pytest                                                                                 # approx and raises
from agent.belief import bayes_update, eig, entropy, normalise, temper, verify_failed_update  # functions under test

WORKPLAN_L = np.array([[0.05, 0.95, 0.95, 0.95], [0.95, 0.05, 0.05, 0.05]])  # rows: normal, abnormal; abnormal 0.95 under cause 0, 0.05 under the others


def reference_eig(b: np.ndarray, L: np.ndarray) -> float:   # belief, likelihood table -> bits, by an explicit loop
    """Lindley's information gain written as a plain loop, as in the prototype's sim3.py."""
    pr = L @ b                                              # probability of each label
    total = entropy(b)                                      # prior doubt
    for o in range(len(pr)):                                # each possible label
        if pr[o] > 1e-12:                                   # skip labels that cannot occur
            post = b * L[o]                                 # unnormalised posterior
            total -= pr[o] * entropy(post / post.sum())     # minus the mean remaining doubt
    return total                                            # bits


def test_entropy_of_uniform_four_is_two_bits():             # log2(4) = 2 bits
    assert entropy(np.full(4, 0.25)) == pytest.approx(2.0)  # log2(4)


def test_entropy_of_certainty_is_zero_and_ignores_zeros():           # a certain belief has no doubt, and zero entries add nothing
    assert entropy(np.array([1.0, 0.0, 0.0])) == 0.0                 # no doubt at all
    assert entropy(np.array([0.5, 0.5, 0.0])) == pytest.approx(1.0)  # a zero entry adds nothing


def test_workplan_example_gain_is_0_563_bits():             # the work plan's example: uniform over four causes and one test that points at cause 0
    gain = eig(np.full(4, 0.25), WORKPLAN_L)                # uniform over 4 causes; one test that points at cause 0
    assert gain == pytest.approx(0.563, abs=0.001)          # the work plan's number


def test_gain_matches_the_loop_version_on_random_tables():                 # the vectorised gain equals the loop version on random worlds
    rng = np.random.default_rng(7)                                         # fixed seed
    for _ in range(25):                                                    # many random worlds
        L = rng.random((5, 9)) + 0.01                                      # 5 labels, 9 faults
        L = L / L.sum(axis=0)                                              # each fault column is a distribution over labels
        b = rng.random(9) + 0.01                                           # a random belief
        b = b / b.sum()                                                    # normalised
        assert eig(b, L) == pytest.approx(reference_eig(b, L), abs=1e-12)  # same number as the loop


def test_gain_of_an_uninformative_test_is_zero():                                   # a test whose labels do not depend on the fault teaches nothing
    L = np.tile(np.array([[0.7], [0.3]]), (1, 4))                                   # same label distribution under every fault
    assert eig(np.array([0.1, 0.2, 0.3, 0.4]), L) == pytest.approx(0.0, abs=1e-12)  # nothing learned


def test_gain_never_exceeds_the_prior_entropy_and_is_never_negative():  # 0 <= gain <= prior entropy
    rng = np.random.default_rng(11)                                     # fixed seed
    for _ in range(25):                                                 # many random worlds
        L = rng.random((3, 9))                                          # 3 labels
        L = L / L.sum(axis=0)                                           # distributions
        b = rng.dirichlet(np.ones(9))                                   # a random belief
        assert 0.0 <= eig(b, L) <= entropy(b) + 1e-12                   # bounded by the doubt there is to remove


def test_gain_ignores_labels_that_cannot_occur():                         # a label with probability zero under every fault must not produce NaN
    L = np.array([[1.0, 1.0], [0.0, 0.0]])                                # the second label has probability zero under both faults
    assert eig(np.array([0.5, 0.5]), L) == pytest.approx(0.0, abs=1e-12)  # no NaN from 0/0, and nothing learned


def test_bayes_update_by_hand():                            # prior x likelihood, renormalised, worked by hand
    b = np.array([0.5, 0.5])                                # two causes, equally likely
    L = np.array([[0.9, 0.2], [0.1, 0.8]])                  # label 0 is likely under cause 0, label 1 under cause 1
    post = bayes_update(b, L, 1)                            # we saw label 1
    assert post == pytest.approx([0.1 / 0.9, 0.8 / 0.9])    # prior x likelihood, divided by 0.1 + 0.8 over 2


def test_bayes_update_refuses_an_impossible_observation():                         # an observation no hypothesis allows is an error, not a NaN
    with pytest.raises(ValueError, match="no probability mass"):                   # every cause with belief rules the label out
        bayes_update(np.array([1.0, 0.0]), np.array([[0.0, 1.0], [1.0, 0.0]]), 0)  # label 0 is impossible under cause 0


def test_normalise_refuses_an_all_zero_vector():            # an all-zero vector cannot be normalised
    with pytest.raises(ValueError):                         # nothing left to believe in
        normalise(np.zeros(3))                              # all zero


def test_temper_with_k_one_is_the_identity_and_a_copy():    # k = 1 returns the same numbers in a new array
    b = np.array([0.5, 0.3, 0.2])                           # a belief
    out = temper(b, 1.0)                                    # calibrated
    assert np.array_equal(out, b)                           # exactly the same numbers
    assert out is not b                                     # but never the same array


def test_temper_with_k_three_matches_the_prototype_example():  # [0.8, 0.2] with k = 3 gives [0.985, 0.015]
    out = temper(np.array([0.8, 0.2]), 3.0)                    # overconfident
    assert out == pytest.approx([0.985, 0.015], abs=0.001)     # 0.512 / 0.52 and 0.008 / 0.52
    assert out.sum() == pytest.approx(1.0)                     # still a distribution


def test_temper_below_one_flattens_and_above_one_sharpens():               # k < 1 raises the doubt and k > 1 lowers it
    b = np.array([0.7, 0.2, 0.1])                                          # a belief
    assert entropy(temper(b, 0.5)) > entropy(b) > entropy(temper(b, 2.0))  # flatter means more doubt


def test_temper_keeps_the_most_believed_cause():            # tempering never changes which cause is most believed
    b = np.array([0.1, 0.6, 0.3])                           # a belief
    for k in (0.5, 1.0, 2.0, 3.0):                          # any power
        assert int(np.argmax(temper(b, k))) == 1            # the winner does not change, only its confidence


def test_temper_rejects_a_non_positive_power():             # k <= 0 is refused
    with pytest.raises(ValueError):                         # a power of zero or less makes no sense
        temper(np.array([0.5, 0.5]), 0.0)                   # zero


def test_verify_failed_update_downweights_the_repaired_cause():      # a failed verification lowers the repaired cause
    b = np.full(3, 1 / 3)                                            # no idea which cause
    p_fail = np.array([0.1, 0.9, 0.9])                               # a correct repair rarely fails verification, a wrong one usually does
    post = verify_failed_update(b, p_fail)                           # the repair for cause 0 failed
    assert post == pytest.approx([0.1 / 1.9, 0.9 / 1.9, 0.9 / 1.9])  # cause 0 lost most of its mass
