"""Arms: A cycles a fixed order, E chooses by gain per cost, E x k tempers, B wraps the tree, ModelArm wraps a belief provider."""

import gzip                                                                                             # a hand-made bank
import json                                                                                             # and its files
import sys                                                                                              # stub modules go into sys.modules
import types                                                                                            # build stub modules
import numpy as np                                                                                      # beliefs
import pytest                                                                                           # fixtures, raises
from agent.arms import (ArmB, BayesArm, ModelArm, best_by_ratio, cycle_choice, failed_repairs, make_arm_a, make_arm_e, make_arm_ek,  # under test
                        observed_labels, sample_from_bank, sample_from_tables, score_tests, train_arm_b)  # more of it
from agent.belief import eig, temper                                                                    # reference arithmetic
from contracts import MUST_FAULTS                                                                       # fault order
from agent_synth import TOOLS, FakeProvider, build_world, make_model                                    # synthetic world, model and belief provider

N = len(MUST_FAULTS)                                         # nine faults
F0, F1, F2 = MUST_FAULTS[0], MUST_FAULTS[1], MUST_FAULTS[2]  # three faults used below


@pytest.fixture(scope="module")                             # built once for the whole module
def world(tmp_path_factory):                                # synthetic bank, matrix, tables and calibration
    """One synthetic world for the whole module."""
    return build_world(tmp_path_factory.mktemp("world"))    # bank, matrix, tables and calibration


@pytest.fixture(scope="module")                             # built once for the whole module
def model(world):                                           # the cost model over it
    """The cost model over it."""
    return make_model(world)                                # frozen constants, R2


def uniform() -> np.ndarray:                                # no arguments -> the prior belief
    """The prior belief."""
    return np.full(N, 1.0 / N)                              # equal mass on every fault


def entry(name: str, label: str, output: str | None = None) -> tuple:                                 # name, label, optional raw text -> a history entry
    """A history entry in the shape the runner keeps: (name, command, raw output, label)."""
    return (name, f"run {name}", output if output is not None else f"{name} printed {label}", label)  # command and text are invented


def test_history_helpers():                                                                             # observed_labels and failed_repairs read name and label only
    history = [entry("ticket", "dns_fail"), entry("dig_name", "timeout"), entry("dig_name", "ok"), entry("repair_" + F0, "fail"), entry("ping_web", "loss")]  # a history
    assert observed_labels(history) == {"ticket": "dns_fail", "dig_name": "ok", "ping_web": "loss"}     # latest label per tool, no repairs
    assert failed_repairs(history) == [F0]                                                              # fault ids of failed repairs
    pairs = [("ticket", "dns_fail"), ("dig_name", "timeout"), ("repair_" + F0, "fail")]                 # the helpers read only name (first) and label (last)
    assert observed_labels(pairs) == {"ticket": "dns_fail", "dig_name": "timeout"} and failed_repairs(pairs) == [F0]  # so (name, label) pairs work too


def test_cycle_choice_follows_the_order_then_starts_over():   # the fixed order cycles: first not-yet-used, then start over
    order = ["a", "b", "c"]                                   # cheapest first
    history = []                                              # nothing run yet
    picks = []                                                # tools chosen in turn
    for _ in range(7):                                        # more than two rounds
        pick = cycle_choice(order, history, ["a", "b", "c"])  # next test
        picks.append(pick)                                    # remember
        history.append(entry(pick, "ok"))                     # it ran
    assert picks == ["a", "b", "c", "a", "b", "c", "a"]       # first not-yet-used, cycling


def test_cycle_choice_skips_tools_that_cannot_run_and_handles_none():       # tools that cannot run are skipped, and nothing to run gives None
    assert cycle_choice(["a", "b", "c"], [], ["b", "c"]) == "b"             # a is not available
    assert cycle_choice(["a", "b"], [entry("b", "ok")], ["a", "b"]) == "a"  # least-run first
    assert cycle_choice(["a", "b"], [], []) is None                         # nothing can run
    assert cycle_choice(["a"], [], ["z"]) is None                           # none of the order's tools is available


