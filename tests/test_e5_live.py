"""E5 live validation, offline: the whole flow runs on fakes (lab, faults api, environment), nothing touches Docker (DESIGN 8, row E5)."""

import csv                                                                                              # incidents_live.csv
import dataclasses                                                                                      # fields of the result record
import re                                                                                               # command lines of the SOP
from pathlib import Path                                                                                # file-system paths
from types import SimpleNamespace                                                                       # a tiny ticket stand-in
import lab as labmod                                                                                    # the error of a command that could not run
import pytest                                                                                           # fixtures, raises
from agent.arms import make_arm_a, make_arm_e                                                           # the real arms, run on fake environments
from contracts import MUST_FAULTS, GroundTruth                                                          # the nine faults and the ground-truth record
from faults.sampler import bank_plan, make_instance                                                     # E1 plan (seed collision check) and the incident sampler
from tools.bank import FaultsApi                                                                        # the five faults/ calls, as a record
from agent_synth import PlausibleResult, ScriptedEnv, SIGNATURE, TICKET_OF, TOOLS, build_world, make_model         # synthetic world and scripted environment
from experiments.e5_live import E5_SEED_BASE, main, plan_incidents, run_e5                              # under test

REPO = Path(__file__).resolve().parent.parent                       # repository root
N = len(MUST_FAULTS)                                                # nine faults
ALL_OK = {t: "ok" for t in TOOLS}                                   # every test prints ok


class TickClock:                                                    # fake CPU clock
    """Every reading is 1 ms after the previous one, so agent costs are deterministic."""

    def __init__(self):                                             # start at zero
        self.t = 0.0                                                # current reading

    def __call__(self) -> float:                                    # no arguments -> next reading
        """Advance and return the reading."""
        self.t += 0.001                                             # time passes
        return self.t                                               # CPU seconds


