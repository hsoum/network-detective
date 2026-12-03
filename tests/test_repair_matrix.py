"""The E2 campaign, offline: the plan, the CSV, resuming, the conditional repeat, and the fresh-session fallback."""
import csv                                                                                  # read back what the campaign wrote
import time                                                                                 # a fake reset must take measurable time
from types import SimpleNamespace                                                           # stand-ins for faults.sampler.InstanceSpec and GroundTruth
import pytest                                                                               # fixtures and expected exceptions
from contracts import MUST_FAULTS, RepairResult                                             # fault ids and the repair record
from repair import matrix                                                                   # module under test
from repair.catalog import REPAIR_NAMES, RepairRun                                          # repair names and the extended repair record
from repair.matrix import COLUMNS, Hooks, Job, jobs_for_fault, needs_second, run_campaign, tuning_by_fault  # code under test

FAULT = "dns_service_down"                                                                  # the fault most tests run on


def spec(fault, k, pc=None, split="tuning"):                                                # a fake InstanceSpec
    return SimpleNamespace(fault_id=fault, split=split, ticket_pc=pc or ("pc_1_1_1_1" if k % 2 == 0 else "pc_2_1_1_1"),  # the fields the campaign reads
                           instance_id=f"{fault}__inst{k}")                                 # only the fields the campaign reads


def instances(fault=FAULT, n=3):                                                            # three tuning instances, like bank_plan
    return [spec(fault, k) for k in range(n)]                                               # inst0, inst1, inst2


def run_of(changed=False, up=False, new=(), seconds=1.0, settle=60.0):                      # a RepairRun with the numbers a test wants
    result = RepairResult("repair_x", "", seconds, True, changed, settle, up, tuple(new), ())  # the record
    return RepairRun(result, 0.4, {}, {})                                                   # plus the extras the matrix records


class World:                                                                                # fake lab, injection, reset and repair, with a log of what happened
    def __init__(self, behaviour=None, reset_results=None, inject_error=None):              # scripted behaviour
        self.behaviour = behaviour or {}                                                    # (true fault, repair fault) -> RepairRun
        self.reset_results = list(reset_results or [])                                      # successive answers of reset(); empty means always healthy
        self.inject_error = inject_error                                                    # exception to raise from inject(), or None
        self.injected: list[str] = []                                                       # instance ids injected, in order
        self.sessions: list[str] = []                                                       # sessions that fresh_session was asked to replace
        self.messages: list[str] = []                                                       # campaign log lines
        self.true_fault = ""                                                                # the fault of the last injection

    def hooks(self) -> Hooks:                                                               # the five collaborators
        def inject(lab, sp):                                                                # fake faults.inject.inject
            if self.inject_error:                                                           # scripted failure
                raise self.inject_error                                                     # as a real injection could
            self.injected.append(sp.instance_id)                                            # remember it
            self.true_fault = sp.fault_id                                                   # the repair needs to know what is broken
            return SimpleNamespace(ticket_pc=sp.ticket_pc, fault_id=sp.fault_id)            # enough of a GroundTruth

        def reset(lab, gt):                                                                 # fake faults.reset.reset
            time.sleep(0.002)                                                               # takes a measurable time
            return self.reset_results.pop(0) if self.reset_results else True                # scripted health

        def fresh(old_id):                                                                  # fake faults.reset.fresh_session
            self.sessions.append(old_id)                                                    # remember what it replaced
            return f"new-session-{len(self.sessions)}"                                      # a new id

        def repair(lab, fault, pc):                                                         # fake catalog.run_repair
            return self.behaviour.get((self.true_fault, fault), run_of())                   # scripted outcome, else "did nothing, still down"
        return Hooks(inject, reset, fresh, repair, lambda sid: SimpleNamespace(session_id=sid))  # make_lab builds a stub Lab

    def lab(self, sid="s0"):                                                                # the Lab passed to the campaign
        return SimpleNamespace(session_id=sid)                                              # only session_id is read


def rows_of(path):                                                                          # the CSV as a list of dicts
    with open(path, newline="") as f:                                                       # written by the campaign
        return list(csv.DictReader(f))                                                      # one dict per row


