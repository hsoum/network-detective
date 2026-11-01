"""Incident runner: end to end on the synthetic bank, escalation rules, cost accounting, step records, result building, batches."""

import csv                                                                                              # incidents_<mode>.csv
import dataclasses                                                                                      # fields of the result records
import json                                                                                             # step lines and constants
from dataclasses import dataclass                                                                       # a result class with an unknown outcome field
import numpy as np                                                                                      # beliefs
import pytest                                                                                           # fixtures, raises
from agent.arms import BayesArm, ModelArm, make_arm_a, make_arm_e, make_arm_ek                          # arms
from agent.belief import bayes_update                                                                   # reference arithmetic
from agent.env import ReplayEnv, load_replay_data                                                       # replay environment
from agent.runner import TICKET_COMMAND, build_result, command_for, csv_value, failed_repair_entry, provider_tag, run_batch, run_incident  # under test
from contracts import IncidentResult, MUST_FAULTS, RepairResult, StepRecord, ToolResult                 # records
from cost.model import CostModel                                                                        # for priced providers
from agent_synth import CONSTANTS, ExtendedResult, FakeProvider, PlausibleResult, ScriptedEnv, TICKET_OUTPUT, TOOLS, build_world, make_model  # synthetic world

N = len(MUST_FAULTS)                                                             # nine faults
F0, F1, F2, F3 = MUST_FAULTS[0], MUST_FAULTS[1], MUST_FAULTS[2], MUST_FAULTS[3]  # faults used below
ALL_OK = {t: "ok" for t in TOOLS}                                                # every test prints ok


class TickClock:                                            # fake CPU clock
    """A fake CPU clock: every reading is `step` seconds later than the previous one, so agent costs are deterministic."""

    def __init__(self, step: float = 0.001):                # increment per reading
        self.t, self.step = 0.0, step                       # current reading, increment

    def __call__(self) -> float:                            # no arguments -> the next reading
        """Advance and return the reading."""
        self.t += self.step                                 # time passes
        return self.t                                       # CPU seconds


class MinimalEnv:                                           # an environment with only the five required methods
    """The five methods of interfaces.md and nothing else: no tools(), advance() or last_repair_timing()."""

    def __init__(self, inner: ScriptedEnv):                                                             # the scripted environment doing the work
        self.inner = inner                                                                              # the scripted environment doing the work
        self.ticket_label, self.run_tool, self.repair = inner.ticket_label, inner.run_tool, inner.repair  # forwarded
        self.elapsed, self.n_users = inner.elapsed, inner.n_users                                       # forwarded


@pytest.fixture(scope="module")                             # built once for the whole module
def world(tmp_path_factory):                                # synthetic bank, matrix, tables and calibration
    """One synthetic world for the whole module."""
    return build_world(tmp_path_factory.mktemp("world"))    # bank, matrix, tables and calibration


@pytest.fixture(scope="module")                             # built once for the whole module
def model(world):                                           # the cost model over it
    """The cost model over it (R2, frozen constants)."""
    return make_model(world)                                # build once


@pytest.fixture(scope="module")                              # built once for the whole module
def data(world):                                             # replay lookup tables
    """Replay lookup tables."""
    return load_replay_data(world["bank"], world["matrix"])  # load once


def order_fn_for(model):                                                                         # model -> stand-in for tools.arm_a.fixed_order
    """A stand-in for tools.arm_a.fixed_order: ascending cost, ties by tool order."""
    return lambda cost_s: sorted(cost_s, key=lambda t: (cost_s[t], list(model.tools).index(t)))  # the documented rule


def verify_reading(model) -> float:                                                                     # model -> reading effort of the verification check
    """Reading effort of the verification check alone, as the model charges it."""
    return model.repair_cost_parts(RepairResult("r", "h", 0.0, True, True, 0.0, True, (), ()), 0.0)[1]  # verify part of a zero-cost repair


def scoring_incidents(world, reps: int) -> list[dict]:                                                  # world, replays per instance -> incident dicts
    """reps replays of every scoring instance."""
    scoring = [i for i in world["instances"] if i["split"] == "scoring"]                                # 27 instances
    return [{"instance_id": i["instance_id"], "fault_id": i["fault_id"], "ticket_pc": i["ticket_pc"], "seed": 100000 + 1000 * k + r}  # identity
            for k, i in enumerate(scoring) for r in range(reps)]                                        # repetitions


def replay(world, data, model, arm, tau, incidents, result_cls=PlausibleResult, clock=None) -> list:    # world, data, model, arm, tau, incidents -> (result, steps) pairs
    """Run one arm over the incidents on the replay environment; return (result, steps) pairs."""
    out = []                                                                                            # collected
    for inc in incidents:                                                                               # each incident
        env = ReplayEnv(None, None, world["calibration_dict"], inc["instance_id"], inc["seed"], data=data)  # fresh replay
        out.append(run_incident(env, arm, tau, model, inc, result_cls=result_cls, cpu_clock=clock or TickClock()))  # run
    return out                                                                                          # results and steps


@pytest.fixture(scope="module")                                                                         # built once for the whole module
def runs(world, data, model):                                                                           # arms A, E and Ex3 at tau 0.9 on 162 incidents each
    """Arms A, E and Ex3 at tau 0.9 on 6 replays of every scoring instance (162 incidents each)."""
    incidents = scoring_incidents(world, 6)                                                             # the same incidents for every arm
    arms = {"A": make_arm_a(model, order_fn_for(model)), "E": make_arm_e(model), "Ex3": make_arm_ek(model, 3.0)}  # the three arms
    return {name: replay(world, data, model, arm, "0.9", incidents) for name, arm in arms.items()}      # paired runs


def total(runs_of_arm, field: str) -> float:                   # an arm's runs, a result field -> sum over incidents
    """Sum of a result field over an arm's incidents."""
    return sum(getattr(res, field) for res, _ in runs_of_arm)  # over incidents


# ---- end to end on the synthetic bank --------------------------------------------------------------------
def test_end_to_end_overconfident_arm_makes_at_least_as_many_wrong_repairs_as_the_calibrated_one(runs):  # the overconfident arm makes at least as many wrong repairs as the calibrated one (H1)
    wrong = {a: total(r, "n_wrong_repairs") for a, r in runs.items()}                                   # wrong repairs per arm
    repairs = {a: total(r, "n_repairs") for a, r in runs.items()}                                       # repairs per arm
    assert wrong["Ex3"] >= wrong["E"]                                                                   # the manipulation the design predicts (H1)
    assert wrong["Ex3"] / repairs["Ex3"] > wrong["E"] / repairs["E"]                                    # also per repair, the unit of H1
    assert total(runs["Ex3"], "n_tests") < total(runs["E"], "n_tests")                                  # overconfidence stops testing earlier


def test_end_to_end_information_gain_beats_the_fixed_order(runs):           # information gain per cost beats the fixed order (H0, synthetic world)
    mean = {a: total(r, "cost_total_s") / len(r) for a, r in runs.items()}  # mean incident cost per arm
    assert mean["E"] < mean["A"]                                            # H0 in this synthetic world: gain per cost is cheaper than cheapest-first cycling
    assert total(runs["E"], "n_tests") < total(runs["A"], "n_tests")        # with fewer tests


