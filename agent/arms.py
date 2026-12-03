"""The agent arms (DESIGN 7.2): how each one forms the belief it acts on and which test it runs next."""

from __future__ import annotations                          # type hints may name classes defined further down
import importlib                                            # tools.arm_a and repair.arm_b are imported lazily (other teams' packages)
from collections import Counter                             # how often each tool has run
from pathlib import Path                                    # file-system paths
from typing import Protocol                                 # structural interface shared by all arms
import numpy as np                                          # belief vectors and sampling
from agent.belief import eig, normalise, temper             # belief arithmetic
from contracts import MUST_FAULTS                           # the hypotheses, in the order of belief vectors
from cost.bank_io import read_instances, read_runs          # bank files, for training arm B
from cost.model import CostModel                            # costs and likelihoods

TICKET = "ticket"                                           # history[0] is ("ticket", command, raw output, label); arm B also treats it as a feature
REPAIR_PREFIX = "repair_"                                   # a failed repair appears in the history as ("repair_<fault_id>", command, text, "fail")
TICKET_COST_S = 1e-6                                        # the ticket is free; a tiny positive cost keeps gain-per-cost trees from dividing by zero


class Arm(Protocol):                                        # what the runner needs from an arm
    """An agent arm. history is a list of (name, command, raw output, label): ("ticket", ...) first, then tests and failed repairs."""
    name: str                                               # "A", "B", "C", "D", "E", "Ex0.5", "Ex2" or "Ex3"
    provider: str                                           # "none" for Bayesian arms, else the key of the price list used by CostModel.agent_cost

    def stated_belief(self, exact: np.ndarray, history: list) -> tuple[np.ndarray, int, int]: ...  # belief to act on, tokens in, tokens out

    def next_test(self, stated: np.ndarray, history: list, available: list[str]) -> str | None: ...  # tool to run, None = nothing worth running


def observed_labels(history: list) -> dict[str, str]:       # history -> latest label per tool
    """Latest label seen for each tool (and the ticket) in a history; failed repairs are not tool observations."""
    seen: dict[str, str] = {}                               # name -> latest label
    for entry in history:                                   # in order, so later runs overwrite earlier ones
        name, label = entry[0], entry[-1]                   # entries are (name, command, raw output, label); only name and label are read here
        if not name.startswith(REPAIR_PREFIX):              # skip failed repairs
            seen[name] = label                              # remember the label
    return seen                                             # e.g. {"ticket": "dns_fail", "dig_name": "timeout"}


def failed_repairs(history: list) -> list[str]:                                            # history -> fault ids of the repairs that failed
    """Fault ids of the repairs that failed verification, in order."""
    return [e[0][len(REPAIR_PREFIX):] for e in history if e[0].startswith(REPAIR_PREFIX)]  # the name is entry[0]; strip the prefix


def score_tests(model: CostModel, belief: np.ndarray, tools) -> list[tuple[str, float, float, float]]:  # model, belief, candidate tools -> (tool, bits, seconds, bits per second)
    """(tool, information gain in bits, expected cost in seconds, bits per second) of each tool under a belief."""
    scores = []                                                                                         # one tuple per tool
    for tool in tools:                                                                                  # each candidate test
        gain = eig(belief, model.likelihood(tool))                                                      # expected information gain
        cost = max(model.expected_test_cost(tool, belief), 1e-9)                                        # expected cost, never zero
        scores.append((tool, gain, cost, gain / cost))                                                  # gain per second
    return scores                                                                                       # in the order of tools


def best_by_ratio(model: CostModel, belief: np.ndarray, tools) -> str | None:  # model, belief, candidate tools -> the tool with the best ratio
    """The tool with the highest information gain per second of cost; the first of equals wins."""
    scores = score_tests(model, belief, tools)                                 # gain and cost of every candidate
    return max(scores, key=lambda s: s[3])[0] if scores else None              # None when there is no candidate


def cycle_choice(order: list[str], history: list, available: list[str]) -> str | None:  # fixed order, history, available tools -> next tool
    """Fixed-order choice with cycling: the least-run available tool, the first in the fixed order among equals."""
    usable = [t for t in order if t in available]                                       # keep the fixed order, drop tools that cannot run
    if not usable:                                                                      # nothing can run
        return None                                                                     # no test
    runs = Counter(entry[0] for entry in history)                                       # how many times each tool has run (the name is entry[0])
    return min(usable, key=lambda t: runs[t])                                           # min keeps the first of equal counts, which is the cheapest-first order