class Rig:                                                          # all fakes of one run, with a shared event log
    """Fake lab, faults api and environments. Knobs: invisible faults, scripted reset results, faults whose arm raises."""

    def __init__(self, invisible=(), resets=(), raise_on=(), interrupt_on=(), unmeasurable=(), breaks=()):  # faults that nobody notices, reset results in order, faults whose env raises, cannot be measured, or whose repair breaks something
        self.events, self.specs, self.sessions = [], [], []         # ("inject"|"reset"|"ticket"|...), injected specs, session id used at each inject
        self.invisible, self.resets = set(invisible), list(resets)  # pop one reset result per reset call; True when the list is empty
        self.raise_on, self.interrupt_on = set(raise_on), set(interrupt_on)  # env.ticket_label raises RuntimeError / KeyboardInterrupt for these faults
        self.labs, self.fresh = [], 0                               # labs made, fresh sessions requested
        self.unmeasurable, self.breaks = set(unmeasurable), set(breaks)  # env.run_tool raises lab.ExecFailure / the working repair leaves a new failure
        self.api = FaultsApi(self.inject, self.ticket, self.n_users, self.reset, self.fresh_session)  # the record the run uses

    def make_lab(self, session_id):                                 # session id -> fake lab
        """A fake lab bound to a session id."""
        self.events.append(("make_lab", session_id))                # remember it
        lab = SimpleNamespace(session_id=session_id, harden=lambda: {"x": True}, probe=lambda: {"x": True})  # healthy lab
        self.labs.append(lab)                                       # keep it
        return lab                                                  # ready

    def inject(self, lab, spec):                                    # lab, InstanceSpec -> GroundTruth
        """Record the injection and return the ground truth."""
        self.events.append(("inject", spec.instance_id))            # remember it
        self.specs.append(spec)                                     # keep the spec
        self.sessions.append(lab.session_id)                        # which session it ran on
        return GroundTruth(spec.fault_id, spec.host, spec.intf, dict(spec.params), spec.ticket_pc, spec.instance_id, spec.seed, lab.session_id, 0.0)  # as faults.inject would

    def ticket(self, lab, pc, tries=5, gap_s=2.0):                  # first abnormal user check, None when invisible
        """The user's complaint; None for the faults declared invisible."""
        fault = self.specs[-1].fault_id                             # the fault injected last
        self.events.append(("ticket", fault))                       # remember it
        return None if fault in self.invisible else SimpleNamespace(label=TICKET_OF[fault], output="x", seconds=1.0)  # invisible or visible

    def n_users(self, lab, seen=None):                              # users affected
        """Always one user."""
        return 1                                                    # fixed

    def reset(self, lab, gt):                                       # undo the fault, True when healthy again
        """Record the reset and answer from the script."""
        self.events.append(("reset", gt.instance_id if gt else None))  # remember it
        ok = self.resets.pop(0) if self.resets else True            # scripted result, or success
        if isinstance(ok, Exception):                               # a scripted error
            raise ok                                                # reset raises
        return ok                                                   # healthy or not

    def fresh_session(self, old):                                   # old session id -> new session id
        """Record the recovery and name the new session."""
        self.fresh += 1                                             # one more
        self.events.append(("fresh_session", old))                  # remember it
        return f"{old}-fresh{self.fresh}"                           # new id

    def make_env(self, lab, gt, ticket):                            # lab, ground truth, ticket -> environment
        """A scripted environment whose repair of the true fault works."""
        repairs = {gt.fault_id: {"up": True}}                        # the repair of the true fault works
        if gt.fault_id in self.breaks:                              # on this incident every repair also breaks something else
            repairs = {f: {"up": f == gt.fault_id, "new_failures": ("ospf:router_core_1",)} for f in MUST_FAULTS}  # whichever repair the arm tries
        labels = dict(ALL_OK)                                       # every test prints ok ...
        if gt.fault_id in self.breaks:                              # ... except on these incidents, where the tests point at the fault so the arm repairs
            labels.update({tool: label for tool, (label, _) in SIGNATURE[gt.fault_id].items()})  # the fault's abnormal labels
        env = ScriptedEnv(TICKET_OF[gt.fault_id], labels, repairs)  # answers from scripts
        if gt.fault_id in self.unmeasurable:                        # no test can be run on this incident
            def no_result(tool):                                    # every measurement fails, also the retry
                """Raise what tools.run.run_tool raises when docker cannot run the command."""
                raise labmod.ExecFailure(labmod.ExecResult(gt.ticket_pc, "cmd", "", 15.0, -1, True), f"{tool}: docker exec timed out")  # not an observation
            env.run_tool = no_result                                # install it
            env.measurement_retries = [{"tool": "dig_name", "reason": "docker exec timed out"}]  # what LiveEnv keeps about its retries
        if gt.fault_id in self.raise_on:                            # this fault breaks the arm
            def boom():                                             # first call the runner makes
                """Raise an ordinary error."""
                raise RuntimeError("lab went away")                 # arm fails
            env.ticket_label = boom                                 # install it
        if gt.fault_id in self.interrupt_on:                        # the person presses ctrl-C
            def stop():                                             # first call the runner makes
                """Raise a keyboard interrupt."""
                raise KeyboardInterrupt()                           # arm interrupted
            env.ticket_label = stop                                 # install it
        return env                                                  # ready

    def count(self, kind):                                          # number of logged events of one kind
        """How many events of this kind."""
        return sum(1 for e in self.events if e[0] == kind)          # count


@pytest.fixture(scope="module")                                     # built once
def world(tmp_path_factory):                                        # synthetic bank, matrix, tables, calibration
    """One synthetic world for the module."""
    return build_world(tmp_path_factory.mktemp("w"))                # build it


@pytest.fixture(scope="module")                                     # built once
def model(world):                                                   # the cost model over it
    """The cost model (R2, frozen constants)."""
    return make_model(world)                                        # build