def test_every_incident_ends_restored_or_escalated_and_the_cost_adds_up(runs):                          # every incident is restored or escalated, and its cost adds up
    for arm_runs in runs.values():                                                                      # each arm
        for res, steps in arm_runs:                                                                     # each incident
            assert res.restored != res.escalated                                                        # exactly one way out
            terms = [res.cost_tests_s, res.cost_repairs_s, res.cost_damage_s, res.cost_agent_s, res.cost_escalation_s, res.cost_outage_s]  # six terms
            assert res.cost_total_s == pytest.approx(sum(terms))                                        # DESIGN 6.1
            assert all(t >= 0.0 for t in terms)                                                         # no negative cost
            assert (res.cost_escalation_s == 900.0) == res.escalated                                    # T_h only when escalated
            assert res.n_repairs >= res.n_wrong_repairs >= 0                                            # wrong repairs are repairs
            assert (res.first_repair_correct is None) == (res.n_repairs == 0)                           # no repair, no first-repair fields
            assert (res.first_repair_confidence is None) == (res.n_repairs == 0)                        # likewise
            assert res.cost_model == "v1.1-R2" and res.mode == "replay" and res.tau == "0.9"            # identity block


def test_restored_incidents_end_with_a_passing_verification_and_escalations_with_an_escalate_step(runs):  # restored incidents end with a passing verification, escalations with an escalate step
    for arm_runs in runs.values():                                                                      # each arm
        for res, steps in arm_runs:                                                                     # each incident
            last = steps[-1]                                                                            # the final step
            assert (last.kind, last.label) == (("verify", "pass") if res.restored else ("escalate", "")) or last.kind == "rollback"  # how it ended


def test_the_arms_are_paired_on_identical_incidents(runs):                                     # the arms are paired on identical incidents
    ids = {a: [res.seed for res, _ in r] for a, r in runs.items()}                             # incident seeds per arm
    assert ids["A"] == ids["E"] == ids["Ex3"]                                                  # the same incidents, in the same order
    inst = {a: [res.instance_id for res, _ in r] for a, r in runs.items()}                     # instances per arm
    assert inst["A"] == inst["E"] == inst["Ex3"]                                               # and the same fault instances
    assert len({res.incident_id for r in runs.values() for res, _ in r}) == 3 * len(ids["A"])  # incident ids are unique per arm


def test_the_same_incident_twice_gives_identical_results(world, data, model):  # the same incident twice gives identical results
    incidents = scoring_incidents(world, 1)[:12]                               # a dozen incidents
    arm = make_arm_e(model)                                                    # arm E
    first = replay(world, data, model, arm, "0.9", incidents)                  # run
    second = replay(world, data, model, arm, "0.9", incidents)                 # run again
    assert [res for res, _ in first] == [res for res, _ in second]             # same rows, bit for bit (CPU clock is faked)
    assert [steps for _, steps in first] == [steps for _, steps in second]     # same steps


class RecordingEnv:                                         # records what each tool served
    """Wraps a ReplayEnv and records the label sequence per tool, forwarding every optional method too."""

    def __init__(self, inner):                              # wrapped environment
        self.inner, self.seen = inner, {}                   # wrapped environment, tool -> labels served

    def __getattr__(self, name):                            # forwards anything else
        """Forward anything not defined here (tools, advance, last_repair_timing, ...)."""
        return getattr(self.inner, name)                    # delegate

    def run_tool(self, tool):                               # tool -> its result, recorded
        """Record then forward."""
        r = self.inner.run_tool(tool)                       # the recorded run
        self.seen.setdefault(tool, []).append(r.output)     # remember what was served
        return r                                            # unchanged


def test_two_arms_on_the_same_incident_are_served_the_same_draws_per_tool(world, data, model):          # two arms on the same incident are served the same draws per tool
    inc = scoring_incidents(world, 1)[3]                                                                # one incident
    served = {}                                                                                         # arm -> tool -> outputs
    for name, arm in (("A", make_arm_a(model, order_fn_for(model))), ("E", make_arm_e(model)), ("Ex3", make_arm_ek(model, 3.0))):  # three arms
        env = RecordingEnv(ReplayEnv(None, None, world["calibration_dict"], inc["instance_id"], inc["seed"], data=data))  # fresh replay
        run_incident(env, arm, "0.95", model, inc, result_cls=PlausibleResult, cpu_clock=TickClock())   # run
        served[name] = env.seen                                                                         # what it was served
    for tool in TOOLS:                                                                                  # for every tool
        sequences = [served[a].get(tool, []) for a in served]                                           # what each arm saw
        shortest = min(len(s) for s in sequences)                                                       # compare the common prefix
        assert all(s[:shortest] == sequences[0][:shortest] for s in sequences)                          # the n-th run of a tool is the same for every arm


# ---- step records --------------------------------------------------------------------------------------------
def test_step_records_are_complete_and_consistent(runs, model):                                         # step records are complete and consistent
    for res, steps in runs["E"][:80] + runs["A"][:40]:                                                  # a good sample of incidents
        assert [s.step for s in steps] == list(range(len(steps)))                                       # numbered 0, 1, 2, ...
        assert steps[0].kind == "ticket" and steps[0].name == "" and steps[0].label in model.ticket_labels  # step 0 is the ticket
        assert steps[0].belief == pytest.approx([1.0 / N] * N)                                          # observation 0 starts from the uniform prior
        assert all(isinstance(s, StepRecord) and s.incident_id == res.incident_id and s.arm == res.arm for s in steps)  # identity of every step
        assert all(len(s.belief) == N and sum(s.belief) == pytest.approx(1.0) and min(s.belief) >= 0.0 for s in steps)  # a distribution over the faults
        assert all(b >= a for a, b in zip([s.elapsed_s for s in steps], [s.elapsed_s for s in steps][1:]))  # the clock only moves forward
        assert {s.kind for s in steps} <= {"ticket", "test", "repair", "verify", "rollback", "escalate"}  # the documented kinds
        assert sum(1 for s in steps if s.kind == "test") == res.n_tests                                 # one test step per test
        assert sum(1 for s in steps if s.kind == "repair") == res.n_repairs == sum(1 for s in steps if s.kind == "verify")  # repair then verify
        assert (sum(s.kind == "escalate" for s in steps) == 1) == res.escalated                         # one escalate step, only when escalated
        for s in steps:                                                                                 # field-level checks
            if s.kind == "test":                                                                        # a test step
                assert s.name in model.tools and s.label in model.labels(s.name) and s.cost_s > 0.0 and s.eig_bits > 0.0  # real test, real label, paid, informative
                assert s.runner_up in model.tools and s.runner_up != s.name or s.runner_up == ""        # an alternative, never itself
            else:                                                                                       # any other step
                assert s.eig_bits == 0.0 and s.runner_up == "" and s.ratio_best == 0.0 and s.ratio_runner_up == 0.0  # test-only fields are empty
            if s.kind == "verify":                                                                      # a verification
                assert s.label in ("pass", "fail") and s.name.startswith("repair_")                     # outcome and the repair it checks
            if s.kind == "escalate":                                                                    # a hand-over
                assert s.cost_s == 900.0 and s.name == ""                                               # T_h


def test_step_costs_add_up_to_the_four_per_action_terms(runs):                     # step costs add up to the per-action cost terms
    for res, steps in runs["E"] + runs["Ex3"]:                                     # many incidents
        by_kind = lambda kinds: sum(s.cost_s for s in steps if s.kind in kinds)    # step costs of some kinds
        assert by_kind({"test"}) == pytest.approx(res.cost_tests_s)                # tests
        assert by_kind({"repair", "verify"}) == pytest.approx(res.cost_repairs_s)  # repairs: repair part + verification part
        assert by_kind({"rollback"}) == pytest.approx(res.cost_damage_s)           # clean-up
        assert by_kind({"escalate"}) == pytest.approx(res.cost_escalation_s)       # escalation