class BayesArm:                                             # arms A, E and E x k
    """Arms A, E and E x k: the internal belief is the exact Bayes posterior; only the stated belief or the test rule differs."""
    provider = "none"                                       # the agent costs its CPU seconds, not tokens

    def __init__(self, name: str, model: CostModel, k: float = 1.0, order: list[str] | None = None):  # arm name, cost model, power k, optional fixed order
        self.name, self.model, self.k = name, model, float(k)                                         # arm name, cost model and likelihoods, power applied to the belief
        self.order = order                                                                            # fixed test order (arm A), or None to choose by information gain per cost

    def stated_belief(self, exact: np.ndarray, history: list) -> tuple[np.ndarray, int, int]:  # exact belief, history -> belief to act on, tokens in, tokens out
        """The exact belief raised to the power k and renormalised (k = 1 is calibrated); no tokens are used."""
        return temper(exact, self.k), 0, 0                                                     # E x k changes calibration and nothing else (DESIGN 7.2)

    def next_test(self, stated: np.ndarray, history: list, available: list[str]) -> str | None:  # stated belief, history, available tools -> tool or None
        """Fixed order for arm A, otherwise the highest gain per cost under the stated belief."""
        if not available:                                                                        # no candidate test
            return None                                                                          # nothing to run
        if self.order is not None:                                                               # arm A
            return cycle_choice(self.order, history, available)                                  # cheapest first, cycling
        return best_by_ratio(self.model, stated, available)                                      # arm E and E x k


def make_arm_a(model: CostModel, order_fn=None) -> BayesArm:                                     # cost model, optional ordering function -> arm A
    """Arm A: exact belief, tests in the order of tools.arm_a.fixed_order (cheapest expected cost first), cycling."""
    if order_fn is None:                                                                         # default: Amani's function
        order_fn = importlib.import_module("tools.arm_a").fixed_order                            # imported lazily
    uniform = np.full(len(model.faults), 1.0 / len(model.faults))                                # costs are ranked under the prior belief
    cost_s = {t: model.expected_test_cost(t, uniform) for t in model.tools if model.allowed(t)}  # candidate tests only
    return BayesArm("A", model, 1.0, order=list(order_fn(cost_s)))                               # the fixed order, frozen for the whole run


def make_arm_e(model: CostModel) -> BayesArm:               # cost model -> arm E
    """Arm E: exact belief, next test by information gain per cost."""
    return BayesArm("E", model)                             # k = 1


def make_arm_ek(model: CostModel, k: float) -> BayesArm:    # cost model, power k -> arm E x k
    """Arm E x k: the exact belief raised to the power k is what the agent believes (Ex0.5, Ex2, Ex3)."""
    return BayesArm(f"Ex{k:g}", model, k)                   # 0.5 -> "Ex0.5", 2.0 -> "Ex2"


class ModelArm:                                             # arms C and D
    """Arms C and D: a belief provider (language model or Jev) states the belief; the test is chosen by gain per cost on it."""
    # The provider has .belief(ticket_text, history, order_seed=None) -> (belief over MUST_FAULTS, tokens_in, tokens_out, latency_s), where
    # ticket_text is the raw output of the ticket's user check and history is a list of (tool, command, raw output, label),
    # tests first-to-last; a repair that failed verification is one more entry ("repair_<fault_id>", description, text, "fail").
    # The labels are never shown to the models. order_seed=(incident_seed, step) makes the provider shuffle the nine options for
    # this call (the runner passes it; wants_order_seed tells it to). The latency is exposed as last_latency_s so the runner can
    # advance its clock, and the provider's last_call record (option order, seed, tokens, sampling, ...) as last_call for the step log.
    wants_order_seed = True                                 # the runner passes order_seed=(incident seed, step number) to stated_belief

    def __init__(self, name: str, belief_provider, model: CostModel, provider: str):                    # arm name, belief provider, cost model, price-list key
        self.name, self.belief_provider, self.model, self.provider = name, belief_provider, model, provider  # arm name, source, costs, price list key
        self.last_latency_s = 0.0                                                                       # seconds the latest belief call took (the runner advances the clock by it)
        self.last_call: dict = {}                                                                       # copy of the provider's record of the latest call (option order, seed, sampling, ...)

    def stated_belief(self, exact: np.ndarray, history: list, *, order_seed=None) -> tuple[np.ndarray, int, int]:  # exact belief (not shown), history, optional (incident seed, step) -> belief, tokens in, tokens out
        """Ask the provider with the ticket's raw text and (tool, command, raw output, label) entries; the exact belief is not shown."""
        short = [e for e in history if len(e) != 4]                                                     # entries that are not (tool, command, raw output, label)
        if short:                                                                                       # providers refuse (name, label) pairs, so refuse early with the cause
            raise ValueError(f"history entries must be (tool, command, raw output, label), got {short[0]!r}")  # fail loudly
        ticket_text, rest = str(history[0][2]), [tuple(e) for e in history[1:]]                         # raw ticket text, then tests and failed repairs
        if not ticket_text.strip():                                                                     # the environment gave no text
            raise ValueError(f"arm {self.name} needs the raw output of the ticket's user check (the environment's ticket_output()); it is empty")  # fail loudly
        extra = {} if order_seed is None else {"order_seed": order_seed}                                # without a seed the provider keeps its fixed option order (or refuses, if configured to)
        b, tokens_in, tokens_out, latency = self.belief_provider.belief(ticket_text, rest, **extra)     # one model call
        self.last_latency_s = float(latency)                                                            # remembered for the clock
        self.last_call = dict(getattr(self.belief_provider, "last_call", None) or {})                   # the provider's record of this call, for the step log
        b = np.asarray(b, dtype=float)                                                                  # whatever the provider returned, as a float array
        if b.shape != (len(self.model.faults),) or not np.isfinite(b).all() or (b < 0).any():           # malformed answer
            raise ValueError(f"belief provider of arm {self.name} returned an invalid belief: {b}")     # fail loudly
        return normalise(b), int(tokens_in), int(tokens_out)                                            # a proper distribution and the token counts

    def next_test(self, stated: np.ndarray, history: list, available: list[str]) -> str | None:  # stated belief, history, available tools -> tool or None
        """Highest gain per cost under the stated belief."""
        return best_by_ratio(self.model, stated, available) if available else None               # None when nothing can run


