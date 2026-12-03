"""Leakage check (experiments/check_leakage.py) and the E4 driver (experiments/e4_replay.py): planted leaks are caught."""

import csv                                                                                              # incidents file
import json                                                                                             # instances and tables files
import numpy as np                                                                                      # percentile-free helpers
import pytest                                                                                           # fixtures, raises
from contracts import MUST_FAULTS                                                                       # fault order
from experiments import check_leakage                                                                   # under test
from experiments.e4_replay import ARM_NAMES, INCIDENT_SEED_BASE, invisible_scoring, main as e4_main, run_e4, scoring_incidents  # under test
from agent_synth import CONSTANTS, PlausibleResult, build_world, make_model                             # synthetic world and result record


@pytest.fixture                                             # a fresh world for every test
def world(tmp_path):                                        # synthetic bank, matrix, tables and calibration
    """A fresh synthetic world per test (tests below tamper with its files)."""
    return build_world(tmp_path / "world")                  # bank, matrix, tables, calibration


def order_fn(model):                                                                             # model -> stand-in for tools.arm_a.fixed_order
    """A stand-in for tools.arm_a.fixed_order."""
    return lambda cost_s: sorted(cost_s, key=lambda t: (cost_s[t], list(model.tools).index(t)))  # ascending cost, ties by tool order


def e4(world, out, **kw):                                                                               # world, output folder, options -> result rows
    """Run E4 on the synthetic world with the stand-in order function."""
    model = make_model(world)                                                                           # for the order stand-in
    args = dict(bank_dir=world["bank"], matrix_csv=world["matrix"], tables_path=world["tables"], calibration_path=world["calibration"],  # inputs
                constants_path=CONSTANTS, out_dir=out, order_fn=order_fn(model), result_cls=PlausibleResult, quiet=True)  # settings
    args.update(kw)                                                                                     # per-test changes
    return run_e4(**args)                                                                               # run


def rewrite_instances(world, change):                                                           # world, change function -> edits instances.jsonl in place
    """Apply change(list of instance dicts) to instances.jsonl in place."""
    path = world["bank"] / "instances.jsonl"                                                    # the file
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]  # read
    change(rows)                                                                                # tamper
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")              # write back


def test_a_clean_world_has_no_leaks(world):                                                            # a clean world has no leaks
    incidents = scoring_incidents(world["bank"], 2)                                                    # the scoring incidents
    assert check_leakage.find_leaks(world["bank"], world["tables"], world["matrix"], incidents) == []  # nothing found


def test_a_tuning_instance_in_the_scoring_incidents_is_caught(world):                                   # a tuning instance among the scoring incidents is caught
    incidents = scoring_incidents(world["bank"], 1)                                                     # clean incidents
    tuning = next(i for i in world["instances"] if i["split"] == "tuning")                              # a tuning instance
    incidents.append({"instance_id": tuning["instance_id"], "fault_id": tuning["fault_id"], "ticket_pc": "pc", "seed": 1})  # planted leak
    leaks = check_leakage.find_leaks(world["bank"], incidents=incidents)                                # check
    assert len(leaks) == 1 and tuning["instance_id"] in leaks[0] and "tuning" in leaks[0]               # named, with its split


def test_an_instance_unknown_to_the_bank_in_the_incidents_is_caught(world):                # an unknown instance among the incidents is caught
    leaks = check_leakage.find_leaks(world["bank"], incidents=[{"instance_id": "ghost"}])  # check
    assert len(leaks) == 1 and "ghost" in leaks[0] and "not in the bank" in leaks[0]       # reported


def test_incidents_can_be_read_from_the_csv(world, tmp_path):                   # incidents can be read from the CSV file
    tuning = next(i for i in world["instances"] if i["split"] == "tuning")      # a tuning instance
    path = tmp_path / "incidents_replay.csv"                                    # a results file
    with open(path, "w", newline="", encoding="utf-8") as f:                    # write it
        w = csv.DictWriter(f, fieldnames=["incident_id", "instance_id"])        # two columns suffice
        w.writeheader()                                                         # header
        w.writerow({"incident_id": "x", "instance_id": tuning["instance_id"]})  # the leaked incident
    leaks = check_leakage.find_leaks(world["bank"], incidents=str(path))        # check the written file
    assert len(leaks) == 1 and tuning["instance_id"] in leaks[0]                # caught