def test_arm_e_always_runs_the_best_ratio_and_logs_its_runner_up(runs, model):                          # arm E runs the best ratio and logs its runner-up
    checked = 0                                                                                         # test steps examined
    for res, steps in runs["E"]:                                                                        # arm E
        for s in steps:                                                                                 # each step
            if s.kind == "test" and s.runner_up:                                                        # a test with an alternative
                assert s.ratio_best >= s.ratio_runner_up - 1e-12                                        # E chose the maximum ratio
                b = np.array(s.belief)                                                                  # the belief it acted on
                assert s.ratio_best == pytest.approx(s.eig_bits / model.expected_test_cost(s.name, b))  # gain per second of the chosen test
                checked += 1                                                                            # counted
    assert checked > 100                                                                                # a real sample


def test_arm_a_logs_ratios_even_though_it_does_not_choose_by_them(runs):                                # arm A logs ratios although it does not choose by them
    gaps = [s.ratio_best < s.ratio_runner_up for res, steps in runs["A"] for s in steps if s.kind == "test" and s.runner_up]  # A below its alternative?
    assert any(gaps)                                                                                    # the fixed order often runs a test that is not the best by gain per cost, and the log shows it


# ---- the loop's rules, on scripted environments -------------------------------------------------------------
def scripted(model, **kw):                                                                              # model, options -> a ScriptedEnv with all-ok labels
    """ScriptedEnv with all-ok labels."""
    return ScriptedEnv(kw.pop("ticket", "slow"), kw.pop("labels", ALL_OK), kw.pop("repairs", {}), **kw)  # build


def meta(fault=F2, seed=1) -> dict:                                                            # true fault, seed -> incident identity
    """Identity of an incident whose true fault is `fault`."""
    return {"seed": seed, "instance_id": "iid", "fault_id": fault, "ticket_pc": "pc_1_1_1_1"}  # what the caller must provide


def test_a_confident_ticket_leads_to_one_repair_that_restores_service(world, model):                    # a confident ticket leads to one repair that restores service
    env = scripted(model, ticket="dns_slow", repairs={F2: {"up": True}}, n_users=2)                     # dns_slow points at dns_lookup_latency
    res, steps = run_incident(env, make_arm_e(model), "0.4", model, meta(F2), result_cls=ExtendedResult, cpu_clock=TickClock())  # run
    prior = np.full(N, 1.0 / N)                                                                         # uniform prior
    posterior = bayes_update(prior, model.ticket_likelihood, model.ticket_labels.index("dns_slow"))     # the ticket is observation 0
    assert posterior.argmax() == 2 and posterior[2] >= 0.4                                              # the setup: fault 2 is the clear suspect
    assert [s.kind for s in steps] == ["ticket", "repair", "verify"] and steps[-1].label == "pass"      # ticket, repair, verified
    assert steps[1].belief == pytest.approx(posterior)                                                  # the belief it acted on
    assert (res.restored, res.escalated, res.n_tests, res.n_repairs, res.n_wrong_repairs) == (True, False, 0, 1, 0)  # outcome
    assert res.first_repair_correct is True and res.first_repair_fault == F2 and res.first_repair_confidence == pytest.approx(posterior[2])  # first repair
    assert res.repair_confidences == [(pytest.approx(posterior[2]), True)]                              # (confidence, correct) per repair
    assert res.cost_repairs_s == pytest.approx(3.0 + 10.0 + 1.5 + verify_reading(model))                # repair + wait + verification (+ its reading effort)
    assert res.t_restore_s == pytest.approx(5.0 + 3.0 + 10.0 + 1.5)                                     # injection to verified service on the scripted clock
    assert res.cost_outage_s == pytest.approx(1.0 * 2 * res.t_restore_s)                                # omega x users x time to restore
    assert res.cost_agent_s == pytest.approx(0.001)                                                     # one timed arm decision at 1 ms: Bayesian arms cost their CPU time
    assert (res.tokens_in, res.tokens_out, res.cost_escalation_s, res.cost_damage_s, res.cost_tests_s) == (0, 0, 0.0, 0.0, 0.0)  # nothing else
    assert res.n_users == 2 and res.escalation_reason == "" and res.new_failures == 0                   # extras


def test_a_wrong_repair_that_restores_service_counts_as_wrong_but_restored(model):                      # a wrong repair that restores service is wrong but restored
    env = scripted(model, ticket="dns_slow", repairs={F2: {"up": True}})                                # repair 2 works...
    res, _ = run_incident(env, make_arm_e(model), "0.4", model, meta(F3), result_cls=PlausibleResult, cpu_clock=TickClock())  # ...but the true fault is 3
    assert (res.restored, res.n_repairs, res.n_wrong_repairs, res.first_repair_correct) == (True, 1, 1, False)  # a wrong diagnosis with a lucky repair


def test_new_failures_are_charged_as_damage_with_a_cleanup_step(model):                                 # new failures are charged as damage, with a clean-up step
    env = scripted(model, ticket="dns_slow", repairs={F2: {"up": True, "new_failures": ("ospf:r1",), "cleanup": 20.0}})  # restores but breaks OSPF
    res, steps = run_incident(env, make_arm_e(model), "0.4", model, meta(F2), result_cls=PlausibleResult, cpu_clock=TickClock())  # run
    assert res.new_failures == 1 and res.cost_damage_s == 20.0 and res.restored                         # counted once per repair, charged at the clean-up time
    assert [s.kind for s in steps] == ["ticket", "repair", "verify", "rollback"] and steps[-1].cost_s == 20.0 and steps[-1].label == "cleanup_estimated"  # logged as an estimated charge, not an executed operation
    assert res.cost_total_s == pytest.approx(res.cost_repairs_s + 20.0 + res.cost_agent_s + res.cost_outage_s)  # in the total


def test_without_optional_env_methods_the_calibration_supplies_verification_and_cleanup(model):         # without optional environment methods the calibration supplies verification and clean-up
    inner = scripted(model, ticket="dns_slow", repairs={F2: {"up": True, "new_failures": ("x",), "cleanup": 99.0}})  # script
    res, _ = run_incident(MinimalEnv(inner), make_arm_e(model), "0.4", model, meta(F2), result_cls=PlausibleResult, cpu_clock=TickClock())  # run
    assert res.cost_damage_s == pytest.approx(model.c_dmg(F2))                                          # the mean clean-up measured in E2, not the script's 99 s
    assert res.cost_repairs_s == pytest.approx(3.0 + 10.0 + model.verify_seconds_median + verify_reading(model))  # the median verification time of E2
    assert res.restored                                                                                 # and the incident still works


def test_k_max_escalates_after_that_many_tests(world):                                                  # K_max tests, then escalate
    m = make_model(world, overrides={"K_max": 2})                                                       # at most two tests
    env = scripted(m)                                                                                   # all tests print ok
    res, steps = run_incident(env, make_arm_e(m), "0.99", m, meta(), result_cls=ExtendedResult, cpu_clock=TickClock())  # never sure enough
    assert [s.kind for s in steps] == ["ticket", "test", "test", "escalate"]                            # two tests, then the hand-over
    assert (res.escalated, res.restored, res.n_tests, res.n_repairs, res.escalation_reason) == (True, False, 2, 0, "k_max")  # outcome
    assert [s.cost_s for s in steps[1:3]] == pytest.approx([2.0 + m.reading_effort(s.name) for s in steps[1:3]])  # each test: seconds + reading effort
    assert res.cost_escalation_s == 900.0 and steps[-1].cost_s == 900.0                                 # T_h
    assert res.t_restore_s == pytest.approx(5.0 + 2.0 + 2.0 + 900.0)                                    # service counts as restored T_h after the hand-over
    assert res.cost_outage_s == pytest.approx(1.0 * 1 * res.t_restore_s)                                # and the users wait for all of it
    assert res.first_repair_correct is None and res.first_repair_confidence is None and res.first_repair_fault is None  # no repair was made