class ArmB:                                                 # the decision-tree baseline
    """Arm B: an offline cost-sensitive decision tree (repair.arm_b); its belief is the class frequencies of the node reached."""
    name = "B"                                              # arm name in the results
    provider = "none"                                       # no tokens

    def __init__(self, tree: dict, samples: list, step_fn, min_leaf: int = 5, faults: tuple[str, ...] = MUST_FAULTS):  # trained tree, training incidents, tree_step function, minimum node size, hypotheses
        self.tree, self.step_fn, self.min_leaf, self.faults = tree, step_fn, min_leaf, faults           # trained tree, tree_step function, minimum node size, hypotheses
        self._fault = np.array([faults.index(f) for _, f in samples])                                   # fault index of each training incident
        keys = {k for obs, _ in samples for k in obs}                                                   # every feature (tools and the ticket)
        self._label = {k: np.array([obs.get(k) for obs, _ in samples], dtype=object) for k in keys}     # label of each incident per feature

    def _counts(self, observed: dict[str, str]) -> np.ndarray:                                   # observed labels -> training incidents per fault at the node reached
        """Training incidents per fault among those matching the observations; forget the latest ones until a node is big enough."""
        pairs = [(k, v) for k, v in observed.items() if k in self._label]                        # observations the tree knows about
        while True:                                                                              # back off until the node is large enough
            mask = np.ones(len(self._fault), dtype=bool)                                         # start with every training incident
            for key, label in pairs:                                                             # keep those that agree with each observation
                mask &= self._label[key] == label                                                # elementwise comparison
            if int(mask.sum()) >= self.min_leaf or not pairs:                                    # large enough, or nothing left to forget
                return np.bincount(self._fault[mask], minlength=len(self.faults)).astype(float)  # class counts of the node
            pairs.pop()                                                                          # forget the most recent observation

    def stated_belief(self, exact: np.ndarray, history: list) -> tuple[np.ndarray, int, int]:  # exact belief (unused by the tree), history -> node frequencies, no tokens
        """Class frequencies of the node reached, without the faults whose repair already failed (as repair.arm_b drops them)."""
        counts = self._counts(observed_labels(history))                                        # training incidents per fault at this node
        for fault in failed_repairs(history):                                                  # a failed repair rules its cause out for good
            counts[self.faults.index(fault)] = 0.0                                             # drop it from the leaf
        total = float(counts.sum())                                                            # incidents left
        n = len(counts)                                                                        # number of hypotheses
        return (counts / total if total > 0.0 else np.full(n, 1.0 / n)), 0, 0                  # renormalise; nothing left means no opinion

    def next_test(self, stated: np.ndarray, history: list, available: list[str]) -> str | None:       # stated belief, history, available tools -> the tree's next tool or None
        """The tree's next node; None when the tree has reached a leaf or asks for a tool that cannot run."""
        step = self.step_fn(self.tree, observed_labels(history), frozenset(failed_repairs(history)))  # ("test", tool) | ("repair", ...) | ("escalate",)
        if step[0] == "test" and step[1] in available:                                                # the tree wants one more measurement
            return step[1]                                                                            # that tool
        return None                                                                                   # a leaf: the runner repairs if the belief reaches tau, else escalates


