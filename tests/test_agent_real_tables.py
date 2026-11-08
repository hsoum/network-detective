"""Contract check with the tools package: the real likelihood builder and the real 15-tool catalogue feed the cost model and the replay."""

import json                                                 # tables file
import numpy as np                                          # array comparisons
import pytest                                               # fixtures, importorskip
import agent_synth as S                                     # the synthetic world generator, re-targeted at the real catalogue below
from agent.arms import make_arm_a, make_arm_e, make_arm_ek  # arms
from agent.env import ReplayEnv, load_replay_data           # replay environment
from agent.runner import run_incident                       # the loop
from contracts import MUST_FAULTS                           # fault order
from cost.model import CostModel                            # under test
from experiments import check_leakage                       # leakage check on the real tables' n_runs


@pytest.fixture                                                                                         # a fresh world for every test
def real(tmp_path, monkeypatch):                                                                        # tmp folder, monkeypatch -> the real-catalogue bank, the real tables and the world's own tables
    """A bank over the real 15 tools and their real label sets, the real tables built from it, and the world's own tables for comparison."""
    catalog = pytest.importorskip("tools.catalog")                                                      # Amani's catalogue
    likelihood = pytest.importorskip("tools.likelihood")                                                # Amani's table builder
    tools = {}                                                                                          # tool -> (labels, base seconds, lines, tokens, bytes sent, hops), real names and labels
    for i, name in enumerate(catalog.TOOL_NAMES):                                                       # each of the 15 tools
        spec = catalog.BY_NAME[name]                                                                    # its catalogue row
        tools[name] = (spec.labels, 0.3 + 0.1 * i, 5 + i, 50 + 5 * i, 1000 if spec.sends_traffic else 0, spec.hops)  # invented sizes
    signature = {fault: {catalog.TOOL_NAMES[(2 * j + k) % 15]: (catalog.LABELS[catalog.TOOL_NAMES[(2 * j + k) % 15]][1], 0.85) for k in (0, 1, 5)}  # each fault shows on three tools
                 for j, fault in enumerate(MUST_FAULTS)}                                                # each fault shows on three tools, with the tool's first abnormal label
    monkeypatch.setattr(S, "TOOLS", tools)                                                              # the generator now uses the real tool set
    monkeypatch.setattr(S, "SIGNATURE", signature)                                                      # and these signatures
    world = S.build_world(tmp_path / "w", seed=3)                                                       # bank, matrix, the world's own tables (alpha 0.5) and calibration
    tables = likelihood.build_tables(str(world["bank"]), "tuning", alpha=0.5)                           # the real builder on the same bank
    path = tmp_path / "real_tables.json"                                                                # as the CLI would write it
    path.write_text(json.dumps(tables), encoding="utf-8")                                               # keys of alpha_cv become strings, as in the real file
    return {"world": world, "tables": tables, "path": path, "catalog": catalog}                         # everything the tests need


def test_the_real_tables_load_into_the_cost_model_with_all_fifteen_tools(real):                         # the real tables load into the cost model with all fifteen tools
    model = CostModel(S.CONSTANTS, real["path"], real["world"]["calibration"])                          # R2 over the real tables
    assert model.tools == tuple(real["catalog"].TOOL_NAMES) and len(model.tools) == 15                  # the frozen catalogue order
    assert all(model.labels(t) == tuple(real["catalog"].LABELS[t]) and model.labels(t)[0] == "ok" for t in model.tools)  # label sets, ok first
    assert all(model.reading_effort(t) > 0.0 and model.expected_test_cost(t, np.full(9, 1 / 9)) > 0.0 for t in model.tools)  # every tool has a positive cost
    assert model.label == "v1.1-R2" and np.isfinite(model.c_ref) and all(model.allowed(t) for t in model.tools)  # none breaks the traffic cap here


def test_the_real_and_the_synthetic_builders_agree_on_orientation_and_medians(real):              # the real and the synthetic builders agree on orientation and medians
    mine, theirs = real["world"]["tables_dict"], real["tables"]                                   # same bank, same smoothing
    for tool in real["catalog"].TOOL_NAMES:                                                       # every tool
        assert theirs["tools"][tool]["labels"] == mine["tools"][tool]["labels"]                   # rows are labels, in catalogue order
        assert np.allclose(theirs["tools"][tool]["p"], mine["tools"][tool]["p"])                  # p[i][j] = P(label i | fault j): same orientation, same numbers
        assert theirs["runtime_median_s"][tool] == pytest.approx(mine["runtime_median_s"][tool])  # medians per fault
        keys = ("lines_median", "tokens_median", "bytes_median", "hops")                          # sizes, traffic and hops
        assert tuple(theirs[k][tool] for k in keys) == tuple(mine[k][tool] for k in keys)         # agree too
        assert theirs["n_runs"][tool] == mine["n_runs"][tool]                                     # runs behind each cell
    order = [mine["ticket"]["labels"].index(label) for label in theirs["ticket"]["labels"]]       # their ticket labels in my order
    assert np.allclose(np.array(theirs["ticket"]["p"]), np.array(mine["ticket"]["p"])[order])     # same ticket likelihoods, after matching label names


def test_the_real_tables_give_no_false_leak_alarm(real):                                                # the real tables give no false leak alarm
    scoring = [{"instance_id": i["instance_id"]} for i in real["world"]["instances"] if i["split"] == "scoring"]  # the scoring incidents
    leaks = check_leakage.find_leaks(real["world"]["bank"], str(real["path"]), real["world"]["matrix"], scoring)  # n_runs of the real tables vs tuning runs in the bank
    assert leaks == []                                                                                  # the real n_runs equals the tuning run counts exactly


def test_arms_a_e_and_ex3_run_end_to_end_on_the_real_tables_and_the_real_fixed_order(real):             # arms A, E and Ex3 run end to end on the real tables and the real fixed order
    world = real["world"]                                                                               # bank, matrix, calibration
    model = CostModel(S.CONSTANTS, real["path"], world["calibration"])                                  # R2 over the real tables
    data = load_replay_data(world["bank"], world["matrix"])                                             # recorded world
    arms = [make_arm_a(model), make_arm_e(model), make_arm_ek(model, 3.0)]                              # arm A uses the real tools.arm_a.fixed_order
    assert sorted(arms[0].order) == sorted(model.tools) and arms[0].order == pytest.importorskip("tools.arm_a").fixed_order(  # every tool, cheapest first
        {t: model.expected_test_cost(t, np.full(9, 1 / 9)) for t in model.tools})                       # the same ranking the other package gives
    scoring = [i for i in world["instances"] if i["split"] == "scoring"][::3]                           # nine scoring instances
    for arm in arms:                                                                                    # each arm
        for k, inst in enumerate(scoring):                                                              # each instance
            env = ReplayEnv(None, None, world["calibration_dict"], inst["instance_id"], 100000 + k, data=data)  # replay
            res, steps = run_incident(env, arm, "0.9", model, {"seed": 100000 + k, "instance_id": inst["instance_id"], "fault_id": inst["fault_id"],  # one incident, with the identity the runner needs
                                                               "ticket_pc": "pc_1_1_1_1"}, result_cls=S.PlausibleResult)  # one incident
            assert res.restored != res.escalated and res.cost_total_s > 0.0 and steps[0].kind == "ticket"  # a well-formed incident
            assert all(s.name in model.tools for s in steps if s.kind == "test")                        # only catalogue tools