def test_j_max_escalates_after_that_many_failed_repairs_and_the_belief_moves_on(world):                 # J_max failed repairs, then escalate; the belief moves on
    m = make_model(world)                                                                               # J_max = 3
    env = scripted(m)                                                                                   # every repair fails verification
    res, steps = run_incident(env, make_arm_e(m), "0.1", m, meta(), result_cls=ExtendedResult, cpu_clock=TickClock())  # any belief is enough to repair
    assert [s.kind for s in steps] == ["ticket", "repair", "verify", "repair", "verify", "repair", "verify", "escalate"]  # three attempts
    assert (res.n_repairs, res.restored, res.escalated, res.escalation_reason) == (3, False, True, "j_max")  # outcome
    assert all(s.label == "fail" for s in steps if s.kind == "verify")                                  # none worked
    repairs = [s for s in steps if s.kind == "repair"]                                                  # the attempts
    assert len({s.name for s in repairs}) == 3                                                          # a failed verification rules the cause down: three different repairs
    first_fault = MUST_FAULTS.index(repairs[0].name[len("repair_"):])                                   # the cause tried first
    assert repairs[1].belief[first_fault] < repairs[0].belief[first_fault] / 2                          # failing verification cut its probability


def test_eig_floor_escalates_when_no_test_is_informative(world):                                        # escalate when no test is informative
    m = make_model(world, overrides={"eig_min_bits": 50.0})                                             # an impossible requirement: no test can carry 50 bits
    res, steps = run_incident(scripted(m), make_arm_e(m), "0.99", m, meta(), result_cls=ExtendedResult, cpu_clock=TickClock())  # run
    assert [s.kind for s in steps] == ["ticket", "escalate"] and res.escalation_reason == "eig" and res.n_tests == 0  # straight to a human


class SilentArm:                                            # an arm that proposes no test
    """An arm that sees nothing worth running."""
    name, provider = "S", "none"                            # naming

    def stated_belief(self, exact, history):                # exact belief, history -> exact belief, no tokens
        """Act on the exact belief."""
        return exact, 0, 0                                  # no tokens

    def next_test(self, stated, history, available):        # stated belief, history, available tools -> None
        """Never propose a test."""
        return None                                         # nothing worth running


class StubbornArm(SilentArm):                               # an arm that insists on one tool
    """An arm that insists on one tool, available or not."""
    name = "T"                                              # naming
    tool = "traceroute_web"                                 # not in the bank's tool set

    def next_test(self, stated, history, available):        # stated belief, history, available tools -> always the same tool
        """Always the same tool."""
        return self.tool                                    # may be unavailable


def test_an_arm_with_no_test_to_propose_escalates(world):                                               # an arm with no test to propose escalates
    m = make_model(world)                                                                               # frozen limits
    res, steps = run_incident(scripted(m), SilentArm(), "0.99", m, meta(), result_cls=ExtendedResult, cpu_clock=TickClock())  # run
    assert res.escalation_reason == "no_test" and [s.kind for s in steps] == ["ticket", "escalate"]     # handed over


def test_an_arm_that_picks_an_unavailable_tool_is_an_error(world):                                      # an arm that picks an unavailable tool is an error
    m = make_model(world)                                                                               # frozen limits
    with pytest.raises(ValueError, match="not an available test"):                                      # fail loudly
        run_incident(scripted(m), StubbornArm(), "0.99", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock())  # run


def test_the_environment_limits_which_tools_the_arm_may_use(world):                                     # the environment limits which tools the arm may use
    m = make_model(world, overrides={"K_max": 3})                                                       # three tests at most
    env = scripted(m, tools=["tc_services"])                                                            # only one tool can run here
    _, steps = run_incident(env, make_arm_e(m), "0.99", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock())  # run
    assert {s.name for s in steps if s.kind == "test"} == {"tc_services"}                               # nothing else was used


def test_a_label_outside_the_tools_label_set_is_an_error(world):                                        # a label outside the tool's label set is an error
    m = make_model(world)                                                                               # frozen limits
    class PingArm(SilentArm):                                                                           # insists on ping_web
        tool = "ping_web"                                                                               # available
        def next_test(self, stated, history, available):                                                # always ping
            return self.tool                                                                            # the tool
    env = scripted(m, labels={**ALL_OK, "ping_web": "mystery"})                                         # ping prints a label the tables do not know
    with pytest.raises(ValueError, match="label set"):                                                  # fail loudly
        run_incident(env, PingArm(), "0.99", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock())  # run


def test_a_ticket_the_tables_never_saw_is_an_error(world):                                              # a ticket the tables never saw is an error
    m = make_model(world)                                                                               # frozen limits
    with pytest.raises(ValueError, match="ticket label"):                                               # fail loudly
        run_incident(scripted(m, ticket="mystery"), make_arm_e(m), "0.9", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock())  # run


def test_missing_identity_keys_are_named(world):                                                        # missing identity keys are named
    m = make_model(world)                                                                               # frozen limits
    with pytest.raises(KeyError, match="instance_id"):                                                  # name the missing key
        run_incident(scripted(m), make_arm_e(m), "0.9", m, {"seed": 1, "fault_id": F0, "ticket_pc": "pc"}, result_cls=PlausibleResult)  # no instance_id


def test_cpu_time_of_bayesian_arms_is_their_agent_cost(world):                                          # the CPU time of a Bayesian arm is its agent cost
    m = make_model(world, overrides={"K_max": 2})                                                       # two tests then escalate
    res, _ = run_incident(scripted(m), make_arm_e(m), "0.99", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock(0.01))  # 10 ms per reading
    assert res.cost_agent_s == pytest.approx(0.01 * 5)                                                  # 3 belief calls + 2 test choices, each timed once


def test_the_schedule_tau_is_used_per_repair(world, data):                                              # the schedule tau is used per repair
    m = make_model(world)                                                                               # calibration with c_wrong for every repair
    inc = scoring_incidents(world, 1)[0]                                                                # one incident
    env = ReplayEnv(None, None, world["calibration_dict"], inc["instance_id"], inc["seed"], data=data)  # replay
    res, steps = run_incident(env, make_arm_e(m), "schedule", m, inc, result_cls=ExtendedResult, cpu_clock=TickClock())  # run
    assert res.tau == "schedule" and res.n_repairs >= 1                                                 # it repaired at least once
    repair = next(s for s in steps if s.kind == "repair")                                               # the first repair
    fault = repair.name[len("repair_"):]                                                                # the repaired cause
    assert max(repair.belief) >= m.tau(fault, "schedule") > 0.9                                         # confident enough for that repair's own threshold


# ---- model arms, tokens and prices -----------------------------------------------------------------------------
def priced_model(world, tmp_path) -> CostModel:                                                         # world, folder -> CostModel with a priced provider
    """The synthetic world's model with a priced provider (invented test prices)."""
    raw = json.load(open(CONSTANTS, encoding="utf-8"))                                                  # frozen constants
    raw["providers"]["anthropic"].update({"usd_per_mtok_in": 3.0, "usd_per_mtok_out": 15.0, "price_date": "2026-10-14"})  # test prices
    path = tmp_path / "constants_priced.json"                                                           # copy
    path.write_text(json.dumps(raw), encoding="utf-8")                                                  # write
    return CostModel(path, world["tables"], world["calibration"])                                       # build