# ---- the plan ------------------------------------------------------------------------------------
def test_plan_has_five_correct_runs_and_eight_wrong_ones_with_a_conditional_repeat():       # DESIGN section 8, E2
    plan = jobs_for_fault(FAULT, instances())                                               # 13 planned first runs
    assert len(plan) == 13                                                                  # 5 + 8
    correct = [first for first, second in plan if first.correct]                            # the right repair
    assert [(j.rep, j.spec.instance_id) for j in correct] == [(0, f"{FAULT}__inst0"), (1, f"{FAULT}__inst1"), (2, f"{FAULT}__inst2"),  # which instance each right-repair run used
                                                              (3, f"{FAULT}__inst0"), (4, f"{FAULT}__inst1")]  # spread over the three instances
    assert all(second is None for first, second in plan if first.correct)                   # right repairs have no repeat
    wrong = [(first, second) for first, second in plan if not first.correct]                # the other eight
    assert [f.repair for f, _ in wrong] == [n for n in REPAIR_NAMES if n != f"repair_{FAULT}"]  # catalogue order, each once
    assert all(f.rep == 0 and s.rep == 1 and s.repair == f.repair for f, s in wrong)        # the repeat is the same pair, rep 1
    assert all(f.spec is not s.spec for f, s in wrong)                                      # on another instance
    assert {f.spec.instance_id for f, _ in wrong} == {i.instance_id for i in instances()}   # all three instances are used


def test_tuning_by_fault_keeps_tuning_instances_of_the_chosen_fault():                      # scoring and healthy never enter E2
    plan = instances() + [spec(FAULT, 9, split="scoring"), spec("healthy", 0, split="healthy")] + instances("host_incorrect_dns")  # mixed plan
    assert list(tuning_by_fault(plan)) == [FAULT, "host_incorrect_dns"]                     # both faults, plan order
    only = tuning_by_fault(plan, "host_incorrect_dns")                                      # one fault
    assert list(only) == ["host_incorrect_dns"] and len(only["host_incorrect_dns"]) == 3    # its three tuning instances
    assert all(s.split == "tuning" for group in tuning_by_fault(plan).values() for s in group)  # nothing else


def test_needs_second_after_a_change_or_a_new_failure():                                    # DESIGN section 8
    base = {"changed": "False", "new_failures": ""}                                         # a harmless first run
    assert not needs_second(base)                                                           # nothing happened
    assert needs_second({**base, "changed": "True"})                                        # it changed something
    assert needs_second({**base, "new_failures": "named"})                                  # it broke something


# ---- the campaign --------------------------------------------------------------------------------
def test_campaign_writes_every_planned_row_and_repeats_what_did_something(tmp_path):        # end to end with a scripted world
    world = World({(FAULT, FAULT): run_of(changed=True, up=True, settle=0.0, seconds=3.0),  # the right repair works
                   (FAULT, "ospf_neighbor_missing"): run_of(changed=True, settle=60.0),     # a wrong one that always acts: repeated
                   (FAULT, "host_incorrect_dns"): run_of(new=("named",), settle=60.0)})     # a wrong one that breaks something: repeated
    out = tmp_path / "m.csv"                                                                # results file
    n, _ = run_campaign(world.lab(), {FAULT: instances()}, out, world.hooks(), world.messages.append)  # run
    rows = rows_of(out)                                                                     # what was written
    assert n == len(rows) == 5 + 8 + 2                                                      # 13 first runs plus two repeats
    assert list(rows[0]) == list(COLUMNS)                                                   # columns exactly as DATA.md
    repeated = {r["repair"] for r in rows if r["correct"] == "False" and r["rep"] == "1"}   # which wrong pairs ran twice
    assert repeated == {"repair_ospf_neighbor_missing", "repair_host_incorrect_dns"}        # only the two that did something
    right = [r for r in rows if r["correct"] == "True"]                                     # the five right-repair rows
    assert len(right) == 5 and all(r["service_up"] == "True" and r["changed"] == "True" for r in right)  # as scripted
    bad = [r for r in rows if r["new_failures"]]                                            # rows with a new failure
    assert bad and all(float(r["cleanup_seconds"]) > 0 for r in bad)                        # the reset is timed as cleanup
    assert all(float(r["cleanup_seconds"]) == 0 for r in rows if not r["new_failures"])     # and only then
    assert all(r["rollback_seconds"] == "0.0" and r["rollback_ok"] == "" for r in rows)     # no rollback exists (DESIGN section 5)
    assert all(r["instance_id"].startswith(FAULT) and r["fault_id"] == FAULT for r in rows)  # the fault actually present