def test_arm_a_uses_fixed_order_from_the_other_package_ranked_by_prior_cost(model):                     # arm A ranks tools by prior cost with the other package's function
    seen = {}                                                                                           # what the stub received
    def fixed_order(cost_s):                                                                            # stands in for tools.arm_a.fixed_order
        seen.update(cost_s)                                                                             # remember the argument
        return sorted(cost_s, key=lambda t: cost_s[t])                                                  # ascending cost
    arm = make_arm_a(model, order_fn=fixed_order)                                                       # build arm A
    assert set(seen) == {t for t in model.tools if model.allowed(t)}                                    # candidate tests only
    assert seen["resolv_conf"] == pytest.approx(model.expected_test_cost("resolv_conf", uniform()))     # costs under the prior
    assert arm.name == "A" and arm.provider == "none" and arm.order == sorted(seen, key=lambda t: seen[t])  # cheapest first
    cheapest = arm.order[0]                                                                             # the first test
    assert arm.next_test(uniform(), [entry("ticket", "slow")], list(model.tools)) == cheapest           # starts at the cheapest
    stated, tin, tout = arm.stated_belief(uniform(), [])                                                # exact belief, no tokens
    assert np.array_equal(stated, uniform()) and (tin, tout) == (0, 0)                                  # unchanged


def test_arm_a_imports_tools_arm_a_lazily_when_no_function_is_given(model, monkeypatch):                # arm A imports tools.arm_a by itself when no function is given
    stub = types.ModuleType("tools.arm_a")                                                              # Amani's module, stubbed
    stub.fixed_order = lambda cost_s: sorted(cost_s, reverse=True)                                      # a distinctive order
    monkeypatch.setitem(sys.modules, "tools.arm_a", stub)                                               # visible to importlib
    assert make_arm_a(model).order == sorted((t for t in model.tools if model.allowed(t)), reverse=True)  # the stub decided


def test_arm_e_picks_the_highest_gain_per_second(model):                                               # arm E runs the highest gain per second
    b = np.zeros(N)                                                                                    # a belief split between a DNS fault and the routing fault
    b[0], b[5] = 0.5, 0.5                                                                              # dns_service_down vs ospf_neighbor_missing
    arm = make_arm_e(model)                                                                            # arm E
    scores = [(t, eig(b, model.likelihood(t)) / model.expected_test_cost(t, b)) for t in model.tools]  # brute force
    best = max(scores, key=lambda s: s[1])[0]                                                          # the highest ratio
    assert arm.next_test(b, [], list(model.tools)) == best                                             # E chooses it
    assert best_by_ratio(model, b, []) is None and arm.next_test(b, [], []) is None                    # no candidates, no test


def test_score_tests_reports_gain_cost_and_ratio(model):                 # score_tests reports gain, cost and their ratio
    b = uniform()                                                        # prior
    for tool, gain, cost, ratio in score_tests(model, b, model.tools):   # each tool
        assert gain == pytest.approx(eig(b, model.likelihood(tool)))     # information gain
        assert cost == pytest.approx(model.expected_test_cost(tool, b))  # expected cost
        assert ratio == pytest.approx(gain / cost)                       # gain per second


def test_arm_e_is_exact_and_ek_arms_temper_the_exact_belief(model):        # E acts on the exact belief, the Ex arms on its power k
    b = np.array([0.5, 0.3, 0.2] + [0.0] * (N - 3))                        # an exact belief
    assert np.array_equal(make_arm_e(model).stated_belief(b, [])[0], b)    # E acts on the exact belief
    assert make_arm_e(model).stated_belief(b, [])[0] is not b              # but never aliases it
    for k, name in ((0.5, "Ex0.5"), (2.0, "Ex2"), (3.0, "Ex3")):           # the three manipulated arms
        arm = make_arm_ek(model, k)                                        # build
        assert arm.name == name and arm.provider == "none"                 # naming as in StepRecord
        assert arm.stated_belief(b, [])[0] == pytest.approx(temper(b, k))  # b^k renormalised


def test_ek_arms_choose_by_ratio_on_the_stated_belief(model):                                           # the Ex arms choose on the stated belief
    b = np.zeros(N)                                                                                     # exact belief split between two faults
    b[0], b[1] = 0.6, 0.4                                                                               # dns_service_down vs host_incorrect_dns
    arm = make_arm_ek(model, 3.0)                                                                       # overconfident
    stated = arm.stated_belief(b, [])[0]                                                                # what it believes
    assert arm.next_test(stated, [], list(model.tools)) == best_by_ratio(model, stated, list(model.tools))  # chooses on the stated belief