def make_arms(names, tau):                                          # arm names, tau -> arms (the pinned make_arms signature)
    """The real arms A and E for the names asked; B is not needed offline."""
    table = {"A": make_arm_a, "E": make_arm_e}                      # constructors
    return [table[n](MODEL[0]) for n in names]                      # one arm per name, in order


MODEL = [None]                                                      # the module's model, set by go() (make_arms needs it)


def go(rig, out, model, **kw):                                      # run E5 on the rig with every stand-in injected
    """Call run_e5 with fakes; keyword arguments override the defaults."""
    MODEL[0] = model                                                # make_arms reads it
    args = dict(arms=("A", "E"), tau="0.9", n_per_fault=1, out_dir=out, model=model, make_lab=rig.make_lab, api=rig.api,  # the pinned call
                make_env=rig.make_env, make_arms=make_arms, sleep=lambda s: None, cpu_clock=TickClock(), result_cls=PlausibleResult,
                leak_check=lambda *a, **k: [])                      # nothing leaks
    args.update(kw)                                                 # overrides
    return run_e5("S0", **args)                                     # the run


def read_rows(out):                                                 # out dir -> rows of incidents_live.csv
    """Rows of results/incidents_live.csv as dicts."""
    with open(Path(out) / "incidents_live.csv", newline="", encoding="utf-8") as f:  # the table
        return list(csv.DictReader(f))                              # all rows


def exit_status(fn):                                                # callable -> 0 on success, non-zero otherwise, never a traceback
    """Run fn; map SystemExit and return values to a number."""
    try:                                                            # main may return or exit
        return int(fn() or 0)                                       # returned code
    except SystemExit as e:                                         # exit with a code or a message
        return e.code if isinstance(e.code, int) else 1             # a message means failure


# ---- plan -------------------------------------------------------------------------------------
# Hand count: 9 faults x 2 incidents = 18 incidents; x 3 arms = 54 attempts. Seed of fault index f, repetition r = E5_SEED_BASE + 100 f + r.
# So fault 0 gets base+0, base+1; fault 3 gets base+300, base+301; fault 8 gets base+800, base+801.

def test_plan_size_and_seed_formula():
    plan = plan_incidents(n_per_fault=2)                                              # default design
    assert len(plan) == 18                                                            # 9 x 2
    assert [p["fault_id"] for p in plan] == [f for f in MUST_FAULTS for _ in range(2)]  # fault-major, fixed order
    assert [p["seed"] for p in plan][:2] == [E5_SEED_BASE, E5_SEED_BASE + 1]          # fault 0
    assert [p["seed"] for p in plan][6:8] == [E5_SEED_BASE + 300, E5_SEED_BASE + 301]  # fault 3, by hand
    assert plan[-1]["seed"] == E5_SEED_BASE + 801                                     # fault 8, repetition 1


def test_plan_instances_come_from_the_sampler_with_scoring_seeds():
    for p in plan_incidents(n_per_fault=2):                                           # every incident
        spec = make_instance(p["fault_id"], p["seed"])                                # the sampler's draw
        assert spec.split == "scoring" and p["seed"] >= 1000                          # scoring seeds only
        assert p["instance_id"] == spec.instance_id and p["ticket_pc"] == spec.ticket_pc  # identity copied from the draw


def test_plan_seeds_do_not_collide_with_e1_or_e4():
    seeds = [p["seed"] for p in plan_incidents(n_per_fault=2)]                        # E5 seeds
    assert len(set(seeds)) == len(seeds)                                              # unique
    e1 = {s.seed for s in bank_plan()}                                                # E1 instance seeds (tuning, scoring, healthy)
    assert not e1 & set(seeds)                                                        # no E1 seed reused
    e4_max = 100000 + 1000 * 54 + 20                                                  # E4: base 100000 + 1000 x (9 faults x 3 scoring x 2 = 54 instances) + repetitions
    assert min(seeds) > e4_max                                                        # clear of the E4 range