def test_campaign_is_resumable(tmp_path):                                                   # rows already in the CSV are not run again
    out = tmp_path / "m.csv"                                                                # results file
    first = World({(FAULT, "ospf_neighbor_missing"): run_of(changed=True)})                 # the world of the first run
    run_campaign(first.lab(), {FAULT: instances()}, out, first.hooks(), first.messages.append)  # complete run
    full = rows_of(out)                                                                     # 14 rows
    assert len(full) == 14                                                                  # 5 + 8 + 1 repeat
    again = World({(FAULT, "ospf_neighbor_missing"): run_of(changed=True)})                 # a second run on the finished file
    assert run_campaign(again.lab(), {FAULT: instances()}, out, again.hooks(), again.messages.append)[0] == 0  # nothing to do
    assert again.injected == []                                                             # and nothing was injected
    lines = out.read_text().splitlines()                                                    # cut the file after the 6th attempt: header + 6 rows
    out.write_text("\n".join(lines[:7]) + "\n")                                             # as if the run had been killed
    resumed = World({(FAULT, "ospf_neighbor_missing"): run_of(changed=True)})               # the world of the resumed run
    assert run_campaign(resumed.lab(), {FAULT: instances()}, out, resumed.hooks(), resumed.messages.append)[0] == 8  # the missing 8 rows
    assert {(r["instance_id"], r["repair"], r["rep"]) for r in rows_of(out)} == {(r["instance_id"], r["repair"], r["rep"]) for r in full}  # same set
    assert len(resumed.injected) == 8                                                       # only the missing attempts were injected


def test_resume_still_runs_the_repeat_of_a_recorded_first_run(tmp_path):                    # the repeat depends on the first row, which is in the file
    out = tmp_path / "m.csv"                                                                # results file
    behaviour = {(FAULT, "host_incorrect_dns"): run_of(changed=True)}                       # the first wrong pair does something
    full = World(behaviour)                                                                 # a complete run
    run_campaign(full.lab(), {FAULT: instances()}, out, full.hooks(), full.messages.append)  # run
    rows = rows_of(out)                                                                     # every row written
    is_repeat = lambda r: r["correct"] == "False" and r["rep"] == "1"                       # the conditional repeat of a wrong pair
    assert sum(is_repeat(r) for r in rows) == 1                                             # exactly one in this scenario
    with open(out, "w", newline="") as f:                                                   # rewrite the file without the repeat
        w = csv.DictWriter(f, fieldnames=COLUMNS)                                           # same columns
        w.writeheader()                                                                     # header
        w.writerows(r for r in rows if not is_repeat(r))                                    # all other rows
    resumed = World(behaviour)                                                              # a fresh world
    assert run_campaign(resumed.lab(), {FAULT: instances()}, out, resumed.hooks(), resumed.messages.append)[0] == 1  # only the repeat
    assert resumed.injected == [f"{FAULT}__inst1"]                                          # the first wrong pair ran on inst0, its repeat on the next instance


def test_failed_reset_moves_the_campaign_to_a_fresh_session(tmp_path):                      # DESIGN: last resort
    world = World(reset_results=[True, False])                                              # preflight ok, reset after the first attempt fails
    out = tmp_path / "m.csv"                                                                # results file
    _, final = run_campaign(world.lab("old"), {FAULT: instances()}, out, world.hooks(), world.messages.append)  # run
    assert final.session_id == "new-session-1"                                              # the caller learns which session is in use at the end
    assert world.sessions == ["old"]                                                        # the failing session was closed once
    assert any("new-session-1" in m for m in world.messages)                                # and its replacement was logged
    assert len(rows_of(out)) == 13                                                          # the campaign went on and finished


def test_errors_skip_the_attempt_and_a_streak_stops_the_run(tmp_path):                      # no hours burnt on a broken lab
    world = World(inject_error=RuntimeError("lab not healthy before injection"))            # every injection fails
    out = tmp_path / "m.csv"                                                                # results file
    with pytest.raises(RuntimeError, match="3 attempts failed in a row"):                   # the third failure ends the campaign
        run_campaign(world.lab(), {FAULT: instances()}, out, world.hooks(), world.messages.append)  # run
    assert not out.exists() or rows_of(out) == []                                           # nothing was recorded
    assert sum("ERROR" in m for m in world.messages) == 3                                   # each failure was logged


def test_dry_run_prints_the_plan_without_a_lab(capsys, tmp_path):                           # --dry-run needs no session
    assert matrix.main(["--only", FAULT, "--dry-run", "--out", str(tmp_path / "none.csv")]) == 0  # real bank_plan, no lab
    lines = capsys.readouterr().out.strip().splitlines()                                    # one line per planned first run
    assert len(lines) == 13 and all(l.startswith("todo") for l in lines)                    # 5 + 8, nothing done yet
    assert sum("conditional repeat" in l for l in lines) == 8                               # every wrong pair may be repeated
    assert Job(spec(FAULT, 0), "repair_" + FAULT, 0).correct                                # Job.correct follows the repair name
    assert FAULT in MUST_FAULTS                                                             # the fault is one of the nine
