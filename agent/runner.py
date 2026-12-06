"""The incident runner (DESIGN 7.1): ticket, tests, repair at tau, verification, escalation, and the cost of it all (6.1)."""

from __future__ import annotations                           # type hints may name classes defined further down
import csv                                                   # results/incidents_<mode>.csv
import dataclasses                                           # fields of the result record, asdict for step lines
import importlib                                             # tools.catalog is imported lazily (another team's package)
import json                                                  # steps are written as JSON lines
import time                                                  # CPU clock for Bayesian arms
from contextlib import ExitStack                             # several output files open at once
from dataclasses import dataclass, field                     # the mutable state of one incident
from pathlib import Path                                     # file-system paths
import numpy as np                                           # belief vectors
from agent.arms import score_tests                           # information gain and cost of every candidate test
from agent.belief import bayes_update, verify_failed_update  # exact belief updates
from contracts import IncidentResult, StepRecord             # the records this module produces
from cost.model import CostModel                             # every cost and threshold

IDENTITY_KEYS = ("seed", "instance_id", "fault_id", "ticket_pc")             # what the caller must say about the incident
TICKET_COMMAND = "user check on the ticket PC: dig and curl of web99.local"  # what produced the ticket text (lab.Lab.user_check)


@dataclass                                                  # mutable record: it changes as the incident unfolds
class Run:                                                  # state of one incident
    """Mutable state of one incident while it runs: beliefs, history, steps and the running cost of each term."""
    env: object                                             # the environment (replay or live)
    arm: object                                             # the arm being evaluated
    model: CostModel                                        # costs, thresholds and likelihoods
    tau_spec: str                                           # "0.9" or "schedule"
    truth: str                                              # the fault really present (scoring only, never shown to the arm)
    cpu_clock: object                                       # callable returning CPU seconds
    incident_id: str = ""                                   # unique id of this (arm, tau, mode, instance, seed)
    ticket_pc: str = ""                                     # PC whose user called: the commands of the tests are those of this PC
    n_users: int = 0                                        # users affected, for the outage term
    exact: np.ndarray = None                                # exact Bayes belief over the faults
    history: list = field(default_factory=list)             # (name, command, raw output, label): the ticket, then tests and failed repairs
    steps: list = field(default_factory=list)               # StepRecords in order
    done: bool = False                                      # the incident has ended
    n_tests: int = 0                                        # tests run
    n_repairs: int = 0                                      # repairs made
    n_failed: int = 0                                       # repairs that failed verification
    n_wrong: int = 0                                        # repairs aimed at a fault that was not present
    new_failures: int = 0                                   # repairs that broke something else
    cost_tests: float = 0.0                                 # seconds: sum of test costs
    cost_repairs: float = 0.0                               # seconds: sum of repair costs (repair + wait + verification)
    cost_damage: float = 0.0                                # seconds: clean-up of new failures
    cost_esc: float = 0.0                                   # seconds: human handling when escalated
    cpu_s: float = 0.0                                      # CPU seconds spent by the arm's decisions
    model_s: float = 0.0                                    # seconds the model calls took (the agent cost of a local model)
    tokens_in: int = 0                                      # model input tokens
    tokens_out: int = 0                                     # model output tokens
    restored: bool = False                                  # verified service by the agent's own repair
    escalated: bool = False                                 # handed to a human
    reason: str = ""                                        # why it escalated: eig, k_max, j_max or no_test
    t_restore: float = 0.0                                  # seconds from injection to verified service (plus handling time if escalated)
    confidences: list = field(default_factory=list)         # (confidence, correct) per repair
    repair_log: list = field(default_factory=list)          # (fault targeted, confidence, aimed at the true fault, service restored) per repair
    first_fault: str | None = None                          # fault targeted by the first repair
    first_conf: float | None = None                         # confidence at the first repair
    first_correct: bool | None = None                       # was the first repair aimed at the true fault
    on_step: object = None                                  # optional callable given every StepRecord as it is recorded (a live view listens here)