def sample_from_bank(bank_dir: str | Path, tools: list[str], faults: tuple[str, ...], n: int, seed: int) -> list:  # bank folder, tools, faults, count, seed -> training incidents
    """n training incidents from the bank's TUNING runs: a uniform fault, a random instance of it, one recorded label per tool."""
    rng = np.random.default_rng(seed)                                                                   # reproducible sampling
    labels: dict = {}                                                                                   # (instance, tool) -> recorded labels
    for r in read_runs(bank_dir):                                                                       # every recorded run
        if r["split"] == "tuning":                                                                      # tuning runs only: scoring runs must never train anything
            labels.setdefault((r["instance_id"], r["tool"]), []).append(r["label"])                     # collect the label
    instances = read_instances(bank_dir)                                                                # every instance of the bank
    by_fault = {f: [i for i in instances if i["split"] == "tuning" and i["fault_id"] == f and i.get("visible", True)  # keep only instances whose runs cover every tool
                    and all((i["instance_id"], t) in labels for t in tools)] for f in faults}           # complete visible tuning instances
    empty = [f for f, v in by_fault.items() if not v]                                                   # faults with nothing to sample
    if empty:                                                                                           # the tree cannot be trained on a fault it never saw
        raise ValueError(f"no complete tuning instance in the bank for faults {empty}")                 # name them
    samples = []                                                                                        # (observed labels, fault)
    for _ in range(n):                                                                                  # one incident per iteration
        fault = faults[int(rng.integers(len(faults)))]                                                  # uniform prior over the faults
        inst = by_fault[fault][int(rng.integers(len(by_fault[fault])))]                                 # one of its tuning instances
        obs = {TICKET: inst["ticket_label"]}                                                            # observation 0
        for t in tools:                                                                                 # one recorded run per tool
            recorded = labels[(inst["instance_id"], t)]                                                 # labels of that instance and tool
            obs[t] = recorded[int(rng.integers(len(recorded)))]                                         # a random repetition
        samples.append((obs, fault))                                                                    # one training incident
    return samples                                                                                      # n incidents


def sample_from_tables(tables: dict, tools: list[str], faults: tuple[str, ...], n: int, seed: int) -> list:  # tables, tools, faults, count, seed -> simulated training incidents
    """n training incidents simulated from the likelihood tables (estimated on tuning runs only)."""
    rng = np.random.default_rng(seed)                                                                   # reproducible sampling
    samples = []                                                                                        # (observed labels, fault)
    for _ in range(n):                                                                                  # one incident per iteration
        j = int(rng.integers(len(faults)))                                                              # uniform prior over the faults
        obs = {}                                                                                        # labels by feature
        for key, entry in [(TICKET, tables["ticket"])] + [(t, tables["tools"][t]) for t in tools]:      # ticket first, then each tool
            p = np.array(entry["p"], dtype=float)[:, j]                                                 # P(label | this fault)
            obs[key] = entry["labels"][int(rng.choice(len(p), p=p / p.sum()))]                          # draw a label
        samples.append((obs, faults[j]))                                                                # one training incident
    return samples                                                                                      # n incidents


def train_arm_b(source, cost_s: dict[str, float], tau: float, *, n_incidents: int = 2000, seed: int = 0, max_depth: int = 6,  # source, tool costs, threshold -> trained arm B
                min_leaf: int = 5, faults: tuple[str, ...] = MUST_FAULTS, train_fn=None, step_fn=None) -> ArmB:  # training size, tree limits, hypotheses and optional stand-in functions
    """Train arm B on n tuning incidents. source: a bank folder (recorded runs) or a tables dict (simulated from the tables)."""
    if train_fn is None or step_fn is None:                                                             # default: Sid Ahmed's functions
        arm_b = importlib.import_module("repair.arm_b")                                                 # imported lazily
        train_fn, step_fn = train_fn or arm_b.train_tree, step_fn or arm_b.tree_step                    # fill whichever was not given
    tools = list(cost_s)                                                                                # the candidate tests, in the caller's order: the tree may only use these
    if isinstance(source, dict):                                                                        # likelihood tables
        samples = sample_from_tables(source, tools, faults, n_incidents, seed)                          # simulate incidents
    else:                                                                                               # bank folder
        samples = sample_from_bank(source, tools, faults, n_incidents, seed)                            # resample recorded incidents
    costs = {TICKET: TICKET_COST_S, **{t: cost_s[t] for t in tools}}                                    # seconds per feature; the ticket is free and comes first
    tree = train_fn(samples, costs, tau, max_depth=max_depth, min_leaf=min_leaf)                        # ID3 with gain / cost splits
    return ArmB(tree, samples, step_fn, min_leaf, faults)                                               # wrapped as an arm