def test_tables_built_with_scoring_runs_are_caught(world, tmp_path):                            # tables built with scoring runs are caught
    tables = json.loads(world["tables"].read_text(encoding="utf-8"))                            # the clean tables
    assert check_leakage.find_leaks(world["bank"], str(world["tables"])) == []                  # clean as written
    tables["n_runs"]["ping_web"][MUST_FAULTS[0]] += 5                                           # the tables claim five more runs than the tuning split holds: one scoring instance leaked in
    bad = tmp_path / "tables_leaky.json"                                                        # planted
    bad.write_text(json.dumps(tables), encoding="utf-8")                                        # write
    leaks = check_leakage.find_leaks(world["bank"], str(bad))                                   # check
    assert len(leaks) == 1 and "ping_web" in leaks[0] and "scoring runs leaked in" in leaks[0]  # caught


def test_a_scoring_instance_in_the_repair_matrix_is_caught(world, tmp_path):                       # a scoring instance in the repair matrix is caught
    scoring = next(i for i in world["instances"] if i["split"] == "scoring")                       # a scoring instance
    lines = world["matrix"].read_text(encoding="utf-8").splitlines()                               # the matrix
    cells = lines[1].split(",")                                                                    # the first data row
    cells[0] = scoring["instance_id"]                                                              # relabel it with a scoring instance
    bad = tmp_path / "matrix_leaky.csv"                                                            # planted
    bad.write_text("\n".join([lines[0], ",".join(cells)] + lines[2:]) + "\n", encoding="utf-8")    # write
    leaks = check_leakage.find_leaks(world["bank"], matrix_csv=str(bad))                           # check
    assert len(leaks) == 1 and scoring["instance_id"] in leaks[0] and "repair matrix" in leaks[0]  # caught


def test_inconsistent_splits_and_seeds_are_caught(world):                           # inconsistent splits and seeds are caught
    def tamper(rows):                                                               # change three instances
        rows[0]["seed"] = 1500                                                      # a tuning instance with a scoring seed
        next(r for r in rows if r["split"] == "scoring")["seed"] = 3                # a scoring instance with a tuning seed
        rows.append(dict(rows[1], split="scoring"))                                 # the same instance filed in both splits
    rewrite_instances(world, tamper)                                                # plant
    text = " | ".join(check_leakage.find_leaks(world["bank"]))                      # all messages
    assert "seed 1500" in text and "tuning range" in text and "two splits" in text  # all three found


def test_runs_whose_split_disagrees_with_their_instance_are_caught(world):                              # runs whose split disagrees with their instance are caught
    victim = next(i for i in world["instances"] if i["split"] == "scoring")                             # a scoring instance
    rewrite_instances(world, lambda rows: [r.update(split="tuning") for r in rows if r["instance_id"] == victim["instance_id"]])  # now filed as tuning
    leaks = check_leakage.find_leaks(world["bank"])                                                     # check
    assert any(victim["instance_id"] in m and "carry a split" in m for m in leaks)                      # its runs still say scoring


def test_the_command_line_prints_leaks_and_returns_one(world, capsys, tmp_path):                        # the command line prints leaks and returns 1
    assert check_leakage.main(["--bank", str(world["bank"]), "--tables", str(world["tables"]), "--matrix", str(world["matrix"]),  # a clean bank, and an absent incidents file is skipped
                               "--incidents", str(tmp_path / "absent.csv")]) == 0                       # clean, and an absent incidents file is skipped
    assert "no leakage found" in capsys.readouterr().out                                                # verdict
    tables = json.loads(world["tables"].read_text(encoding="utf-8"))                                    # tamper with the tables
    tables["n_runs"]["dig_name"][MUST_FAULTS[1]] += 1                                                   # one run too many
    world["tables"].write_text(json.dumps(tables), encoding="utf-8")                                    # write back
    assert check_leakage.main(["--bank", str(world["bank"]), "--tables", str(world["tables"]), "--matrix", str(world["matrix"])]) == 1  # leak
    assert "LEAK:" in capsys.readouterr().out                                                           # printed