def build_result(result_cls, identity: dict, costs: dict, outcomes: dict):                              # record class, identity, costs, outcomes -> one result row
    """result_cls(**identity, **costs, **the outcome fields it declares); name any field nobody provides."""
    names = [f.name for f in dataclasses.fields(result_cls)]                                            # fields of the record, in order
    extra = sorted(set(identity) | set(costs))                                                          # keys the identity and cost blocks offer
    stray = [k for k in extra if k not in names]                                                        # offered but not a field of the record
    if stray:                                                                                           # the record and the runner disagree about names
        raise ValueError(f"{result_cls.__name__} has no field(s) {stray} that the runner's identity/cost blocks provide")  # name them
    provided = {**identity, **costs, **{n: outcomes[n] for n in names if n in outcomes}}                # everything that can fill a field
    missing = [n for n in names if n not in provided]                                                   # fields nobody fills
    if missing:                                                                                         # the outcome block of the record asks for something the runner does not compute
        raise ValueError(f"{result_cls.__name__} field(s) {missing} are provided by neither the identity/cost blocks nor the runner's outcomes")  # name them
    return result_cls(**{n: provided[n] for n in names})                                                # one finished row


def add_step(run: Run, kind: str, name: str, label: str, belief: np.ndarray, eig_bits: float = 0.0, cost_s: float = 0.0,  # run and the step's fields -> appends a StepRecord
             runner_up: str = "", ratio_best: float = 0.0, ratio_runner_up: float = 0.0) -> None:       # optional fields that only test steps use
    """Append one StepRecord stamped with the environment's clock."""
    run.steps.append(StepRecord(incident_id=run.incident_id, arm=run.arm.name, step=len(run.steps), kind=kind, name=name, label=label,  # which step
                                belief=tuple(float(x) for x in belief), eig_bits=float(eig_bits), cost_s=float(cost_s),  # what it knew and paid
                                runner_up=runner_up, ratio_best=float(ratio_best), ratio_runner_up=float(ratio_runner_up),  # the alternative
                                elapsed_s=float(run.env.elapsed())))                                    # when it finished
    if run.on_step is not None:                                                                         # somebody is watching the incident
        run.on_step(run.steps[-1])                                                                      # tell them now, not at the end


def timed(run: Run, fn, *args, **kwargs):                   # run, function, its arguments -> the function's result
    """Call fn(*args, **kwargs) and add the CPU seconds it used to the incident's agent cost."""
    start = run.cpu_clock()                                 # CPU clock before
    out = fn(*args, **kwargs)                               # the arm's decision
    run.cpu_s += run.cpu_clock() - start                    # CPU clock after
    return out                                              # whatever fn returned


def command_for(tool: str, ticket_pc: str) -> str:                                    # tool, ticket PC -> the shell command the tool ran
    """The exact shell command of a tool from tools.catalog; the tool's name when the catalogue cannot give one."""
    try:                                                                              # the catalogue may be missing, or may not know this tool or PC
        return importlib.import_module("tools.catalog").command_for(tool, ticket_pc)  # e.g. "dig +tries=1 +time=3 web99.local"
    except (ImportError, KeyError, AttributeError):                                   # fall back to the name
        # TODO(tools.catalog): drop this fallback once tools.catalog is guaranteed importable and knows every tool and PC used here
        return tool                                                                   # models then see the tool name as the command


def failed_repair_entry(result) -> tuple[str, str, str, str]:                                           # repair result -> history entry in the model arms' shape
    """History entry (tool, command, raw output, label) for a repair that failed verification; only facts of the RepairResult."""
    wait = f"{result.settle_seconds:.0f} s"                                                             # the wait before the single check
    effect = "changed something" if result.changed else "found nothing to change"                       # what the repair did
    broke = f" It broke: {', '.join(result.new_failures)}." if result.new_failures else ""              # new failures, if any
    command = f"{result.action}: apply the repair, wait {wait}, run the user check once"                # what was done
    output = f"The repair {effect}. After {wait} the user check still fails: the service is not restored.{broke}"  # what was seen
    return result.action, command, output, "fail"                                                       # label is not shown to the models


def usable_tools(env, model: CostModel) -> list[str]:                                            # environment, cost model -> tools the arm may use
    """Tools under the traffic cap that the environment can actually run, in the model's tool order."""
    recorded = env.tools() if hasattr(env, "tools") else None                                    # replay knows which tools have recorded runs
    return [t for t in model.tools if model.allowed(t) and (recorded is None or t in recorded)]  # candidate set