def test_plan_only_filters_and_validates():
    plan = plan_incidents(n_per_fault=2, only=["dns_service_down"])                   # one fault
    assert [p["fault_id"] for p in plan] == ["dns_service_down"] * 2                  # two incidents
    assert plan[0]["seed"] == E5_SEED_BASE + 100 * MUST_FAULTS.index("dns_service_down")  # seed keeps the fault's own index
    with pytest.raises(ValueError, match="nope"):                                     # unknown fault
        plan_incidents(n_per_fault=2, only=["nope"])                                  # refused, named
    with pytest.raises(ValueError):                                                   # nothing to run
        plan_incidents(n_per_fault=0)                                                 # refused


def test_plan_is_deterministic():
    assert plan_incidents(2) == plan_incidents(2)                                     # same inputs, same plan


def test_dry_run_returns_paired_plan_and_touches_nothing(tmp_path):
    def boom(*a, **k):                                                                # any call is a failure
        raise AssertionError("dry run touched the lab")                               # say so
    api = FaultsApi(boom, boom, boom, boom, boom)                                     # nothing may be called
    out = tmp_path / "never_created"                                                  # must stay absent
    report = run_e5("S0", arms=("A", "B", "E"), tau="0.9", n_per_fault=2, out_dir=out, dry_run=True, make_lab=boom, api=api, make_env=boom,
                    make_arms=boom, model=None, sleep=boom, leak_check=boom)          # everything is a trap
    attempts = report["plan"]                                                         # arm x incident
    assert len(attempts) == 54                                                        # 18 incidents x 3 arms, by hand
    for i in range(18):                                                               # each incident
        trio = attempts[3 * i:3 * i + 3]                                              # its three arms
        assert [a["arm"] for a in trio] == ["A", "B", "E"]                            # arms in the order given
        assert len({(a["seed"], a["instance_id"]) for a in trio}) == 1                # same instance and seed: paired
    assert not out.exists()                                                           # no folder, no file, no log
    assert all(a["done"] is False for a in attempts)                                  # nothing finished yet


def test_dry_run_marks_finished_attempts(tmp_path, model):
    rig = Rig()                                                                       # fakes
    go(rig, tmp_path, model, only=["dns_service_down"])                               # run one fault, two arms, one incident
    report = go(Rig(), tmp_path, model, dry_run=True)                                 # now only plan
    done = [a for a in report["plan"] if a["done"]]                                   # finished attempts
    assert len(done) == 2 and {a["arm"] for a in done} == {"A", "E"}                  # the two rows already in the file
    assert {a["fault_id"] for a in done} == {"dns_service_down"}                      # of that fault


def test_cli_dry_run_prints_plan_and_exits_zero(tmp_path, capsys):
    code = exit_status(lambda: main(["--session", "S0", "--dry-run", "--out-dir", str(tmp_path / "o")]))  # no lab exists
    out = capsys.readouterr().out                                                     # what was printed
    assert code == 0                                                                  # success
    assert "dns_service_down" in out and str(E5_SEED_BASE) in out                     # the plan is visible
    assert not (tmp_path / "o").exists()                                              # nothing written


def test_cli_only_flag_narrows_the_plan(tmp_path, capsys):
    exit_status(lambda: main(["--session", "S0", "--dry-run", "--only", "dns_service_down", "--arms", "A", "--n", "1", "--out-dir", str(tmp_path)]))  # one attempt
    out = capsys.readouterr().out                                                     # printed plan
    assert "dns_service_down" in out and "netem_random_loss" not in out               # only the requested fault


# ---- arms and parameters ------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [("A", "Q"), ("C",), ("D",), ("Ex2",), ()])           # unknown, model arms, tempered arms, none: only A, B, E are allowed
def test_unknown_arm_rejected(tmp_path, bad):
    with pytest.raises(ValueError):                                                   # refused before anything runs
        run_e5("S0", arms=bad, out_dir=tmp_path, dry_run=True)                        # even in a dry run
    assert not list(tmp_path.iterdir())                                               # nothing written


