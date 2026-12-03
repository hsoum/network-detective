"""Arm B (DESIGN section 7.2): a decision tree grown by information gain per second of cost, and the walk that uses it."""

from __future__ import annotations                                                          # type hints may name classes defined below
import math                                                                                 # log2 for the entropy in bits
from collections import Counter                                                             # class counts

MIN_COST_S = 1e-6                                                                           # a free test (cost 0, e.g. the ticket) is priced at this, so gain / cost stays finite and wins
MIN_GAIN_BITS = 1e-9                                                                        # a smaller gain is rounding noise, not information
TIE = 1e-12                                                                                 # scores closer than this are a tie; the tool earlier in cost_s wins
TREE_VERSION = 1                                                                            # layout of the dictionary train_tree returns


def entropy(counts: dict[str, int]) -> float:                                               # uncertainty of a table of class counts
    """Shannon entropy in bits of the class frequencies in `counts` (0 for an empty or pure table)."""
    n = sum(counts.values())                                                                # samples in the table
    return -sum(c / n * math.log2(c / n) for c in counts.values() if c > 0) if n else 0.0   # sum of -p log2 p


def best_split(samples: list, rows: list[int], cost_s: dict[str, float], used: frozenset[str], min_leaf: int):  # the tool to test next
    """(tool, {label: rows}) with the highest gain / cost among tools not used on this path, or None when no split gains anything."""
    base = entropy(Counter(samples[i][1] for i in rows))                                    # uncertainty before the test
    best = None                                                                             # (score, tool, groups) of the best candidate so far
    for tool in cost_s:                                                                     # in catalogue order, so ties go to the earlier tool
        if tool in used:                                                                    # no tool twice on one path
            continue                                                                        # skip it
        groups: dict[str, list[int]] = {}                                                   # label -> the rows that show it
        for i in rows:                                                                      # sort the node's samples by what the tool showed
            groups.setdefault(samples[i][0][tool], []).append(i)                            # one group per label
        if len(groups) < 2 or min(len(g) for g in groups.values()) < min_leaf:              # useless, or it would make a leaf with too few samples
            continue                                                                        # not admissible
        after = sum(len(g) / len(rows) * entropy(Counter(samples[i][1] for i in g)) for g in groups.values())  # expected uncertainty left
        gain = base - after                                                                 # information the test brings, in bits
        if gain <= MIN_GAIN_BITS:                                                           # nothing learned
            continue                                                                        # not worth a test
        score = gain / max(cost_s[tool], MIN_COST_S)                                        # bits per second
        if best is None or score > best[0] + TIE:                                           # strictly better than the best so far
            best = (score, tool, groups)                                                    # remember it
    return None if best is None else (best[1], best[2])                                     # drop the score


def grow(samples: list, rows: list[int], cost_s: dict[str, float], tau: float, max_depth: int, min_leaf: int,  # samples, the node's rows, prices, threshold, limits, tools used so far
         used: frozenset[str] = frozenset()) -> dict:                                       # one node and, below it, the rest of the tree
    """A node holds its class counts; it gets a tool and children only if a split is allowed and worth it."""
    counts = Counter(samples[i][1] for i in rows)                                           # how many incidents of each fault reached this node
    node = {"n": len(rows), "freq": dict(sorted(counts.items()))}                           # every node keeps its counts: the leaf rule and the unseen-label rule use them
    if max(counts.values()) / len(rows) >= tau or len(used) >= max_depth:                   # sure enough, or as deep as allowed
        return node                                                                         # stop here: a leaf
    split = best_split(samples, rows, cost_s, used, min_leaf)                               # which test to run next
    if split is None:                                                                       # no admissible split has positive gain
        return node                                                                         # stop here: a leaf
    tool, groups = split                                                                    # the chosen tool and the samples per label
    node["tool"] = tool                                                                     # the test of this node
    node["children"] = {label: grow(samples, group, cost_s, tau, max_depth, min_leaf, used | {tool})  # one subtree per label seen in training
                        for label, group in sorted(groups.items())}                         # labels in alphabetical order, for stable output
    return node                                                                             # internal node


