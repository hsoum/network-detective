"""Arm B: the tree grown on a synthetic dataset whose best tree is known by hand, and the walk through it."""
import json                                                                                 # a tree must survive a JSON round trip
import pytest                                                                               # expected exceptions
from repair.arm_b import entropy, render, train_tree, tree_step                             # the code under test

FAULTS = ("A", "B", "C", "D")                                                               # four invented faults, 40 incidents each
COST = {"cheap": 1.0, "ab": 2.0, "cd": 2.0, "pricey": 100.0, "noise": 0.5}                  # seconds per test, in catalogue order


def make_samples(per_fault: int = 40) -> list:                                              # incidents: (label shown by each tool, true fault)
    rows = []                                                                               # the dataset
    for fault in FAULTS:                                                                    # every fault gets the same number of incidents
        for i in range(per_fault):                                                          # i alternates the noise label
            obs = {"cheap": "x" if fault in ("A", "B") else "y",                            # cheap: tells {A, B} from {C, D}
                   "ab": {"A": "p", "B": "q"}.get(fault, "p"),                              # ab: tells A from B, everything else looks like A
                   "cd": {"C": "p", "D": "q"}.get(fault, "p"),                              # cd: tells C from D, everything else looks like C
                   "pricey": fault.lower(),                                                 # pricey: tells all four apart, at 100 s
                   "noise": "m" if i % 2 == 0 else "n"}                                     # noise: independent of the fault
            rows.append((obs, fault))                                                       # one incident
    return rows                                                                             # 160 incidents


def paths(node: dict, so_far: tuple = ()) -> list:                                          # every root-to-leaf path as a tuple of tools
    if "tool" not in node:                                                                  # a leaf ends the path
        return [so_far]                                                                     # the tools used on the way
    return [p for child in node["children"].values() for p in paths(child, so_far + (node["tool"],))]  # all paths below


def leaves(node: dict) -> list:                                                             # every leaf of a (sub)tree
    if "tool" not in node:                                                                  # a leaf
        return [node]                                                                       # itself
    return [leaf for child in node["children"].values() for leaf in leaves(child)]          # the leaves of each child


def test_entropy_of_known_tables():                                                         # bits, by hand
    assert entropy({"a": 5, "b": 5}) == pytest.approx(1.0)                                  # a fair coin
    assert entropy({"a": 4}) == 0.0                                                         # a pure table
    assert entropy({"a": 1, "b": 1, "c": 1, "d": 1}) == pytest.approx(2.0)                  # four equal classes
    assert entropy({}) == 0.0                                                               # nothing at all


def test_known_best_tree():                                                                 # gain / cost picks cheap, then ab or cd; leaves are pure
    tree = train_tree(make_samples(), COST, tau=0.9)                                        # grow
    root = tree["root"]                                                                     # top node
    assert root["tool"] == "cheap"                                                          # 1 bit for 1 s beats 0.81 bit for 2 s and 2 bits for 100 s
    assert set(root["children"]) == {"x", "y"}                                              # one branch per label
    assert root["children"]["x"]["tool"] == "ab"                                            # inside {A, B} only ab helps cheaply
    assert root["children"]["y"]["tool"] == "cd"                                            # inside {C, D} only cd helps cheaply
    assert root["children"]["x"]["children"]["p"]["freq"] == {"A": 40}                      # leaf: all A
    assert root["children"]["x"]["children"]["q"]["freq"] == {"B": 40}                      # leaf: all B
    assert root["children"]["y"]["children"]["p"]["freq"] == {"C": 40}                      # leaf: all C
    assert root["children"]["y"]["children"]["q"]["freq"] == {"D": 40}                      # leaf: all D
    assert "noise" not in {t for p in paths(root) for t in p}                               # a test without information is never used


def test_cost_changes_the_tree():                                                           # the same data, but the perfect test is now cheap
    cheap_pricey = dict(COST, pricey=0.1)                                                   # 2 bits for 0.1 s: 20 bits/s beats everything
    tree = train_tree(make_samples(), cheap_pricey, tau=0.9)                                # grow
    assert tree["root"]["tool"] == "pricey"                                                 # first test is now the perfect one
    assert len(leaves(tree["root"])) == 4                                                   # one pure leaf per fault, depth 1