def test_model_arm_passes_ticket_text_and_four_tuples_and_reports_tokens_and_latency(model):            # ModelArm hands over the ticket's raw text and 4-tuples, and reports tokens and latency
    raw = [3.0, 1.0, 1.0] + [0.0] * (N - 3)                                                             # an unnormalised belief from a model
    provider = FakeProvider(raw)                                                                        # the stub
    arm = ModelArm("C", provider, model, "anthropic")                                                   # arm C
    history = [("ticket", "user check", "RAW TICKET TEXT", "dns_fail"), ("dig_name", "dig +tries=1 web99.local", "no servers could be reached", "timeout"),  # ticket, one test, one failed repair
               ("repair_" + F0, "apply it", "the user check still fails", "fail")]                      # ticket, a test, a failed repair
    stated, tin, tout = arm.stated_belief(uniform(), history)                                           # one call
    assert provider.calls == [("RAW TICKET TEXT", [history[1], history[2]])]                            # the ticket's raw text, then (tool, command, raw output, label) entries
    assert stated == pytest.approx(np.array(raw) / 5.0) and (tin, tout) == (1200, 80)                   # normalised, tokens passed on
    assert arm.last_latency_s == 2.5 and arm.provider == "anthropic" and arm.name == "C"                # latency exposed for the clock


def test_model_arm_refuses_label_only_history_and_an_empty_ticket_text(model):                          # label-only history and an empty ticket text are refused
    arm = ModelArm("C", FakeProvider(uniform()), model, "anthropic")                                    # arm C
    with pytest.raises(ValueError, match="raw output of the ticket"):                                   # the environment gave no ticket text
        arm.stated_belief(uniform(), [("ticket", "user check", "", "dns_fail")])                        # empty
    with pytest.raises(ValueError, match=r"\(tool, command, raw output, label\)"):                      # (name, label) pairs carry no evidence text
        arm.stated_belief(uniform(), [("ticket", "user check", "text", "dns_fail"), ("dig_name", "timeout")])  # a pair


def test_model_arm_rejects_malformed_beliefs(model):                                                    # malformed beliefs are rejected
    for bad in ([0.5, 0.5], [-1.0] + [1.0] * (N - 1), [float("nan")] * N):                              # wrong length, negative entry, NaN
        with pytest.raises(ValueError, match="invalid belief"):                                         # fail loudly
            ModelArm("C", FakeProvider(bad), model, "anthropic").stated_belief(uniform(), [("ticket", "user check", "text", "slow")])  # asks


def test_model_arm_chooses_tests_by_ratio_on_the_stated_belief(model):                                  # ModelArm chooses tests by ratio on the stated belief
    arm = ModelArm("D", FakeProvider(uniform()), model, "jev")                                          # arm D
    assert arm.next_test(uniform(), [], list(model.tools)) == best_by_ratio(model, uniform(), list(model.tools))  # same rule as E
    assert arm.next_test(uniform(), [], []) is None                                                     # no candidates


# ---- arm B -------------------------------------------------------------------------------------------------
def tree_samples() -> list:                                                                             # no arguments -> training incidents with a clean split
    """Training incidents with a clean split: the lookup separates F0 from F1, both give the same ticket."""
    return ([({"ticket": "dns_fail", "dig_name": "timeout"}, F0)] * 6 + [({"ticket": "dns_fail", "dig_name": "ok"}, F1)] * 6  # two faults
            + [({"ticket": "slow", "dig_name": "ok"}, F2)] * 2)                                         # a rare third one (below min_leaf)