# ---- E4 driver ---------------------------------------------------------------------------------------------------
def test_scoring_incidents_cover_visible_scoring_instances_with_unique_seeds(world):                    # scoring incidents: visible scoring instances with unique seeds
    rewrite_instances(world, lambda rows: next(r for r in rows if r["split"] == "scoring").update(visible=False))  # one invisible instance
    incidents = scoring_incidents(world["bank"], 3)                                                     # three replays each
    assert len(incidents) == (27 - 1) * 3                                                               # invisible instances are excluded from scoring
    assert invisible_scoring(world["bank"]) == {MUST_FAULTS[0]: 1}                                      # and the exclusion is reported per fault
    assert len({i["seed"] for i in incidents}) == len(incidents) and min(i["seed"] for i in incidents) >= INCIDENT_SEED_BASE  # unique, apart from instance seeds
    assert {i["fault_id"] for i in incidents} == set(MUST_FAULTS) and all(i["ticket_pc"] for i in incidents)  # identity filled in
    assert incidents == scoring_incidents(world["bank"], 3)                                             # deterministic


def test_e4_runs_arms_a_e_ex3_at_tau_09_and_writes_the_results(world, tmp_path):                        # E4 runs A, E and Ex3 at tau 0.9 and writes the results
    rows = e4(world, tmp_path / "out", arms=("A", "E", "Ex3"), taus=("0.9",), n_per_instance=2)         # 27 instances x 2 replays x 3 arms
    assert len(rows) == 27 * 2 * 3                                                                      # every arm on every incident
    table = list(csv.DictReader(open(tmp_path / "out" / "incidents_replay.csv", newline="", encoding="utf-8")))  # the CSV
    assert len(table) == len(rows) and {r["arm"] for r in table} == {"A", "E", "Ex3"} and {r["tau"] for r in table} == {"0.9"}  # contents
    assert {r["mode"] for r in table} == {"replay"} and {r["cost_model"] for r in table} == {"v1.1-R2"}  # identity
    for arm in ("A", "E", "Ex3"):                                                                       # a step log per arm
        assert (tmp_path / "out" / "raw" / "steps" / "replay" / f"{arm}.jsonl").stat().st_size > 0      # written
    wrong = {a: sum(int(r["n_wrong_repairs"]) for r in table if r["arm"] == a) for a in ("E", "Ex3")}   # wrong repairs
    assert wrong["Ex3"] >= wrong["E"]                                                                   # the overconfident arm is not safer


def test_e4_trains_arm_b_once_per_tau_on_the_bank(world, tmp_path):                                     # E4 trains arm B once per tau on the bank
    trained = []                                                                                        # thresholds the tree was trained for
    def train_fn(samples, costs, tau, max_depth=6, min_leaf=5):                                         # stands in for repair.arm_b.train_tree
        trained.append((tau, len(samples)))                                                             # remember
        return {}                                                                                       # a tree
    rows = e4(world, tmp_path / "out", arms=("B",), taus=("0.8", "0.9"), n_per_instance=1, train_fn=train_fn, step_fn=lambda *a: ("escalate",))  # B only
    assert trained == [(0.8, 2000), (0.9, 2000)]                                                        # one tree per threshold, 2,000 tuning incidents each
    assert len(rows) == 27 * 2 and {r.arm for r in rows} == {"B"}                                       # B ran on every incident at both thresholds


def test_e4_schedule_tau_trains_arm_b_at_the_mean_threshold(world, tmp_path):                           # with tau 'schedule' arm B is trained at the mean threshold
    trained = []                                                                                        # thresholds the tree was trained for
    def train_fn(samples, costs, tau, max_depth=6, min_leaf=5):                                         # stand-in
        trained.append(tau)                                                                             # remember
        return {}                                                                                       # a tree
    e4(world, tmp_path / "out", arms=("B",), taus=("schedule",), n_per_instance=1, train_fn=train_fn, step_fn=lambda *a: ("escalate",))  # schedule
    model = make_model(world)                                                                           # to compute the expected mean
    assert trained == [pytest.approx(float(np.mean([model.tau(f, "schedule") for f in model.faults])))]  # a single number for the tree