def do_test(run: Run, tool: str, stated: np.ndarray, scores: list) -> None:                             # run, chosen tool, stated belief, scores -> runs the test
    """Run one test, charge it, update the exact belief, log the step."""
    by_tool = {s[0]: s for s in scores}                                                                 # (tool, gain, cost, ratio) by tool
    if tool not in by_tool:                                                                             # the arm chose something outside the candidate set
        raise ValueError(f"arm {run.arm.name} chose tool {tool!r}, which is not an available test")     # fail loudly
    result = run.env.run_tool(tool)                                                                     # the network answers (live or recorded)
    labels = run.model.labels(tool)                                                                     # labels this tool can print
    if result.label not in labels:                                                                      # the environment returned a label the tables do not know
        raise ValueError(f"tool {tool} returned label {result.label!r}, not in its label set {labels}")  # fail loudly
    cost = run.model.charged_test_cost(result)                                                          # realised cost: seconds + reading + traffic
    run.exact = bayes_update(run.exact, run.model.likelihood(tool), labels.index(result.label))         # exact belief follows the evidence
    run.history.append((tool, command_for(tool, run.ticket_pc), result.output, result.label))           # the arm sees it next time: raw text for models, label for the rest
    run.n_tests += 1                                                                                    # one more test
    run.cost_tests += cost                                                                              # charged to the incident
    others = [s for s in scores if s[0] != tool]                                                        # the alternatives it did not run
    alt = max(others, key=lambda s: s[3]) if others else None                                           # best alternative by gain per second
    add_step(run, "test", tool, result.label, stated, by_tool[tool][1], cost, alt[0] if alt else "", by_tool[tool][3], alt[3] if alt else 0.0)  # log


def repair_timing(env, model: CostModel, result, fault: str) -> tuple[float, float]:  # environment, model, repair result, fault -> (verify seconds, clean-up seconds)
    """(verification seconds, clean-up seconds) of the repair just made: from the environment, else from the calibration."""
    if hasattr(env, "last_repair_timing"):                                            # replay serves the realised values, live its estimates
        return env.last_repair_timing()                                               # (verify, cleanup)
    cleanup = model.c_dmg(fault) if result.new_failures else 0.0                      # mean clean-up measured in E2
    return model.verify_seconds_median, cleanup                                       # median verification time of E2


def do_repair(run: Run, fault: str, stated: np.ndarray, conf: float) -> None:                           # run, believed fault, stated belief, confidence -> repairs and verifies
    """Repair the believed cause, verify, charge repair and damage, update beliefs, maybe end or escalate."""
    result = run.env.repair(fault)                                                                      # apply, wait the settling time, verify once
    verify_s, cleanup_s = repair_timing(run.env, run.model, result, fault)                              # costs RepairResult does not carry
    repair_part, verify_part = run.model.repair_cost_parts(result, verify_s)                            # c_rep split into repair and verification
    correct = fault == run.truth                                                                        # was the believed cause the real one
    run.n_repairs += 1                                                                                  # one more repair
    run.confidences.append((conf, correct))                                                             # for calibration: stated confidence and whether it was right
    run.repair_log.append((fault, conf, correct, bool(result.service_up)))                              # diagnosis right? and did it fix the service? (they differ for the shared cable repair)
    if run.first_fault is None:                                                                         # the first repair decision is the one H1 and H4 look at
        run.first_fault, run.first_conf, run.first_correct = fault, conf, correct                       # remember it
    run.n_wrong += 0 if correct else 1                                                                  # a repair aimed at the wrong cause
    run.cost_repairs += repair_part + verify_part                                                       # c_rep(r)
    add_step(run, "repair", result.action, "", stated, 0.0, repair_part)                                # the repair itself and its settling wait
    add_step(run, "verify", result.action, "pass" if result.service_up else "fail", stated, 0.0, verify_part)  # the user check
    if result.new_failures:                                                                             # the repair broke something that worked before
        run.new_failures += 1                                                                           # counted once per repair
        run.cost_damage += cleanup_s                                                                    # clean-up time c_dmg
        add_step(run, "rollback", result.action, "cleanup_estimated", stated, 0.0, cleanup_s)           # an ESTIMATED clean-up charge (c_dmg), nothing was executed; kind kept for old files
    if result.service_up:                                                                               # verified: the incident is over
        run.restored, run.t_restore, run.done = True, float(run.env.elapsed()), True                    # T_restore = injection to verified service
        return                                                                                          # nothing more to do
    run.n_failed += 1                                                                                   # the repair did not fix it
    run.exact = verify_failed_update(run.exact, run.model.verify_fail_vector(fault))                    # failed verification is evidence too
    run.history.append(failed_repair_entry(result))                                                     # the arm sees it next time
    if run.n_failed >= run.model.j_max:                                                                 # too many failed repairs
        do_escalate(run, "j_max", stated)                                                               # hand over