def test_unknown_tau_rejected(tmp_path):
    with pytest.raises(ValueError):                                                   # only the four fixed thresholds and 'schedule' exist
        run_e5("S0", tau="0.5", out_dir=tmp_path, dry_run=True)                       # refused


def test_cli_unknown_arm_fails_cleanly(tmp_path, capsys):
    code = exit_status(lambda: main(["--session", "S0", "--arms", "A,Q", "--dry-run", "--out-dir", str(tmp_path)]))  # bad arm on the command line
    assert code != 0                                                                  # non-zero exit, no traceback
    assert "Q" in capsys.readouterr().err + ""                                        # the name is reported on stderr


# ---- the real flow on fakes ---------------------------------------------------------------------

def test_full_run_writes_paired_rows_log_and_steps(tmp_path, model):
    rig = Rig()                                                                       # fakes
    report = go(rig, tmp_path, model, n_per_fault=2)                                  # 18 incidents x arms A, E
    rows = read_rows(tmp_path)                                                        # the table
    assert len(rows) == 36 and len(report["rows"]) == 36                              # 18 x 2 arms
    assert {r["mode"] for r in rows} == {"live"} and {r["tau"] for r in rows} == {"0.9"}  # live mode, tau 0.9
    assert list(rows[0]) == [f.name for f in dataclasses.fields(PlausibleResult)]     # header is the record's fields
    by_seed = {}                                                                      # seed -> arms seen
    for r in rows:                                                                    # every row
        by_seed.setdefault(r["seed"], set()).add(r["arm"])                            # pairing key
    assert len(by_seed) == 18 and all(a == {"A", "E"} for a in by_seed.values())      # every incident met both arms
    assert rig.count("inject") == 36 and rig.count("reset") == 36                     # one injection and one reset per attempt
    assert (tmp_path / "raw" / "steps" / "live" / "A.jsonl").exists()                 # step log per arm
    log = (tmp_path / "raw" / "e5_live.log").read_text(encoding="utf-8").splitlines()  # progress file
    assert len(log) >= 36                                                             # at least one line per attempt
    assert all(any(str(p["seed"]) in line for line in log) for p in plan_incidents(2))  # every incident is mentioned


def test_every_arm_faces_the_same_instances_in_the_same_order(tmp_path, model):
    rig = Rig()                                                                       # fakes
    go(rig, tmp_path, model, n_per_fault=2)                                           # run
    ids = [s.instance_id for s in rig.specs]                                          # injection order
    a, e = ids[0::2], ids[1::2]                                                       # attempts alternate arm A, arm E for each incident
    assert a == e == [p["instance_id"] for p in plan_incidents(2)]                    # same instances, plan order
    assert all(s.split == "scoring" and s.seed >= 1000 for s in rig.specs)            # drawn from scoring seeds


def test_leakage_check_runs_before_and_after(tmp_path, model):
    calls = []                                                                        # (event count at call time, arguments)
    rig = Rig()                                                                       # fakes

    def check(*args, **kwargs):                                                       # records its arguments
        calls.append((len(rig.events), args))                                         # how much had happened already
        return []                                                                     # clean
    go(rig, tmp_path, model, leak_check=check)                                        # run
    assert len(calls) == 2 and calls[0][0] == 0                                       # once before any injection
    assert str(calls[1][1][3]).endswith("incidents_live.csv")                         # once on the written file (fourth argument, as find_leaks)


def test_leak_before_start_refuses_to_run(tmp_path, model):
    rig = Rig()                                                                       # fakes
    with pytest.raises(SystemExit, match="leak"):                                     # the run stops
        go(rig, tmp_path, model, leak_check=lambda *a, **k: ["instance x is in both splits"])  # contaminated
    assert rig.count("inject") == 0                                                   # nothing was injected


def test_invalid_n_or_empty_selection_changes_nothing(tmp_path, model):
    rig = Rig()                                                                       # fakes
    with pytest.raises(ValueError):                                                   # zero incidents is a mistake
        go(rig, tmp_path, model, n_per_fault=0)                                       # refused
    assert rig.events == []                                                           # lab untouched