def test_e4_effort_unit_and_r3_variants_run_and_label_themselves(world, tmp_path):                      # the effort-unit and R3 variants run and label themselves
    units = e4(world, tmp_path / "u", arms=("E",), taus=("0.9",), n_per_instance=1, use_effort_units=True)  # sensitivity item 6
    assert {r.cost_model for r in units} == {"v1.1-R2-units"}                                           # labelled
    r3 = e4(world, tmp_path / "r3", arms=("E",), taus=("0.9",), n_per_instance=1, reading="R3")         # sensitivity item 2
    assert {r.cost_model for r in r3} == {"v1.1-R3"}                                                    # labelled; R3 reads the price rule, no bank measurement


def test_e4_refuses_to_start_when_the_tables_leak(world, tmp_path):                # E4 refuses to start when the tables leak
    tables = json.loads(world["tables"].read_text(encoding="utf-8"))               # tamper with the tables
    tables["n_runs"]["ping_web"][MUST_FAULTS[0]] += 5                              # scoring runs leaked in
    world["tables"].write_text(json.dumps(tables), encoding="utf-8")               # write back
    with pytest.raises(SystemExit, match="leakage"):                               # the run refuses
        e4(world, tmp_path / "out", arms=("E",), taus=("0.9",), n_per_instance=1)  # try
    assert not (tmp_path / "out" / "incidents_replay.csv").exists()                # and wrote nothing


def test_e4_refuses_arms_c_and_d_without_a_belief_provider(world, tmp_path):       # arms C and D are refused here
    with pytest.raises(ValueError, match="ModelArm"):                              # point at the right tool
        e4(world, tmp_path / "out", arms=("C",), taus=("0.9",), n_per_instance=1)  # not available here


def test_arm_names_are_the_ones_without_api_keys():             # the arm names that need no API key
    assert ARM_NAMES == ("A", "B", "E", "Ex0.5", "Ex2", "Ex3")  # C and D plug in through ModelArm


def test_e4_command_line_runs_with_the_standard_options(world, tmp_path):                               # the standard command line runs and writes the table
    out = tmp_path / "cli_out"                                                                          # results folder
    code = e4_main(["--arms", "E,Ex3", "--taus", "0.9", "--n", "1", "--bank", str(world["bank"]), "--matrix", str(world["matrix"]),  # the CLI with a small run
                    "--tables", str(world["tables"]), "--calibration", str(world["calibration"]), "--constants", str(CONSTANTS), "--out-dir", str(out)])  # CLI
    table = list(csv.DictReader(open(out / "incidents_replay.csv", newline="", encoding="utf-8")))      # the written table
    assert code == 0 and len(table) == 27 * 1 * 2 and {r["arm"] for r in table} == {"E", "Ex3"}         # every incident, both arms
    assert list(table[0])[:3] == ["incident_id", "arm", "tau"] and "cost_total_s" in table[0]           # the contract's identity and cost columns


def test_fresh_live_instances_are_accepted_when_allowed(world):                                # E5 draws new instances that the bank never saw
    leaks = check_leakage.find_leaks(world["bank"], incidents=[{"instance_id": "ghost"}], allow_fresh=True)  # check with the live option
    assert leaks == []                                                                         # an unseen instance cannot carry tuning data


def test_a_tuning_instance_is_still_caught_when_fresh_ones_are_allowed(world):                 # the live option must not hide a real leak
    tuning = next(i for i in world["instances"] if i["split"] == "tuning")                     # a tuning instance
    leaks = check_leakage.find_leaks(world["bank"], incidents=[{"instance_id": tuning["instance_id"]}], allow_fresh=True)  # planted leak
    assert len(leaks) == 1 and "tuning" in leaks[0]                                            # still reported