def test_arm_b_belief_is_the_class_frequency_of_the_node_reached(model):                                # arm B's belief is the class frequency of the node reached
    arm = ArmB({}, tree_samples(), lambda *a: ("escalate",), min_leaf=5)                                # a tree stub is not needed for the belief
    root = arm.stated_belief(uniform(), [entry("ticket", "dns_fail")])[0]                               # after the ticket
    assert root[:2] == pytest.approx([0.5, 0.5]) and root.sum() == pytest.approx(1.0)                   # six incidents of each
    leaf = arm.stated_belief(uniform(), [entry("ticket", "dns_fail"), entry("dig_name", "timeout")])[0]  # after the lookup
    assert leaf[0] == pytest.approx(1.0)                                                                # every matching incident was fault 0
    backed_off = arm.stated_belief(uniform(), [entry("ticket", "slow")])[0]                             # only two incidents match: below min_leaf
    assert backed_off[:3] == pytest.approx([6 / 14, 6 / 14, 2 / 14])                                    # forgets the ticket and uses the whole training set


def test_arm_b_drops_the_faults_whose_repair_failed_as_the_tree_package_does(model):                    # arm B drops the faults whose repair failed, as the tree package does
    arm = ArmB({}, tree_samples(), lambda *a: ("escalate",), min_leaf=5)                                # stub
    before = arm.stated_belief(uniform(), [entry("ticket", "dns_fail")])[0]                             # 0.5 / 0.5 between fault 0 and fault 1
    assert before[:2] == pytest.approx([0.5, 0.5])                                                      # the setup
    after = arm.stated_belief(uniform(), [entry("ticket", "dns_fail"), entry("repair_" + F0, "fail")])[0]  # the repair of fault 0 failed
    assert after[0] == 0.0 and after[1] == pytest.approx(1.0)                                           # fault 0 is out, the rest renormalised (repair.arm_b.tree_step semantics)
    leaf_only_f0 = [entry("ticket", "dns_fail"), entry("dig_name", "timeout"), entry("repair_" + F0, "fail")]  # the leaf knew only fault 0, and it failed
    assert arm.stated_belief(uniform(), leaf_only_f0)[0] == pytest.approx(uniform())                    # nothing left to believe: no opinion, never a crash


def test_arm_b_asks_the_tree_for_the_next_test_and_stops_at_a_leaf(model):                         # arm B asks the tree for its next node and stops at a leaf
    script = [("test", "dig_name"), ("test", "tc_services"), ("repair", F0, 0.97), ("escalate",)]  # what the tree says in turn
    seen = []                                                                                      # arguments of tree_step
    def step_fn(tree, observed, excluded):                                                         # stands in for repair.arm_b.tree_step
        seen.append((tree, dict(observed), excluded))                                              # remember
        return script.pop(0)                                                                       # scripted answer
    arm = ArmB({"tree": 1}, tree_samples(), step_fn)                                               # arm B
    history = [entry("ticket", "dns_fail")]                                                        # after the ticket
    available = [t for t in model.tools if t != "ping_web"]                                        # ping is not available
    assert arm.next_test(uniform(), history, available) == "dig_name"                              # the tree's next node
    assert seen[0] == ({"tree": 1}, {"ticket": "dns_fail"}, frozenset())                           # tree, observations, faults already ruled out (none yet)
    assert arm.next_test(uniform(), history, ["ping_web"]) is None                                 # asked for a tool that cannot run
    assert arm.next_test(uniform(), history + [entry("repair_" + F0, "fail")], available) is None  # a leaf: repair or escalate is the runner's decision
    assert seen[-1][2] == frozenset({F0})                                                          # excluded = the faults whose repair failed, as repair.arm_b documents
    assert arm.next_test(uniform(), history, available) is None                                    # an escalate verdict
    assert arm.name == "B" and arm.provider == "none"                                              # naming


def test_sample_from_bank_draws_tuning_incidents_with_one_label_per_tool(world, model):   # training incidents come from tuning runs, one label per tool
    tools = [t for t in model.tools if model.allowed(t)]                                  # candidate tests
    samples = sample_from_bank(world["bank"], tools, model.faults, 2000, seed=1)          # the default size
    assert len(samples) == 2000                                                           # 2,000 tuning incidents
    for obs, fault in samples[:50]:                                                       # look at some
        assert fault in MUST_FAULTS and set(obs) == {"ticket", *tools}                    # a ticket and exactly one label per tool
        assert all(obs[t] in TOOLS[t][0] for t in tools)                                  # a label the tool can print
    counts = np.bincount([MUST_FAULTS.index(f) for _, f in samples], minlength=N)         # incidents per fault
    assert counts.min() > 150 and counts.max() < 300                                      # uniform prior over the nine faults
    assert samples == sample_from_bank(world["bank"], tools, model.faults, 2000, seed=1)  # reproducible
    assert samples != sample_from_bank(world["bank"], tools, model.faults, 2000, seed=2)  # but seed-dependent