# ---- reset, failures, recovery ------------------------------------------------------------------

def test_invisible_incident_is_skipped_counted_and_reset(tmp_path, model):
    rig = Rig(invisible={"dns_service_down"})                                         # nobody notices this fault
    report = go(rig, tmp_path, model, n_per_fault=2)                                  # 18 incidents x 2 arms
    rows = read_rows(tmp_path)                                                        # table
    assert len(rows) == 32 and "dns_service_down" not in {r["fault_id"] for r in rows}  # 2 incidents x 2 arms skipped: 36 - 4
    assert report["invisible"] == {"dns_service_down": 4}                             # counted per skipped attempt (arm x incident)
    assert rig.count("reset") == rig.count("inject") == 36                            # the injected fault was still undone
    log = (tmp_path / "raw" / "e5_live.log").read_text(encoding="utf-8")              # progress file
    assert "invisible" in log                                                         # logged


def test_no_invisible_means_empty_count(tmp_path, model):
    assert go(Rig(), tmp_path, model)["invisible"] == {}                              # nothing skipped


def test_reset_always_called_even_when_the_arm_raises(tmp_path, model):
    rig = Rig(raise_on={"netem_random_loss"})                                         # the arm dies on this fault
    report = go(rig, tmp_path, model)                                                 # 9 incidents x 2 arms
    assert rig.count("reset") == rig.count("inject") == 18                            # every injection reset, the failures too
    rows = read_rows(tmp_path)                                                        # table
    assert len(rows) == 16 and "netem_random_loss" not in {r["fault_id"] for r in rows}  # the campaign went on
    assert sorted(a for a, _ in report["failed"]) == ["A", "E"]                       # failed attempts named by (arm, seed)
    assert {s for _, s in report["failed"]} == {E5_SEED_BASE + 100 * MUST_FAULTS.index("netem_random_loss")}  # that fault's seed
    log = (tmp_path / "raw" / "e5_live.log").read_text(encoding="utf-8")              # progress file
    assert "lab went away" in log                                                     # the reason is kept


def test_keyboard_interrupt_resets_then_propagates(tmp_path, model):
    rig = Rig(interrupt_on={"host_incorrect_dns"})                                    # the person stops the run
    with pytest.raises(KeyboardInterrupt):                                            # not swallowed
        go(rig, tmp_path, model)                                                      # run
    assert rig.count("reset") == rig.count("inject")                                  # the lab was cleaned first
    assert rig.events[-1][0] == "reset"                                               # and the reset was the last thing done


def test_failed_reset_starts_a_fresh_session_and_continues(tmp_path, model):
    rig = Rig(resets=[True, False])                                                   # the second reset fails
    report = go(rig, tmp_path, model, arms=("A",))                                    # 9 incidents, arm A: 9 attempts
    assert rig.count("fresh_session") == 1                                            # one recovery
    assert ("fresh_session", "S0") in rig.events                                      # asked for with the old id
    assert rig.sessions[:2] == ["S0", "S0"] and set(rig.sessions[2:]) == {"S0-fresh1"}  # everything after runs on the new session
    assert ("make_lab", "S0-fresh1") in rig.events                                    # a lab was bound to it
    assert report["session_id"] == "S0-fresh1"                                        # reported
    assert len(read_rows(tmp_path)) == 9                                              # no attempt lost


def test_reset_that_raises_is_treated_as_failed(tmp_path, model):
    rig = Rig(resets=[RuntimeError("docker died")])                                   # first reset raises
    go(rig, tmp_path, model, arms=("A",))                                             # run
    assert rig.count("fresh_session") == 1 and len(read_rows(tmp_path)) == 9          # recovered, nothing lost


# ---- resume and determinism ---------------------------------------------------------------------