def test_free_test_goes_first():                                                            # a cost of 0 (the ticket) is not a division by zero
    samples = [(dict(obs, ticket="t1" if f in ("A", "B") else "t2"), f) for obs, f in make_samples()]  # add a free pseudo-test
    tree = train_tree(samples, dict(COST, ticket=0.0), tau=0.9)                             # price it at zero
    assert tree["root"]["tool"] == "ticket"                                                 # information for nothing is taken first


def test_tau_stops_splitting():                                                             # a node that is sure enough becomes a leaf
    obs = [({"t": "a"}, "A")] * 95 + [({"t": "b"}, "B")] * 5                                # 95% A
    assert "tool" not in train_tree(obs, {"t": 1.0}, tau=0.9)["root"]                       # 0.95 >= 0.9: no test needed
    assert train_tree(obs, {"t": 1.0}, tau=0.99)["root"]["tool"] == "t"                     # 0.95 < 0.99: split, B's leaf has exactly 5 incidents


def test_min_leaf_blocks_a_split_with_a_tiny_branch():                                      # every leaf needs min_leaf incidents
    rows = [({"g": "a", "h": "a"}, "A")] * 50                                               # A: g=a, h=a
    rows += [({"g": "b", "h": "b"}, "B")] * 47 + [({"g": "c", "h": "b"}, "B")] * 3          # B: g is b for 47 and c for 3 (rare), h is always b
    cost = {"g": 1.0, "h": 10.0}                                                            # g is cheaper, but one of its branches has 3 incidents
    assert train_tree(rows, cost, tau=0.99, min_leaf=5)["root"]["tool"] == "h"              # g is not admissible, h is
    assert train_tree(rows, cost, tau=0.99, min_leaf=3)["root"]["tool"] == "g"              # with a lower bar g is back
    assert all(leaf["n"] >= 5 for leaf in leaves(train_tree(rows, cost, tau=0.99, min_leaf=5)["root"]))  # the bar holds for every leaf


def caterpillar() -> tuple[list, dict]:                                                     # eight faults; tool Ti isolates fault Fi from the rest
    faults = [f"F{i}" for i in range(1, 9)]                                                 # F1 .. F8
    rows = [({f"T{j}": ("hit" if j == i else "miss") for j in range(1, 9)}, f"F{i}")        # tool Tj shows "hit" only for fault Fj
            for i in range(1, 9) for _ in range(10)]                                        # ten incidents per fault
    return rows, {f"T{j}": 1.0 for j in range(1, 9)}                                        # equal costs: the first tool in the list wins ties


def test_depth_limit_and_no_tool_twice():                                                   # max_depth bounds every path, tools never repeat
    rows, cost = caterpillar()                                                              # needs seven tests to separate everything
    full = train_tree(rows, cost, tau=1.0, max_depth=6)                                     # the default depth
    assert max(len(p) for p in paths(full["root"])) == 6                                    # cut at six tests
    short = train_tree(rows, cost, tau=1.0, max_depth=3)                                    # a shallower tree
    assert max(len(p) for p in paths(short["root"])) == 3                                   # cut at three tests
    for tree in (full, short):                                                              # on both trees
        assert all(len(set(p)) == len(p) for p in paths(tree["root"]))                      # no tool twice on a path


def test_node_counts_add_up_and_json_round_trip():                                          # bookkeeping of the structure
    tree = train_tree(make_samples(), COST, tau=0.9)                                        # grow
    def check(node):                                                                        # recursive invariant
        assert sum(node["freq"].values()) == node["n"]                                      # counts add up to the node's size
        if "tool" in node:                                                                  # internal node
            assert sum(c["n"] for c in node["children"].values()) == node["n"]              # children partition the node
            for child in node["children"].values():                                         # and so on down
                check(child)                                                                # recurse
    check(tree["root"])                                                                     # whole tree
    assert json.loads(json.dumps(tree)) == tree                                             # plain JSON data
    assert train_tree(make_samples(), COST, tau=0.9) == tree                                # same input, same tree


def test_bad_input_is_refused():                                                            # fail loudly
    with pytest.raises(ValueError):                                                         # no samples
        train_tree([], COST, tau=0.9)                                                       # nothing to grow from
    with pytest.raises(ValueError):                                                         # tau outside (0, 1]
        train_tree(make_samples(), COST, tau=1.5)                                           # impossible threshold
    with pytest.raises(ValueError):                                                         # a tool in the samples without a price
        train_tree(make_samples(), {"cheap": 1.0}, tau=0.9)                                 # ab, cd, pricey, noise have no cost