def do_escalate(run: Run, reason: str, stated: np.ndarray) -> None:  # run, reason, stated belief -> hands the incident to a human
    """Hand the incident to a human: charge T_h; service counts as restored T_h after the hand-over (DESIGN 6.5)."""
    run.escalated, run.reason, run.done = True, reason, True         # the incident ends here
    run.cost_esc = run.model.t_h_s                                   # c_esc = T_h
    run.t_restore = float(run.env.elapsed()) + run.model.t_h_s       # restored T_h after the hand-over
    add_step(run, "escalate", "", "", stated, 0.0, run.cost_esc)     # log it


def json_safe(record: dict) -> dict:                        # any dict -> a copy that json.dumps accepts
    """A JSON-safe copy of a provider's last_call record (tuples become lists, anything odd becomes text)."""
    return json.loads(json.dumps(record, default=str))      # round trip through JSON


def check_meta(meta: dict) -> dict:                         # caller's identity dict -> the same with defaults
    """Require the identity of the incident; default the mode to replay."""
    missing = [k for k in IDENTITY_KEYS if k not in meta]   # absent keys
    if missing:                                             # the caller forgot some
        raise KeyError(f"incident_meta lacks {missing}")    # name them
    return {"mode": "replay", **meta}                       # mode defaults to replay


def provider_tag(arm, allow_mock: bool) -> str:               # arm, mock switch -> text saying what produced the beliefs
    """'none' for Bayesian arms; for model arms the provider's own result_tag, which refuses a mock unless allow_mock (agent/MODEL_ARMS.md 5b)."""
    source = getattr(arm, "belief_provider", None)            # the belief provider of arms C and D
    if source is not None and hasattr(source, "result_tag"):  # real and mock providers of agent.llm and agent.jev have it
        return source.result_tag(allow_mock=allow_mock)       # e.g. anthropic:claude-sonnet-5-5, jev:jev-1.13.0, mock:mock-1
    return arm.provider                                       # providers without a tag: the price-list key