def test_sample_from_bank_never_uses_scoring_runs(tmp_path):                                            # scoring runs never reach the tree
    bank = tmp_path / "bank"                                                                            # folder
    bank.mkdir()                                                                                        # create
    base = {"fault_id": "f", "ticket_pc": "pc", "visible": True, "ticket_label": "slow"}                # shared fields
    inst = [dict(base, instance_id="tun", split="tuning", seed=1), dict(base, instance_id="sco", split="scoring", seed=1001)]  # one of each split
    runs = [{"instance_id": "tun", "split": "tuning", "tool": "t", "rep": r, "label": "ok"} for r in range(5)]  # tuning labels: ok
    runs += [{"instance_id": "sco", "split": "scoring", "tool": "t", "rep": r, "label": "bad"} for r in range(5)]  # scoring labels: bad
    (bank / "instances.jsonl").write_text("".join(json.dumps(i) + "\n" for i in inst), encoding="utf-8")  # instances
    with gzip.open(bank / "runs.jsonl.gz", "wt", encoding="utf-8") as f:                                # runs
        f.writelines(json.dumps(r) + "\n" for r in runs)                                                # one line each
    samples = sample_from_bank(bank, ["t"], ("f",), 200, seed=0)                                        # sample
    assert {obs["t"] for obs, _ in samples} == {"ok"}                                                   # scoring runs never reach the tree
    with pytest.raises(ValueError, match="no complete tuning instance"):                                # a fault without tuning data cannot be trained
        sample_from_bank(bank, ["t"], ("f", "g"), 10, seed=0)                                           # fault g is not in the bank


def test_sample_from_tables_follows_the_likelihoods(world, model):                                      # simulated incidents follow the likelihood tables
    tools = [t for t in model.tools if model.allowed(t)]                                                # candidate tests
    samples = sample_from_tables(world["tables_dict"], tools, model.faults, 3000, seed=4)               # simulated incidents
    assert len(samples) == 3000 and all(set(obs) == {"ticket", *tools} for obs, _ in samples[:20])      # right shape
    j = MUST_FAULTS.index("host_incorrect_dns")                                                         # a fault with a strong signature on resolv_conf
    wrong = [obs["resolv_conf"] == "wrong" for obs, f in samples if f == "host_incorrect_dns"]          # how often the tool shows it
    assert np.mean(wrong) == pytest.approx(world["tables_dict"]["tools"]["resolv_conf"]["p"][1][j], abs=0.08)  # about the table's probability


def test_train_arm_b_hands_the_tree_package_the_documented_arguments(world, model):                     # train_arm_b hands the tree package the documented arguments
    cost_s = {t: model.expected_test_cost(t, uniform()) for t in model.tools if model.allowed(t)}       # tree split costs
    seen = {}                                                                                           # arguments of the stub
    def train_fn(samples, costs, tau, max_depth=6, min_leaf=5):                                         # stands in for repair.arm_b.train_tree
        seen.update(samples=samples, costs=costs, tau=tau, max_depth=max_depth, min_leaf=min_leaf)      # remember
        return {"stub": True}                                                                           # a tree
    arm = train_arm_b(str(world["bank"]), cost_s, 0.9, train_fn=train_fn, step_fn=lambda *a: ("escalate",))  # train on the bank
    assert len(seen["samples"]) == 2000 and seen["tau"] == 0.9 and (seen["max_depth"], seen["min_leaf"]) == (6, 5)  # defaults of DESIGN 7.2
    assert set(seen["costs"]) == set(cost_s) | {"ticket"} and seen["costs"]["ticket"] > 0               # the ticket is a free but positive-cost feature
    assert isinstance(arm, ArmB) and arm.tree == {"stub": True}                                         # wrapped as an arm
    from_tables = train_arm_b(world["tables_dict"], cost_s, 0.8, n_incidents=50, train_fn=train_fn, step_fn=lambda *a: ("escalate",))  # tables source
    assert len(seen["samples"]) == 50 and seen["tau"] == 0.8 and isinstance(from_tables, ArmB)          # simulated from the tables instead