def confident(index: int) -> np.ndarray:                    # fault index -> belief with 0.95 on it
    """A belief with 0.95 on one fault."""
    b = np.full(N, 0.05 / (N - 1))                          # a little on every fault
    b[index] = 0.95                                         # and the rest on one
    return b                                                # a distribution


def test_model_arm_tokens_are_priced_and_its_latency_moves_the_clock(world, tmp_path):                  # model-arm tokens are priced and its latency moves the clock
    m = priced_model(world, tmp_path)                                                                   # priced provider
    provider = FakeProvider(confident(2), tokens_in=1200, tokens_out=80, latency_s=2.5)                 # one call: 1200 tokens in, 80 out, 2.5 s
    env = scripted(m, ticket="dns_slow", repairs={F2: {"up": True}})                                    # the repair works
    res, steps = run_incident(env, ModelArm("C", provider, m, "anthropic"), "0.9", m, meta(F2), result_cls=PlausibleResult, cpu_clock=TickClock())  # run
    assert len(provider.calls) == 1 and provider.calls[0] == (TICKET_OUTPUT["dns_slow"], [])            # one belief call, given the ticket's raw text and no observations yet
    assert (res.tokens_in, res.tokens_out) == (1200, 80)                                                # token counts on the row
    assert res.cost_agent_s == pytest.approx((1200 * 3.0 + 80 * 15.0) / 1e6 / 50.0 * 3600.0)            # dated price, converted at 50 USD per hour
    assert res.t_restore_s == pytest.approx(5.0 + 2.5 + 3.0 + 10.0 + 1.5)                               # the model's thinking time delayed the repair
    assert res.arm == "C" and steps[1].belief == pytest.approx(confident(2))                            # the belief it acted on is the model's


def test_an_unpriced_provider_fails_before_any_environment_call(world):                                 # an unpriced provider fails before any environment call
    m = make_model(world)                                                                               # the frozen constants have no prices
    env = scripted(m, ticket="dns_slow")                                                                # scripted world
    with pytest.raises(ValueError, match="no price"):                                                   # fail loudly, early
        run_incident(env, ModelArm("C", FakeProvider(confident(2)), m, "anthropic"), "0.9", m, meta(F2), result_cls=PlausibleResult)  # run
    assert env.calls == []                                                                              # nothing was run, no model call was paid


# ---- what the arms see: command and raw output of every test, the ticket's raw text ----------------------------------
class HistoryProbe(BayesArm):                               # arm E that records its histories
    """Arm E that records the history it is shown at every decision."""

    def __init__(self, model):                              # cost model
        super().__init__("P", model)                        # behaves like arm E
        self.seen = []                                      # one copy of the history per call

    def stated_belief(self, exact, history):                # exact belief, history -> as arm E, after recording
        """Record, then act as arm E."""
        self.seen.append(list(history))                     # what the runner passed
        return super().stated_belief(exact, history)        # unchanged behaviour


def test_history_entries_carry_the_command_and_raw_output_of_every_test(world):                     # history entries carry the command and raw output of every test
    m = make_model(world, overrides={"K_max": 2})                                                   # two tests, then escalate
    probe = HistoryProbe(m)                                                                         # records what the arm is shown
    env = scripted(m, ticket="dns_fail")                                                            # all tests print ok
    run_incident(env, probe, "0.99", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock())  # run
    first, last = probe.seen[0], probe.seen[-1]                                                     # after the ticket, and after both tests
    assert first == [("ticket", TICKET_COMMAND, TICKET_OUTPUT["dns_fail"], "dns_fail")]             # observation 0: the user check, its raw text and its label
    assert len(last) == 3 and last[0] == first[0]                                                   # ticket, then the two tests
    for name, command, output, label in last[1:]:                                                   # each test entry
        assert name in TOOLS and label == "ok" and output == f"{name} ok"                           # tool, label and the raw text the tool printed
        assert command == command_for(name, "pc_1_1_1_1")                                           # the command comes from the catalogue (or the tool name if it cannot)


def test_the_command_is_the_catalogues_shell_command_and_falls_back_to_the_tool_name():                 # the command is the catalogue's shell command, or the tool name
    catalog = pytest.importorskip("tools.catalog")                                                      # Amani's package, if present
    assert command_for("dig_name", "pc_1_1_1_1") == catalog.command_for("dig_name", "pc_1_1_1_1")       # the exact shell command
    assert "web99.local" in command_for("dig_name", "pc_1_1_1_1") and command_for("dig_name", "pc_1_1_1_1") != "dig_name"  # a real command, not the name
    assert command_for("dig_name", "no_such_pc") == "dig_name"                                          # unknown PC: the tool name stands in
    assert command_for("no_such_tool", "pc_1_1_1_1") == "no_such_tool"                                  # unknown tool: likewise


class OtherWordsEnv(ScriptedEnv):                           # a ScriptedEnv with other raw text
    """A ScriptedEnv whose tools print different raw text (same labels), to show that Bayesian arms read labels only."""

    def run_tool(self, tool):                                                                           # tool -> same label, other words
        """Same label, other words."""
        r = super().run_tool(tool)                                                                      # the scripted answer
        return ToolResult(r.tool, r.host, f"completely different text for {tool}\n" * 7, r.seconds, 7, 99, 0, 0, r.label, r.abnormal)  # other output, same label


def test_bayesian_arms_read_labels_only_so_raw_text_changes_nothing(world):                             # Bayesian arms read labels only
    m = make_model(world, overrides={"K_max": 4})                                                       # four tests, then escalate
    labels = {**ALL_OK, "dig_name": "timeout", "ping_web": "loss"}                                      # a mix of labels
    for arm in (make_arm_a(m, order_fn_for(m)), make_arm_e(m), make_arm_ek(m, 3.0)):                    # A, E and E x 3
        same = run_incident(ScriptedEnv("slow", labels, {}), arm, "0.99", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock())  # one text
        other = run_incident(OtherWordsEnv("slow", labels, {}), arm, "0.99", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock())  # other words
        assert same[0] == other[0] and same[1] == other[1]                                              # identical rows and identical step records


def test_a_failed_repair_enters_the_history_as_an_observation_with_facts_only(world):              # a failed repair enters the history as an observation with facts only
    m = make_model(world)                                                                          # J_max = 3
    probe = HistoryProbe(m)                                                                        # records the history
    env = scripted(m, repairs={F2: {"up": False, "new_failures": ("ospf:r1",)}})                   # every repair fails; the first one also breaks OSPF
    run_incident(env, probe, "0.1", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock())  # three failed repairs, then escalation
    entries = [e for e in probe.seen[-1] if e[0].startswith("repair_")]                            # failed repairs seen before the last decision
    assert len(entries) == 2 and all(len(e) == 4 and e[3] == "fail" for e in entries)              # (tool, command, raw output, label)
    name, command, output, label = entries[0]                                                      # the first one
    assert name.startswith("repair_") and name in command and "wait 10 s" in command               # what was done
    assert "changed something" in output and "still fails" in output and "not restored" in output  # what was seen, nothing more