def run_incident(env, arm, tau_spec: str, model: CostModel, incident_meta: dict, *, result_cls=IncidentResult,  # environment, arm, threshold, cost model, identity -> (row, steps)
                 cpu_clock=time.process_time, allow_mock: bool = False, side: dict | None = None, on_step=None):  # optional result class, CPU clock (fakeable in tests), dry-run switch, side log of model calls, step listener
    """Run one incident with one arm (DESIGN 7.1) and return (result row, step records)."""
    meta = check_meta(incident_meta)                                                                    # identity of this incident
    tau_spec = str(tau_spec)                                                                            # "0.9", "schedule", ...
    model.agent_cost(0, 0, 0.0, arm.provider)                                                           # fail now, not after the first model call, if the provider has no price list
    tag = provider_tag(arm, allow_mock)                                                                 # fail now if a mock would label a real results row
    n = len(model.faults)                                                                               # number of hypotheses
    prior = np.full(n, 1.0 / n)                                                                         # uniform prior over the nine faults
    run = Run(env=env, arm=arm, model=model, tau_spec=tau_spec, truth=meta["fault_id"], cpu_clock=cpu_clock, ticket_pc=meta["ticket_pc"], on_step=on_step)  # fresh state
    run.incident_id = meta.get("incident_id") or f"{meta['mode']}-{arm.name}-{tau_spec}-{meta['instance_id']}-{meta['seed']}"  # unique per incident
    run.n_users = int(env.n_users())                                                                    # measured before any repair
    ticket = env.ticket_label()                                                                         # observation 0
    if ticket not in model.ticket_labels:                                                               # the tables never saw this complaint
        raise ValueError(f"ticket label {ticket!r} is not in the tables' ticket labels {model.ticket_labels}")  # fail loudly
    run.exact = bayes_update(prior, model.ticket_likelihood, model.ticket_labels.index(ticket))         # the ticket is evidence
    ticket_text = env.ticket_output() if hasattr(env, "ticket_output") else ""                          # raw text of the user check, which arms C and D read
    run.history.append(("ticket", TICKET_COMMAND, ticket_text, ticket))                                 # the arm sees it
    add_step(run, "ticket", "", ticket, prior)                                                          # step 0
    usable = usable_tools(env, model)                                                                   # candidate tests
    while not run.done:                                                                                 # until restored or escalated (bounded by K_max and J_max)
        step_now = len(run.steps)                                                                       # number of the step this decision leads to
        seeded = {"order_seed": (int(meta["seed"]), step_now)} if getattr(arm, "wants_order_seed", False) else {}  # model arms shuffle their options per call
        stated, tin, tout = timed(run, arm.stated_belief, run.exact, list(run.history), **seeded)       # the belief the arm acts on
        call = getattr(arm, "last_call", None)                                                          # the provider's record of the model call just made (arms C and D only)
        if side is not None and call:                                                                   # the caller wants it logged next to the step records
            side[step_now] = json_safe(call)                                                            # keyed by the step this decision leads to
        run.tokens_in, run.tokens_out = run.tokens_in + tin, run.tokens_out + tout                      # model tokens used
        latency = float(getattr(arm, "last_latency_s", 0.0))                                            # seconds a model call took (0 for Bayesian arms)
        run.model_s += latency                                                                          # summed, because a local model's agent cost is this time
        if latency > 0.0 and hasattr(env, "advance"):                                                   # replayed time must include the model's thinking time
            env.advance(latency)                                                                        # move the replay clock (the live clock moves by itself)
        best = int(np.argmax(stated))                                                                   # most believed cause
        fault, conf = model.faults[best], float(stated[best])                                           # and how much the arm believes it
        if conf >= model.tau(fault, tau_spec):                                                          # sure enough: repair
            do_repair(run, fault, stated, conf)                                                         # repair, verify, maybe escalate
        elif run.n_tests >= model.k_max:                                                                # out of test budget
            do_escalate(run, "k_max", stated)                                                           # hand over
        else:                                                                                           # keep testing
            scores = score_tests(model, stated, usable)                                                 # gain and cost of every candidate
            if not scores or max(s[1] for s in scores) < model.eig_min_bits:                            # no test is informative any more
                do_escalate(run, "eig", stated)                                                         # hand over
                continue                                                                                # the incident has ended
            tool = timed(run, arm.next_test, stated, list(run.history), list(usable))                   # the arm picks
            if tool is None:                                                                            # the arm sees nothing worth running
                do_escalate(run, "no_test", stated)                                                     # hand over
            else:                                                                                       # run it
                do_test(run, tool, stated, scores)                                                      # test, charge, update, log
    if tag.startswith(("local", "claude-cli")):                                                                         # a model on our own machine: no token price exists
        cost_agent = run.model_s                                                                        # the seconds its calls took (wall clock, as an operator would wait)
    else:                                                                                               # Bayesian arms and priced providers
        cost_agent = model.agent_cost(run.tokens_in, run.tokens_out, run.cpu_s, arm.provider)           # the arm's own running cost
    cost_outage = model.omega * run.n_users * run.t_restore                                             # users affected x time to restore, weighted by omega
    total = run.cost_tests + run.cost_repairs + run.cost_damage + cost_agent + run.cost_esc + cost_outage  # six terms (DESIGN 6.1)
    identity = {"incident_id": run.incident_id, "arm": arm.name, "tau": tau_spec, "mode": meta["mode"], "cost_model": model.label,  # who and how
                "seed": int(meta["seed"]), "fault_id": meta["fault_id"], "instance_id": meta["instance_id"], "ticket_pc": meta["ticket_pc"]}  # which incident
    costs = {"cost_tests_s": run.cost_tests, "cost_repairs_s": run.cost_repairs, "cost_damage_s": run.cost_damage,  # first three terms
             "cost_agent_s": cost_agent, "cost_escalation_s": run.cost_esc, "cost_outage_s": cost_outage, "cost_total_s": total,  # the rest
             "tokens_in": run.tokens_in, "tokens_out": run.tokens_out}                                  # model tokens
    outcomes = {"restored": run.restored, "escalated": run.escalated, "n_tests": run.n_tests, "n_repairs": run.n_repairs,  # what happened
                "n_wrong_repairs": run.n_wrong, "first_repair_correct": run.first_correct, "first_repair_confidence": run.first_conf,  # safety
                "n_failed_repairs": run.n_failed, "repair_log": run.repair_log,                         # repairs that did not restore service, and every repair in full
                "repair_confidences": run.confidences, "new_failures": run.new_failures, "t_restore_s": run.t_restore,  # calibration and time
                "first_repair_fault": run.first_fault, "escalation_reason": run.reason, "n_users": run.n_users,  # extras
                "provider_tag": tag}                                                                    # what produced the beliefs
    return build_result(result_cls, identity, costs, outcomes), run.steps                               # the row and its steps