def test_resume_skips_finished_attempts(tmp_path, model):
    first = Rig()                                                                     # fakes of run 1
    go(first, tmp_path, model, n_per_fault=2, only=["dns_service_down"])              # 2 incidents x 2 arms = 4 rows
    before = read_rows(tmp_path)                                                      # the 4 rows
    assert len(before) == 4                                                           # sanity
    second = Rig()                                                                    # fakes of run 2
    report = go(second, tmp_path, model, n_per_fault=2)                               # whole design
    rows = read_rows(tmp_path)                                                        # table now
    assert len(rows) == 36 and second.count("inject") == 32                           # 36 attempts - 4 done
    keys = [(r["arm"], r["tau"], r["seed"]) for r in rows]                            # resume key
    assert len(set(keys)) == 36                                                       # no duplicates
    assert rows[:4] == before                                                         # earlier rows untouched, in place
    assert len(report["rows"]) == 32                                                  # only the new ones are reported
    log = (tmp_path / "raw" / "e5_live.log").read_text(encoding="utf-8").splitlines()  # appended, not rewritten
    assert len(log) >= 36                                                             # lines of both runs


def test_resume_when_everything_is_done_touches_nothing(tmp_path, model):
    go(Rig(), tmp_path, model)                                                        # complete run
    snapshot = (tmp_path / "incidents_live.csv").read_bytes()                         # table bytes
    rig = Rig()                                                                       # fakes of the rerun
    report = go(rig, tmp_path, model)                                                 # same call again
    assert rig.events == []                                                           # no lab, no injection
    assert (tmp_path / "incidents_live.csv").read_bytes() == snapshot                 # table unchanged
    assert report["rows"] == []                                                       # nothing new


def test_resume_is_per_arm(tmp_path, model):
    go(Rig(), tmp_path, model, arms=("A",), only=["dns_service_down"])                # arm A done for one fault
    rig = Rig()                                                                       # rerun
    go(rig, tmp_path, model, arms=("A", "E"), only=["dns_service_down"])              # now both arms
    assert rig.count("inject") == 1                                                   # only E still had to run
    assert sorted(r["arm"] for r in read_rows(tmp_path)) == ["A", "E"]                # one row each


def test_same_inputs_give_identical_files(tmp_path, model):
    for name in ("one", "two"):                                                       # two separate runs
        go(Rig(), tmp_path / name, model)                                             # same fakes, same clock
    a = (tmp_path / "one" / "incidents_live.csv").read_bytes()                        # first table
    b = (tmp_path / "two" / "incidents_live.csv").read_bytes()                        # second table
    assert a == b and len(a) > 0                                                      # byte-identical


# ---- docs/SOP.md --------------------------------------------------------------------------------

SOP_ORDER = ["-m tools.bank", "-m tools.likelihood", "-m repair.matrix", "-m cost.calibrate", "-m experiments.check_leakage",  # the campaign, in run order
             "-m experiments.e4_replay", "-m experiments.e5_live", "-m experiments.e6_sensitivity", "python -m analysis"]  # replay, live, sensitivity, analysis


def test_sop_lists_the_campaign_in_order_with_commented_commands():
    text = (REPO / "docs" / "SOP.md").read_text(encoding="utf-8")                     # the run order
    positions = [text.find(m) for m in SOP_ORDER]                                     # first mention of each step
    assert all(p >= 0 for p in positions), f"missing steps: {[m for m, p in zip(SOP_ORDER, positions) if p < 0]}"  # all present
    assert positions == sorted(positions)                                             # in the stated order
    assert "python -m experiments.e6_sensitivity" in text                             # e6 written as the task fixed it
    blocks = re.findall(r"```[a-z]*\n(.*?)```", text, flags=re.S)                     # fenced code blocks
    commands = [ln for b in blocks for ln in b.splitlines() if re.search(r"-m (tools|repair|cost|experiments|analysis)", ln)]  # command lines
    assert len(commands) >= 9                                                         # one per step at least
    assert all("#" in ln for ln in commands)                                          # every command carries a comment
    assert not re.search(r"\b(AI|assistant|Claude)\b", text)                          # no mention of assistants