def test_failed_repair_entry_states_new_failures_when_there_are_some():                                 # a failed-repair entry states new failures when there are some
    from contracts import RepairResult                                                                  # the record the entry is built from
    broke = failed_repair_entry(RepairResult("repair_x", "h", 3.0, True, False, 7.0, False, ("ospf:r1", "named"), ()))  # a no-op repair that broke two things
    assert broke[0] == "repair_x" and broke[3] == "fail" and "found nothing to change" in broke[2] and "ospf:r1, named" in broke[2] and "7 s" in broke[2]  # facts
    clean = failed_repair_entry(RepairResult("repair_x", "h", 3.0, True, True, 7.0, False, (), ()))     # a repair that broke nothing
    assert "It broke" not in clean[2]                                                                   # no invented damage


def test_arm_c_runs_end_to_end_on_the_real_prompt_builder_with_the_mock_provider(world):                # arm C runs end to end on the real prompt builder with the mock provider
    llm = pytest.importorskip("agent.llm")                                                              # the arm C module, if present
    m = make_model(world, overrides={"K_max": 3})                                                       # three tests at most
    seen = []                                                                                           # (ticket text, history) of every call

    class Recording(llm.MockProvider):                                                                  # the real mock, plus a log of its arguments
        def belief(self, ticket, history, order_seed=None):                                             # ticket text, history, order seed -> as the mock, after recording
            seen.append((ticket, list(history)))                                                        # remember
            return super().belief(ticket, history, order_seed=order_seed)                               # builds the real prompt from this history, so a malformed entry would raise here

    mock = Recording(lambda ticket, history: [1.0] * N)                                                 # a flat oracle: never sure enough, so it keeps testing
    arm = ModelArm("C", mock, m, "none")                                                                # priced as free: a dry run
    env = scripted(m, ticket="dns_fail", labels={**ALL_OK, "dig_name": "timeout"})                      # scripted world
    res, steps = run_incident(env, arm, "0.9", m, meta(), result_cls=ExtendedResult, cpu_clock=TickClock(), allow_mock=True)  # a dry run
    assert [len(h) for _, h in seen] == [0, 1, 2, 3] and all(t == TICKET_OUTPUT["dns_fail"] for t, _ in seen)  # ticket text every time, one more observation per call
    assert all(len(e) == 4 for _, h in seen for e in h) and seen[-1][1][0][1] == command_for(seen[-1][1][0][0], "pc_1_1_1_1")  # (tool, command, output, label)
    prompt = llm.build_messages(*seen[-1])[0]["content"]                                                # the arm C prompt for the last call
    assert "connection refused" in prompt and seen[-1][1][0][0] in prompt and seen[-1][1][0][1] in prompt  # ticket text, tool and command are in the prompt
    assert res.provider_tag == "mock:mock-1" and res.arm == "C" and res.n_tests == 3 and res.escalation_reason == "k_max"  # tagged as a mock; K_max stopped it
    assert mock.stats()["calls"] == 4 and (res.tokens_in, res.tokens_out) == (mock.stats()["tokens_in"], mock.stats()["tokens_out"])  # tokens are the provider's own


def test_arm_d_runs_end_to_end_on_the_jev_mock(world):                                                  # arm D runs end to end on the Jev mock
    jev = pytest.importorskip("agent.jev")                                                              # the arm D module, if present
    m = make_model(world, overrides={"K_max": 2})                                                       # two tests at most
    mock = jev.make_jev_mock(lambda ticket, history: [1.0] * N)                                         # a flat oracle
    env = scripted(m, ticket="slow")                                                                    # all tests print ok
    res, _ = run_incident(env, ModelArm("D", mock, m, "none"), "0.9", m, meta(), result_cls=ExtendedResult, cpu_clock=TickClock(), allow_mock=True)  # dry run
    assert res.arm == "D" and res.n_tests == 2 and res.provider_tag == "mock:mock-jev" and mock.stats()["calls"] == 3  # three belief calls, tagged as a mock


def test_a_mock_provider_cannot_label_results_unless_a_dry_run_is_declared(world):                      # a mock provider cannot label results unless a dry run is declared
    llm = pytest.importorskip("agent.llm")                                                              # the arm C module, if present
    m = make_model(world)                                                                               # frozen limits
    arm = ModelArm("C", llm.MockProvider(lambda ticket, history: [1.0] * N), m, "none")                 # a mock behind arm C
    env = scripted(m, ticket="slow")                                                                    # scripted world
    with pytest.raises(llm.MockNotAllowed):                                                             # refused before the incident starts
        run_incident(env, arm, "0.9", m, meta(), result_cls=ExtendedResult, cpu_clock=TickClock())      # no allow_mock
    assert env.calls == []                                                                              # nothing ran, nothing was paid
    assert provider_tag(arm, allow_mock=True) == "mock:mock-1" and provider_tag(make_arm_e(m), allow_mock=False) == "none"  # Bayesian arms are tagged 'none'


def test_a_provider_without_a_tag_is_tagged_with_its_price_list_key(world):                             # a provider without a tag is tagged with its price-list key
    m = make_model(world)                                                                               # frozen limits
    assert provider_tag(ModelArm("C", FakeProvider(confident(2)), m, "anthropic"), allow_mock=False) == "anthropic"  # no result_tag method: the key


def test_run_batch_passes_the_dry_run_switch_down(world, data, model, tmp_path):                        # run_batch passes the dry-run switch down
    llm = pytest.importorskip("agent.llm")                                                              # the arm C module, if present
    arm = ModelArm("C", llm.MockProvider(lambda ticket, history: [1.0] * N), model, "none")             # a mock behind arm C
    def make_env(inc):                                                                                  # a fresh replay per incident
        return ReplayEnv(None, None, world["calibration_dict"], inc["instance_id"], inc["seed"], data=data)  # recorded world
    incidents = scoring_incidents(world, 1)[:1]                                                         # one incident
    with pytest.raises(llm.MockNotAllowed):                                                             # refused by default
        run_batch([arm], ["0.9"], incidents, make_env, model, "replay", tmp_path / "a", result_cls=PlausibleResult, cpu_clock=TickClock())  # run
    rows = run_batch([arm], ["0.9"], incidents, make_env, model, "replay", tmp_path / "b", result_cls=ExtendedResult, cpu_clock=TickClock(), allow_mock=True)  # dry run
    assert rows[0].provider_tag == "mock:mock-1"                                                        # recorded in the row


# ---- option order: the runner gives model arms (incident seed, step), and the provider's record is logged per step ---------
def uniform_arm(model, name="C", **kw):                       # model, arm name, provider options -> (ModelArm, its recording provider)
    """A model arm whose provider always answers 'no idea' (so it keeps testing), with a fake provider that records order seeds."""
    provider = FakeProvider(np.full(N, 1.0 / N), **kw)        # flat belief, recorded calls
    return ModelArm(name, provider, model, "none"), provider  # priced as free: no price list needed


def test_model_arms_get_incident_seed_and_step_as_order_seed_and_bayesian_arms_get_none(world):         # model arms get (incident seed, step) as order seed; Bayesian arms get none
    m = make_model(world, overrides={"K_max": 1})                                                       # one test, then escalate
    arm, provider = uniform_arm(m)                                                                      # flat belief
    run_incident(scripted(m), arm, "0.99", m, meta(seed=777), result_cls=PlausibleResult, cpu_clock=TickClock())  # two belief calls
    assert provider.seeds == [(777, 1), (777, 2)]                                                       # (incident seed, number of the step the decision leads to): after the ticket, then after one test
    assert arm.wants_order_seed and not getattr(make_arm_e(m), "wants_order_seed", False)               # only model arms shuffle options