def train_tree(samples: list[tuple[dict[str, str], str]], cost_s: dict[str, float], tau: float,  # samples, prices in seconds, threshold, limits
               max_depth: int = 6, min_leaf: int = 5) -> dict:                              # ID3 with split = information gain / cost
    """Grow the tree from (labels seen per tool, true fault) incidents; the result is plain JSON-serialisable data."""
    if not samples:                                                                         # nothing to learn from
        raise ValueError("train_tree needs at least one sample")                            # fail loudly
    if not 0.0 < tau <= 1.0:                                                                # a share of the incidents
        raise ValueError(f"tau must be in (0, 1], got {tau}")                               # fail loudly
    no_cost = sorted({tool for obs, _ in samples for tool in obs} - set(cost_s))            # tools seen in the samples that have no price
    if no_cost:                                                                             # gain / cost is undefined for them
        raise ValueError(f"no cost_s for tools {no_cost}")                                  # fail loudly
    absent = [tool for tool in cost_s if any(tool not in obs for obs, _ in samples)]        # priced tools that some sample lacks
    if absent:                                                                              # incomplete incidents cannot be split
        raise ValueError(f"some samples have no label for tools {absent}")                  # fail loudly
    root = grow(samples, list(range(len(samples))), cost_s, tau, max_depth, min_leaf)       # all samples start at the root
    return {"version": TREE_VERSION, "tau": tau, "max_depth": max_depth, "min_leaf": min_leaf,  # settings the walk and the reader need
            "n_samples": len(samples), "tools": list(cost_s), "root": root}                 # the data the tree was grown from, and the tree


def tree_step(tree: dict, observed: dict[str, str], excluded: frozenset[str]) -> tuple:     # what arm B does next
    """("test", tool) | ("repair", fault, share) | ("escalate",).

    Walk from the root with the labels in `observed`. At a node whose tool has not been run, ask for it.
    At a leaf, drop the faults in `excluded` (repairs that already failed), renormalise the counts, and repair
    the most frequent fault if its share reaches tau, else escalate. A label never seen at a node in training
    stops the walk there: that node's own class counts are used as if it were a leaf."""
    node = tree["root"]                                                                     # start at the top
    while "tool" in node:                                                                   # internal nodes carry a tool
        tool = node["tool"]                                                                 # the test this node asks for
        if tool not in observed:                                                            # not run yet
            return ("test", tool)                                                           # ask the agent to run it
        child = node["children"].get(observed[tool])                                        # follow the branch of the label it showed
        if child is None:                                                                   # a label training never produced at this node
            break                                                                           # stop here and use this node's counts
        node = child                                                                        # go down one level
    freq = {fault: c for fault, c in node["freq"].items() if fault not in excluded}         # counts without the faults already ruled out
    total = sum(freq.values())                                                              # incidents left
    if total == 0:                                                                          # everything this leaf knew has failed
        return ("escalate",)                                                                # hand over to a human
    best = max(sorted(freq), key=freq.get)                                                  # most frequent fault; ties go to the alphabetically first
    share = freq[best] / total                                                              # its renormalised frequency
    return ("repair", best, share) if share >= tree["tau"] else ("escalate",)               # sure enough, or give up


def render(tree: dict) -> str:                                                              # the tree as indented text, for the report and the defence
    """One line per node: the test and its labels, then at each leaf the fault shares."""
    lines: list[str] = []                                                                   # output lines

    def walk(node: dict, indent: int) -> None:                                              # print one node and everything below it
        shares = ", ".join(f"{f} {c / node['n']:.2f}" for f, c in sorted(node["freq"].items(), key=lambda kv: -kv[1]))  # fault shares, largest first
        if "tool" not in node:                                                              # a leaf
            lines.append(f"{'  ' * indent}-> [{shares}] n={node['n']}")                     # its counts
            return                                                                          # nothing below
        lines.append(f"{'  ' * indent}{node['tool']}?  n={node['n']}")                      # the test of this node
        for label, child in node["children"].items():                                       # each branch
            lines.append(f"{'  ' * (indent + 1)}{label}")                                   # the label that leads there
            walk(child, indent + 2)                                                         # the subtree

    walk(tree["root"], 0)                                                                   # from the top
    return "\n".join(lines)                                                                 # one string