def test_default_leak_check_accepts_the_planned_fresh_incidents():                    # the real check must not refuse E5's own plan
    from agent_synth import build_world                                               # synthetic bank
    import tempfile, pathlib                                                          # a folder for it
    from experiments import e5_live                                                   # under test
    world = build_world(pathlib.Path(tempfile.mkdtemp()))                             # bank that has never seen the E5 seeds
    plan = e5_live.plan_incidents(1)                                                  # one fresh incident per fault
    assert e5_live.live_leaks(world["bank"], None, None, plan) == []                  # nothing to refuse


def test_incident_that_broke_something_is_reported_as_cleaned_by_the_reset(tmp_path, model):
    rig = Rig()                                                                       # healthy lab
    report = go(rig, tmp_path, model)                                                 # run
    cleaned = report["cleaned_by_reset"]                                              # attempts whose agent left the network damaged
    assert all(c["reset_ok"] in (True, False) and c["new_failures"] >= 1 for c in cleaned)  # only incidents with new failures, with the reset outcome
    assert len(cleaned) == sum(int(r["new_failures"]) > 0 for r in read_rows(tmp_path) if "new_failures" in r)  # one entry per such row


def test_a_repair_that_breaks_something_is_listed_with_the_reset_outcome(tmp_path, model):
    fault = "dns_service_down"                                                                      # its working repair leaves a new failure behind
    report = go(Rig(breaks={fault}), tmp_path, model, arms=("E",))                                  # one arm, nine incidents
    rows = [r for r in read_rows(tmp_path) if int(r["new_failures"]) > 0]                           # result rows of incidents that broke something
    assert len(rows) >= 1 and {r["fault_id"] for r in rows} == {fault}                              # the scripted incident really broke something
    assert report["cleaned_by_reset"] == [{"arm": "E", "seed": int(r["seed"]), "new_failures": int(r["new_failures"]), "reset_ok": True} for r in rows]# one entry per such row
    assert "cleaned by the reset (reset_ok=True)" in (tmp_path / "raw" / "e5_live.log").read_text(encoding="utf-8")  # and the log file keeps it


def test_a_failed_reset_after_new_failures_is_reported_as_not_cleaned(tmp_path, model):
    fault = MUST_FAULTS[0]                                                                          # the first incident of the plan
    report = go(Rig(breaks={fault}, resets=[False]), tmp_path, model, arms=("E",))                  # its reset fails, so a fresh session is started
    assert [c["reset_ok"] for c in report["cleaned_by_reset"]] == [False]                           # the reset did not make that network healthy


def test_an_incident_that_cannot_be_measured_is_a_measurement_failure_not_a_result(tmp_path, model):
    fault = "netem_random_loss"                                                                     # no test can be run on this incident
    rig = Rig(unmeasurable={fault})                                                                 # run_tool raises lab.ExecFailure
    report = go(rig, tmp_path, model)                                                               # 9 incidents x 2 arms
    seed = E5_SEED_BASE + 100 * MUST_FAULTS.index(fault)                                            # the seed of that incident
    failed = report["measurement_failed"]                                                           # attempts ended by a measurement that could not run
    assert {(f["arm"], f["seed"]) for f in failed} == {("A", seed), ("E", seed)} and report["failed"] == []# listed apart from arm errors
    assert all("timed out" in f["reason"] and f["retries"] == [{"tool": "dig_name", "reason": "docker exec timed out"}] for f in failed)# reason and retries kept
    assert fault not in {r["fault_id"] for r in read_rows(tmp_path)}                                # no result row: the incident is redone on resume
    assert rig.count("reset") == rig.count("inject") == 18                                          # the fault is still undone
    assert "MEASUREMENT FAILED" in (tmp_path / "raw" / "e5_live.log").read_text(encoding="utf-8")   # named as such in the log