def csv_value(value):                                       # any field value -> one CSV cell
    """One CSV cell: None is empty, lists and dicts are JSON, everything else as is."""
    if value is None:                                       # no value (for example first_repair_confidence without a repair)
        return ""                                           # empty cell
    if isinstance(value, (list, tuple, dict)):              # structured field such as repair_confidences
        return json.dumps(value)                            # one JSON cell
    return value                                            # numbers, strings and booleans


def run_batch(arms, taus: list, incidents: list[dict], make_env, model: CostModel, mode: str, results_dir: str | Path, *,  # arms (or a factory per tau), taus, incidents, environment factory, model, mode, folder
              result_cls=IncidentResult, cpu_clock=time.process_time, progress=None, allow_mock: bool = False) -> list:  # optional result class, CPU clock, progress callback and dry-run switch
    """Run every arm at every tau on identical incidents; write results/incidents_<mode>.csv and results/raw/steps/<mode>/<arm>.jsonl."""
    results_dir = Path(results_dir)                                                                     # output root
    steps_dir = results_dir / "raw" / "steps" / mode                                                    # one JSON-lines file per arm
    steps_dir.mkdir(parents=True, exist_ok=True)                                                        # make sure the folders exist
    per_tau = {tau: list(arms(tau) if callable(arms) else arms) for tau in taus}                        # arms for each tau (arm B is trained per tau)
    arm_names = list(dict.fromkeys(a.name for lst in per_tau.values() for a in lst))                    # distinct names, first appearance first
    names = [f.name for f in dataclasses.fields(result_cls)]                                            # CSV columns: the dataclass fields in order
    rows = []                                                                                           # finished results
    with ExitStack() as stack:                                                                          # close every file even on error
        out = stack.enter_context(open(results_dir / f"incidents_{mode}.csv", "w", newline="", encoding="utf-8"))  # the table
        writer = csv.DictWriter(out, fieldnames=names)                                                  # one column per field
        writer.writeheader()                                                                            # header row
        step_files = {n: stack.enter_context(open(steps_dir / f"{n}.jsonl", "w", encoding="utf-8")) for n in arm_names}  # step logs
        for i, inc in enumerate(incidents):                                                             # every incident once per arm and tau: the arms are paired on (instance, seed)
            for tau in taus:                                                                            # each threshold
                for arm in per_tau[tau]:                                                                # each arm faces the same recorded world
                    side: dict = {}                                                                     # model-call records of this incident, by step number
                    result, steps = run_incident(make_env(inc), arm, tau, model, {**inc, "mode": mode}, result_cls=result_cls, cpu_clock=cpu_clock, allow_mock=allow_mock, side=side)  # one incident
                    writer.writerow({k: csv_value(v) for k, v in dataclasses.asdict(result).items()})   # one row
                    for st in steps:                                                                    # its steps
                        line = dataclasses.asdict(st)                                                   # the StepRecord fields, unchanged
                        if st.step in side:                                                             # the step that followed a model call (arms C and D)
                            line["model_call"] = side[st.step]                                          # option order, seed, tokens, sampling ... next to the record, not inside it
                        step_files[arm.name].write(json.dumps(line) + "\n")                             # one JSON line per step
                    rows.append(result)                                                                 # keep it for the caller
            if progress is not None:                                                                    # optional progress report
                progress(i + 1, len(incidents))                                                         # incidents done, incidents in total
    return rows                                                                                         # all results, in the order they ran