# ---- the walk, on a hand-made tree (so each rule is tested alone) -----------------------------------------------
HAND = {"version": 1, "tau": 0.6, "root": {                                                 # root counts: A 70, B 30
    "n": 100, "freq": {"A": 70, "B": 30}, "tool": "t1", "children": {                       # the root: test t1, one branch per label
        "x": {"n": 50, "freq": {"A": 30, "B": 20}},                                         # leaf: A 0.6
        "y": {"n": 50, "freq": {"A": 40, "B": 10}, "tool": "t2", "children": {              # internal node: A 0.8
            "p": {"n": 25, "freq": {"A": 25}},                                              # leaf: pure A
            "q": {"n": 25, "freq": {"A": 15, "B": 10}}}}}}}                                 # leaf: A 0.6


def test_walk_asks_for_the_next_test():                                                     # internal node, test not run yet
    assert tree_step(HAND, {}, frozenset()) == ("test", "t1")                               # nothing observed: the root's test
    assert tree_step(HAND, {"t1": "y"}, frozenset()) == ("test", "t2")                      # t1 seen, next node's test


def test_walk_repairs_at_a_leaf_when_sure_enough():                                         # share >= tau
    assert tree_step(HAND, {"t1": "y", "t2": "p"}, frozenset()) == ("repair", "A", 1.0)     # pure leaf
    assert tree_step(HAND, {"t1": "x"}, frozenset()) == ("repair", "A", 0.6)                # 0.6 >= 0.6 counts as sure enough
    assert tree_step(HAND, {"t1": "x", "t2": "q", "extra": "z"}, frozenset())[:2] == ("repair", "A")  # unused observations are ignored


def test_walk_escalates_below_tau():                                                        # share < tau
    low = dict(HAND, tau=0.65)                                                              # same tree, stricter threshold
    assert tree_step(low, {"t1": "x"}, frozenset()) == ("escalate",)                        # 0.6 < 0.65


def test_unseen_label_uses_the_nodes_own_counts():                                          # documented rule: stop there, treat the node as a leaf
    assert tree_step(HAND, {"t1": "never-seen"}, frozenset()) == ("repair", "A", 0.7)       # root counts: A 70 of 100
    assert tree_step(HAND, {"t1": "y", "t2": "never-seen"}, frozenset()) == ("repair", "A", 0.8)  # node y: A 40 of 50
    assert tree_step(dict(HAND, tau=0.75), {"t1": "never-seen"}, frozenset()) == ("escalate",)  # 0.7 < 0.75


def test_excluded_faults_are_removed_and_the_rest_renormalised():                           # failed repairs shift the decision
    assert tree_step(HAND, {"t1": "x"}, frozenset({"A"})) == ("repair", "B", 1.0)           # only B is left in the leaf
    assert tree_step(HAND, {"t1": "y", "t2": "q"}, frozenset({"B"})) == ("repair", "A", 1.0)  # B removed, A is all that remains
    assert tree_step(HAND, {"t1": "x"}, frozenset({"A", "B"})) == ("escalate",)             # nothing left to try
    assert tree_step(HAND, {"t1": "y", "t2": "p"}, frozenset({"A"})) == ("escalate",)       # the leaf only knew A
    assert tree_step(HAND, {"t1": "x"}, frozenset({"Z"})) == ("repair", "A", 0.6)           # excluding an unknown fault changes nothing


def test_walk_on_a_trained_tree():                                                          # train, then walk the whole way
    tree = train_tree(make_samples(), COST, tau=0.9)                                        # the known best tree
    assert tree_step(tree, {}, frozenset()) == ("test", "cheap")                            # first test
    assert tree_step(tree, {"cheap": "y"}, frozenset()) == ("test", "cd")                   # branch y asks for cd
    assert tree_step(tree, {"cheap": "y", "cd": "q"}, frozenset()) == ("repair", "D", 1.0)  # D is certain
    assert tree_step(tree, {"cheap": "y", "cd": "q"}, frozenset({"D"})) == ("escalate",)    # D failed, the leaf knows nothing else


def test_render_shows_every_test_and_leaf():                                                # the text view used in the report
    text = render(train_tree(make_samples(), COST, tau=0.9))                                # printable tree
    assert text.splitlines()[0].startswith("cheap?")                                        # first line is the root test
    assert text.count("->") == 4                                                            # four leaves
    assert "ab?" in text and "cd?" in text                                                  # both second-level tests appear