def test_train_arm_b_imports_repair_arm_b_lazily(world, model, monkeypatch):                            # train_arm_b imports repair.arm_b by itself
    stub = types.ModuleType("repair.arm_b")                                                             # Sid Ahmed's module, stubbed
    stub.train_tree = lambda samples, costs, tau, max_depth=6, min_leaf=5: {"from": "stub", "n": len(samples)}  # records the sample count
    stub.tree_step = lambda tree, observed, excluded: ("escalate",)                                     # a leaf
    monkeypatch.setitem(sys.modules, "repair.arm_b", stub)                                              # visible to importlib
    arm = train_arm_b(world["tables_dict"], {t: 1.0 for t in model.tools}, 0.9, n_incidents=30)         # no functions passed
    assert arm.tree == {"from": "stub", "n": 30} and arm.step_fn is stub.tree_step                      # taken from the module


def test_arm_a_with_the_real_fixed_order_function(model):                                               # arm A with the real tools.arm_a function
    arm_a_module = pytest.importorskip("tools.arm_a")                                                   # Amani's package, if present
    arm = make_arm_a(model)                                                                             # imports tools.arm_a.fixed_order by itself
    allowed = [t for t in model.tools if model.allowed(t)]                                              # candidate tests
    assert sorted(arm.order) == sorted(allowed)                                                         # every candidate, once
    cost = {t: model.expected_test_cost(t, uniform()) for t in allowed}                                 # the costs it ranked
    assert arm.order == arm_a_module.fixed_order(cost) and [cost[t] for t in arm.order] == sorted(cost.values())  # ascending expected cost


def test_arm_b_with_the_real_tree_package_trains_walks_and_runs_end_to_end(world, model, tmp_path):     # arm B with the real repair.arm_b trains, walks and runs end to end
    arm_b_module = pytest.importorskip("repair.arm_b")                                                  # Sid Ahmed's package, if present
    from agent.env import ReplayEnv, load_replay_data                                                   # replay environment
    from agent.runner import run_incident                                                               # the loop
    from agent_synth import PlausibleResult                                                             # test-only result record
    cost_s = {t: model.expected_test_cost(t, uniform()) for t in model.tools if model.allowed(t)}       # tree split costs
    arm = train_arm_b(str(world["bank"]), cost_s, 0.9)                                                  # real train_tree and tree_step
    step = arm_b_module.tree_step(arm.tree, {"ticket": "dns_fail"}, frozenset())                        # one look at the trained tree
    assert step[0] in ("test", "repair", "escalate")                                                    # a verdict the arm understands
    data = load_replay_data(world["bank"], world["matrix"])                                             # recorded world
    scoring = [i for i in world["instances"] if i["split"] == "scoring"]                                # scoring instances
    restored = wrong = repairs = 0                                                                      # tallies
    for k, inst in enumerate(scoring):                                                                  # every scoring instance once
        env = ReplayEnv(None, None, world["calibration_dict"], inst["instance_id"], 100000 + k, data=data)  # replay
        res, steps = run_incident(env, arm, "0.9", model, {"seed": 100000 + k, "instance_id": inst["instance_id"], "fault_id": inst["fault_id"], "ticket_pc": "pc"}, result_cls=PlausibleResult)  # B
        assert res.arm == "B" and res.restored != res.escalated and steps[0].kind == "ticket"           # a well-formed incident
        assert all(s.name in model.tools for s in steps if s.kind == "test")                            # it only runs tools the tree knows
        restored, wrong, repairs = restored + res.restored, wrong + res.n_wrong_repairs, repairs + res.n_repairs  # tally
    assert restored > len(scoring) // 3 and repairs >= restored                                         # B repairs and often succeeds in this world
    assert wrong < repairs                                                                              # and is right more often than wrong


def test_bayes_arm_class_is_the_common_implementation(model):                                           # A and E share one implementation class
    assert isinstance(make_arm_a(model, order_fn=lambda c: list(c)), BayesArm) and isinstance(make_arm_e(model), BayesArm)  # A and E share a class
