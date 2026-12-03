"""Belief arithmetic in bits: entropy, Bayes update, tempering, expected information gain (DESIGN 7.1)."""

from __future__ import annotations                          # lets type hints name classes defined further down
import numpy as np                                          # belief vectors and likelihood matrices


def normalise(weights: np.ndarray) -> np.ndarray:                                                 # weights in, distribution out
    """Scale non-negative weights so they sum to 1; refuse a vector with no mass at all."""
    total = float(weights.sum())                                                                  # total mass before scaling
    if not total > 0.0:                                                                           # all zeros (or NaN): no hypothesis is left to believe in
        raise ValueError("belief has no probability mass left (every hypothesis was ruled out)")  # fail loudly
    return weights / total                                                                        # a proper distribution


def entropy(b: np.ndarray) -> float:                        # distribution in, bits out
    """Shannon entropy of a distribution, in bits (the doubt left about the cause)."""
    p = b[b > 0.0]                                          # zero-probability causes add nothing (0 log 0 = 0)
    return float(-(p * np.log2(p)).sum())                   # minus the sum of p log2 p


def bayes_update(b: np.ndarray, L_t: np.ndarray, label_index: int) -> np.ndarray:  # belief, likelihood table, index of the label seen -> posterior belief
    """Posterior after test t printed label number label_index: prior times likelihood, renormalised."""
    return normalise(b * L_t[label_index])                                         # L_t[o, f] = P(label o | fault f), so row o weights every fault


def verify_failed_update(b: np.ndarray, p_fail_given_f: np.ndarray) -> np.ndarray:  # belief, P(verify fails | fault) -> posterior belief
    """Posterior after a repair failed verification; p_fail_given_f[f] = P(verify fails | fault f, this repair)."""
    return normalise(b * p_fail_given_f)                                            # the same Bayes rule, with "verification failed" as the observation


def temper(b: np.ndarray, k: float) -> np.ndarray:          # belief, power k -> tempered belief
    """Raise a belief to the power k and renormalise: k>1 sharpens (overconfident), k<1 flattens, k=1 changes nothing."""
    if k <= 0.0:                                            # a non-positive power would turn the belief upside down or flat
        raise ValueError(f"temper needs k > 0, got {k}")    # fail loudly
    if k == 1.0:                                            # the calibrated case must be exactly the input
        return b.copy()                                     # a copy, so callers can never alias the exact belief
    return normalise(b ** k)                                # p^k renormalised, as distort() in the prototype


def eig(b: np.ndarray, L_t: np.ndarray) -> float:              # belief, likelihood table -> expected information gain in bits
    """Expected information gain of test t under belief b, in bits: H(b) minus the mean entropy after the outcome."""
    p_label = L_t @ b                                          # P(label o) = sum over faults of P(o | f) b_f, one entry per label
    joint = L_t * b[None, :]                                   # P(o, f) for every label row and fault column
    seen = p_label > 1e-300                                    # labels that can occur at all (skip them: no posterior exists)
    post = joint[seen] / p_label[seen, None]                   # posterior over faults after each possible label, one row per label
    safe = np.where(post > 0.0, post, 1.0)                     # replace zeros by 1 so log2 is defined (the term is then 0)
    h_post = -(post * np.log2(safe)).sum(axis=1)               # entropy of every posterior row, vectorised over labels
    gain = entropy(b) - float((p_label[seen] * h_post).sum())  # prior doubt minus expected remaining doubt
    return max(gain, 0.0)                                      # rounding can leave -1e-17 for a useless test