def test_the_side_log_keeps_each_model_calls_record_keyed_by_the_step_it_leads_to(world):               # the side log keeps each model call's record, keyed by the step it leads to
    m = make_model(world, overrides={"K_max": 2})                                                       # two tests, then escalate
    arm, provider = uniform_arm(m, latency_s=0.0)                                                       # flat belief
    side = {}                                                                                           # filled by the runner
    _, steps = run_incident(scripted(m), arm, "0.99", m, meta(seed=5), result_cls=PlausibleResult, cpu_clock=TickClock(), side=side)  # run
    assert [s.kind for s in steps] == ["ticket", "test", "test", "escalate"] and sorted(side) == [1, 2, 3]  # one record per decision, keyed by the step that follows it
    for step, record in side.items():                                                                   # each record
        assert record["order_seed"] == [5, step] and sorted(record["order"]) == list(range(N))          # the seed it was drawn from, and a permutation of the nine options
        assert record["sampling"] == "fake" and record["tokens_in"] == 1200 and record["parse_failed"] is False  # the provider's own fields, unchanged
    assert side[3]["order"] == list(provider.last_call["order"])                                        # the last record is what the provider reports for its last call
    assert len({tuple(r["order"]) for r in side.values()}) > 1                                          # the order changes from call to call
    json.dumps(side)                                                                                    # and it is JSON


def test_without_a_side_dict_or_for_bayesian_arms_nothing_is_logged(world):                             # without a side dict, or for Bayesian arms, nothing is logged
    m = make_model(world, overrides={"K_max": 1})                                                       # one test
    arm, _ = uniform_arm(m)                                                                             # flat belief
    run_incident(scripted(m), arm, "0.99", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock())  # no side dict: must not fail
    side = {}                                                                                           # for a Bayesian arm
    run_incident(scripted(m), make_arm_e(m), "0.99", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock(), side=side)  # arm E
    assert side == {}                                                                                   # Bayesian arms make no model calls


def test_the_same_incident_seed_gives_the_same_orders_and_another_seed_other_ones(world):               # the same incident seed gives the same orders, another seed other ones
    m = make_model(world, overrides={"K_max": 3})                                                       # three tests
    def orders(seed):                                                                                   # option orders of one run
        arm, _ = uniform_arm(m)                                                                         # flat belief
        side = {}                                                                                       # filled by the runner
        run_incident(scripted(m), arm, "0.99", m, meta(seed=seed), result_cls=PlausibleResult, cpu_clock=TickClock(), side=side)  # run
        return [tuple(side[k]["order"]) for k in sorted(side)]                                          # orders in step order
    assert orders(11) == orders(11)                                                                     # paired across taus and arms: same (seed, step), same shuffle
    assert orders(11) != orders(12)                                                                     # another incident, other shuffles


def test_real_mock_providers_that_demand_an_order_seed_work_through_the_runner(world):                  # real mock providers that demand an order seed work through the runner
    llm = pytest.importorskip("agent.llm")                                                              # the arm C module, if present
    jev = pytest.importorskip("agent.jev")                                                              # the arm D module, if present
    m = make_model(world, overrides={"K_max": 2})                                                       # two tests
    for make, tag in ((lambda: llm.MockProvider(lambda t, h: [1.0] * N, require_order_seed=True), "mock:mock-1"),  # both mocks, built by small factories
                      (lambda: jev.make_jev_mock(lambda t, h: [1.0] * N, require_order_seed=True), "mock:mock-jev")):  # arms C and D
        provider = make()                                                                               # a mock that refuses calls without an order seed
        side = {}                                                                                       # filled by the runner
        res, _ = run_incident(scripted(m, ticket="dns_fail"), ModelArm("X", provider, m, "none"), "0.9", m, meta(seed=3), result_cls=ExtendedResult,  # the runner always passes the seed
                              cpu_clock=TickClock(), allow_mock=True, side=side)                        # the runner always passes the seed
        assert res.provider_tag == tag and sorted(side) == [1, 2, 3]                                    # three calls, all logged
        assert all(r["order_seed"] == [3, k] and r["sampling"] == provider.sampling for k, r in side.items())  # the provider's own seed echo and sampling note
        with pytest.raises(ValueError, match="order_seed is required"):                                 # outside the runner a call without a seed is refused
            ModelArm("X", make(), m, "none").stated_belief(np.full(N, 1.0 / N), [("ticket", "user check", "text", "slow")])  # no seed


def test_run_batch_writes_the_model_call_next_to_the_step_not_inside_it(world, data, model, tmp_path):  # run_batch writes the model call next to the step, not inside it
    m = make_model(world, overrides={"K_max": 2})                                                       # two tests, then escalate
    arm, _ = uniform_arm(m)                                                                             # flat belief
    def make_env(inc):                                                                                  # fresh replay per incident
        return ReplayEnv(None, None, world["calibration_dict"], inc["instance_id"], inc["seed"], data=data)  # recorded world
    run_batch([arm, make_arm_e(m)], ["0.99"], scoring_incidents(world, 1)[:2], make_env, m, "replay", tmp_path, result_cls=PlausibleResult, cpu_clock=TickClock())  # two arms
    model_lines = [json.loads(l) for l in open(tmp_path / "raw" / "steps" / "replay" / "C.jsonl", encoding="utf-8")]  # arm C steps
    bayes_lines = [json.loads(l) for l in open(tmp_path / "raw" / "steps" / "replay" / "E.jsonl", encoding="utf-8")]  # arm E steps
    assert all(("model_call" in l) == (l["step"] in (1, 2, 3)) for l in model_lines)                    # on the step that follows each belief call, nowhere else
    assert not any("model_call" in l for l in bayes_lines)                                              # Bayesian arms never have one
    first = next(l for l in model_lines if l["step"] == 1)                                              # the step after the first belief call
    assert set(first) - {"model_call"} == {f.name for f in dataclasses.fields(StepRecord)}              # the StepRecord fields are exactly the contract's
    assert first["model_call"]["order_seed"][1] == 1 and first["model_call"]["sampling"] == "fake"      # order and sampling are in the side record


# ---- building the result row ------------------------------------------------------------------------------------
IDENTITY = {"incident_id": "x", "arm": "E", "tau": "0.9", "mode": "replay", "cost_model": "v1.1-R2", "seed": 1, "fault_id": F0,  # identity block
            "instance_id": "i", "ticket_pc": "pc"}                                                      # the rest of it
COSTS = {"cost_tests_s": 1.0, "cost_repairs_s": 2.0, "cost_damage_s": 0.0, "cost_agent_s": 0.0, "cost_escalation_s": 0.0,  # cost block
         "cost_outage_s": 3.0, "cost_total_s": 6.0, "tokens_in": 0, "tokens_out": 0}                    # the rest of it


def test_build_result_works_with_the_current_contract_record():                            # the current contract record builds from the identity and cost blocks
    with pytest.raises(ValueError, match="n_tests"):                                       # the contract now declares its outcome fields
        build_result(IncidentResult, IDENTITY, COSTS, {"restored": True})                  # an outcome nobody provides is named, not filled silently


def test_build_result_fills_a_plausible_outcome_block():                                                # a plausible outcome block is filled
    outcomes = {"restored": True, "escalated": False, "n_tests": 3, "n_repairs": 1, "n_wrong_repairs": 0, "first_repair_correct": True,  # outcomes
                "first_repair_confidence": 0.93, "new_failures": 0, "t_restore_s": 41.5, "something_else": 1}  # one not in the record
    row = build_result(PlausibleResult, IDENTITY, COSTS, outcomes)                                      # build
    assert row.t_restore_s == 41.5 and row.first_repair_correct is True and not hasattr(row, "something_else")  # picked by field name


def test_build_result_names_any_field_nobody_provides():                                                # a field nobody provides is named
    @dataclass(frozen=True)                                                                             # a record whose outcome block asks for something the runner does not compute
    class Wants(PlausibleResult):                                                                       # plausible fields plus one unknown
        mystery_outcome: float                                                                          # nobody provides this
    with pytest.raises(ValueError, match="mystery_outcome"):                                            # the error names it
        build_result(Wants, IDENTITY, COSTS, {k: 0 for k in ("restored", "escalated", "n_tests", "n_repairs", "n_wrong_repairs",  # all the others
                                                              "first_repair_correct", "first_repair_confidence", "new_failures", "t_restore_s")})  # are fine


def test_build_result_rejects_identity_or_cost_keys_the_record_does_not_have():  # identity or cost keys the record lacks are rejected
    with pytest.raises(ValueError, match="surprise"):                            # a renamed field in the contract must not be dropped silently
        build_result(PlausibleResult, {**IDENTITY, "surprise": 1}, COSTS, {})    # extra identity key


def test_run_incident_with_the_current_contract_record_returns_an_incident_result(world, model):        # run_incident with the current contract record returns an IncidentResult
    res, _ = run_incident(scripted(model, ticket="dns_slow", repairs={F2: {"up": True}}), make_arm_e(model), "0.4", model, meta(F2), cpu_clock=TickClock())  # default result_cls
    assert type(res) is IncidentResult and res.cost_model == "v1.1-R2" and res.mode == "replay" and res.tau == "0.4"  # identity and cost blocks filled


def test_runner_computes_every_outcome_key_the_brief_lists(world, model):                               # the runner computes every outcome key the brief lists
    res, _ = run_incident(scripted(model, ticket="dns_slow", repairs={F2: {"up": True}}), make_arm_e(model), "0.4", model, meta(F2), result_cls=ExtendedResult, cpu_clock=TickClock())  # run
    for key in ("restored", "escalated", "n_tests", "n_repairs", "n_wrong_repairs", "first_repair_correct", "first_repair_confidence",  # the brief's keys
                "repair_confidences", "new_failures", "t_restore_s", "first_repair_fault"):             # more of them
        assert hasattr(res, key)                                                                        # present in the row


# ---- batches ---------------------------------------------------------------------------------------------------------
def test_csv_value_encodes_none_and_structures():                                                       # csv_value encodes None and structures
    assert csv_value(None) == "" and csv_value(3) == 3 and csv_value("a") == "a" and csv_value(True) is True  # scalars
    assert json.loads(csv_value([(0.9, True)])) == [[0.9, True]]                                        # lists become JSON cells


def test_run_batch_pairs_arms_and_writes_the_csv_and_step_logs(world, data, model, tmp_path):           # run_batch pairs the arms and writes the CSV and the step logs
    incidents = scoring_incidents(world, 1)[:4]                                                         # four incidents
    arms = [make_arm_e(model), make_arm_ek(model, 3.0)]                                                 # two arms
    def make_env(inc):                                                                                  # a fresh replay per (incident, arm, tau)
        return ReplayEnv(None, None, world["calibration_dict"], inc["instance_id"], inc["seed"], data=data)  # same draws for everyone
    done = []                                                                                           # progress callbacks
    rows = run_batch(arms, ["0.8", "0.9"], incidents, make_env, model, "replay", tmp_path, result_cls=ExtendedResult, cpu_clock=TickClock(),  # run two arms at two thresholds
                     progress=lambda i, n: done.append((i, n)))                                         # run
    assert len(rows) == 4 * 2 * 2 and done[-1] == (4, 4)                                                # incidents x taus x arms
    table = list(csv.DictReader(open(tmp_path / "incidents_replay.csv", newline="", encoding="utf-8")))  # the CSV
    assert list(table[0]) == [f.name for f in dataclasses.fields(ExtendedResult)]                       # columns are the dataclass fields in order
    assert len({r["incident_id"] for r in table}) == 16                                                 # unique ids
    pairs = {(r["instance_id"], r["seed"], r["tau"]) for r in table}                                    # pairing keys
    assert len(pairs) == 8 and all(sum(1 for r in table if (r["instance_id"], r["seed"], r["tau"]) == p) == 2 for p in pairs)  # one row per arm
    assert all(isinstance(json.loads(r["repair_confidences"]), list) for r in table)                    # structured cells are JSON
    for name in ("E", "Ex3"):                                                                           # one step log per arm
        lines = [json.loads(l) for l in open(tmp_path / "raw" / "steps" / "replay" / f"{name}.jsonl", encoding="utf-8")]  # decode
        assert lines and {l["arm"] for l in lines} == {name} and set(lines[0]) == {f.name for f in dataclasses.fields(StepRecord)}  # StepRecord lines
        ids = {r["incident_id"] for r in table if r["arm"] == name}                                     # incidents of this arm
        assert {l["incident_id"] for l in lines} == ids                                                 # every incident has its steps


def test_run_batch_accepts_an_arm_factory_called_once_per_tau(world, data, model, tmp_path):            # run_batch accepts an arm factory called once per tau
    calls = []                                                                                          # thresholds the factory was asked for
    def factory(tau):                                                                                   # arms may depend on the threshold (arm B is trained per tau)
        calls.append(tau)                                                                               # remember
        return [make_arm_e(model)]                                                                      # the arms for this threshold
    def make_env(inc):                                                                                  # fresh replay
        return ReplayEnv(None, None, world["calibration_dict"], inc["instance_id"], inc["seed"], data=data)  # recorded world
    rows = run_batch(factory, ["0.8", "0.9"], scoring_incidents(world, 1)[:3], make_env, model, "replay", tmp_path, result_cls=PlausibleResult, cpu_clock=TickClock())  # run
    assert calls == ["0.8", "0.9"] and len(rows) == 6                                                   # one call per tau, not per incident


def test_replay_numbers_do_not_depend_on_the_cleanup_label(model):                                      # only the label changed: costs, total and step order are the same as before
    env = scripted(model, ticket="dns_slow", repairs={F2: {"up": True, "new_failures": ("ospf:r1",), "cleanup": 20.0}})  # restores but breaks OSPF
    res, steps = run_incident(env, make_arm_e(model), "0.4", model, meta(F2), result_cls=PlausibleResult, cpu_clock=TickClock())  # run
    assert (res.cost_damage_s, res.restored, res.new_failures) == (20.0, True, 1)                       # numbers as recorded before the change
    assert [(s.kind, s.cost_s) for s in steps[-2:]] == [("verify", steps[-2].cost_s), ("rollback", 20.0)]  # same kinds and costs, so old readers still work


def test_a_failed_measurement_aborts_the_incident_without_a_belief_update(world):                   # a command that did not run is not evidence
    import lab                                                                                      # the error class of a command that could not run
    m = make_model(world)                                                                           # cost model
    env = scripted(m)                                                                               # an incident that would need tests
    def broken(tool):                                                                               # run_tool of an environment whose measurement failed twice
        env.calls.append(("tool", tool))                                                            # remember the call
        raise lab.ExecFailure(lab.ExecResult("pc", "cmd", "", 15.0, -1, True), f"{tool}: docker exec timed out")# no result
    env.run_tool = broken                                                                           # install it
    with pytest.raises(lab.ExecFailure):                                                            # the incident ends as a measurement failure, with no result row
        run_incident(env, make_arm_e(m), "0.99", m, meta(), result_cls=PlausibleResult, cpu_clock=TickClock())# run
    assert [c[0] for c in env.calls] == ["tool"]                                                    # one test asked, nothing after it: no further test, no repair on made-up evidence
