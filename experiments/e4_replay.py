"""E4: every arm on the same scoring incidents, replayed from the observation bank (E1) and the repair matrix (E2) (DESIGN 8)."""

from __future__ import annotations                                       # type hints may name classes defined further down
import argparse                                                          # command-line options
import sys                                                               # exit code and progress output
import time                                                              # progress timing
from pathlib import Path                                                 # file-system paths
import numpy as np                                                       # the uniform prior, for arm B's training costs
from agent import claude_cli  # arm C through the Claude Code command line
from agent import jev, llm, local                                        # model providers: Jev-compatible server, environment helpers, local models
from agent.arms import ModelArm, make_arm_a, make_arm_e, make_arm_ek, train_arm_b  # the arms
from agent.env import ReplayEnv, load_replay_data                        # replay of recorded measurements
from agent.runner import run_batch                                       # runs and writes everything
from contracts import IncidentResult                                     # the result row
from cost.bank_io import read_instances                                  # bank instances
from cost.model import CostModel                                         # the cost model
from experiments.check_leakage import find_leaks                         # the run refuses to start on a leak

ARM_NAMES = ("A", "B", "E", "Ex0.5", "Ex2", "Ex3")          # arms that need no model API (C and D plug in through agent.arms.ModelArm)
INCIDENT_SEED_BASE = 100000                                 # incident seeds start here, apart from the instance seeds (tuning 0-999, scoring 1000+)


def scoring_incidents(bank_dir, n_per_instance: int) -> list[dict]:                                     # bank folder, replays per instance -> incident dicts
    """n replays of every visible scoring instance; seed = base + 1000 x instance index + repetition, unique per incident."""
    scoring = sorted((i for i in read_instances(bank_dir) if i["split"] == "scoring" and i.get("visible", True)),  # visible scoring instances only, in a fixed order
                     key=lambda i: i["instance_id"])                                                    # fixed order, so seeds do not depend on file order
    return [{"instance_id": inst["instance_id"], "fault_id": inst["fault_id"], "ticket_pc": inst["ticket_pc"],  # which incident
             "seed": INCIDENT_SEED_BASE + 1000 * idx + rep}                                             # the pairing key
            for idx, inst in enumerate(scoring) for rep in range(n_per_instance)]                       # every repetition


def invisible_scoring(bank_dir) -> dict[str, int]:                              # bank folder -> scoring instances left out because no user would have called, per fault
    """Visible scoring instances are replayed; the others are counted here so the report can state how many were excluded (DESIGN 3.5)."""
    left_out: dict[str, int] = {}                                               # fault -> number of invisible scoring instances
    for inst in read_instances(bank_dir):                                       # every instance of the bank
        if inst["split"] == "scoring" and not inst.get("visible", True):        # a scoring instance with no abnormal user check
            left_out[inst["fault_id"]] = left_out.get(inst["fault_id"], 0) + 1  # one more excluded
    return left_out                                                             # empty when every scoring instance was visible


def arm_factory(names: list[str], model: CostModel, bank_dir, order_fn=None, train_fn=None, step_fn=None, belief_providers=None):  # arm names, model, bank, optional stand-ins, providers of C and D -> function tau -> arms
    """Return a function tau -> arms; arm B is trained afresh for each threshold on tuning incidents of the bank."""
    uniform = np.full(len(model.faults), 1.0 / len(model.faults))                                       # costs are ranked under the prior belief
    cost_s = {t: model.expected_test_cost(t, uniform) for t in model.tools if model.allowed(t)}         # tree split costs

    def arms_for(tau: str) -> list:                                                                     # threshold -> arms
        """The arms to run at one threshold."""
        arms = []                                                                                       # in the order of names
        for name in names:                                                                              # each requested arm
            if name == "A":                                                                             # fixed order
                arms.append(make_arm_a(model, order_fn))                                                # cheapest first, cycling
            elif name == "E":                                                                           # exact belief, gain per cost
                arms.append(make_arm_e(model))                                                          # reference arm
            elif name.startswith("Ex"):                                                                 # tempered exact belief
                arms.append(make_arm_ek(model, float(name[2:])))                                        # Ex0.5, Ex2, Ex3
            elif name == "B":                                                                           # offline decision tree
                tree_tau = float(np.mean([model.tau(f, tau) for f in model.faults])) if tau == "schedule" else float(tau)  # the tree takes one number
                arms.append(train_arm_b(str(bank_dir), cost_s, tree_tau, train_fn=train_fn, step_fn=step_fn))  # trained on tuning incidents
            elif name in ("C", "D"):                                                                    # C and D need a belief provider
                if name not in (belief_providers or {}):                                                # none was given for this arm
                    raise ValueError(f"arm {name!r} needs a belief provider (a ModelArm source): pass belief_providers={{{name!r}: ...}} or use --local-model / --jev-base-url")  # say so
                arms.append(ModelArm(name, belief_providers[name], model, "none"))                      # local providers have no price list; the runner charges their call time
            else:                                                                                       # not an arm at all
                raise ValueError(f"arm {name!r} is not available here; known arms: {', '.join(ARM_NAMES)}, C, D")  # say so
        return arms                                                                                     # ready to run

    return arms_for                                                                                     # the factory run_batch calls once per threshold


def run_e4(bank_dir, matrix_csv, tables_path, calibration_path, constants_path, out_dir, arms=ARM_NAMES, taus=("0.7", "0.8", "0.9", "0.95"),  # input paths, arms, thresholds, replays, reading variant, switches -> result rows
           n_per_instance: int = 20, reading: str = "R2", use_effort_units: bool = False, result_cls=IncidentResult,  # result record class and stand-ins for other teams' functions
           order_fn=None, train_fn=None, step_fn=None, cpu_clock=time.process_time, quiet: bool = False, belief_providers=None) -> list:  # CPU clock, silence flag, providers of arms C and D
    """Check for leakage, build the cost model, replay every arm at every tau, write results/incidents_replay.csv and the step logs."""
    incidents = scoring_incidents(bank_dir, n_per_instance)                                             # the scoring incidents
    leaks = find_leaks(bank_dir, tables_path, matrix_csv, incidents)                                    # refuse to run on contaminated data
    if leaks:                                                                                           # tuning data reached the scoring side or the other way round
        raise SystemExit("refusing to run, leakage found:\n  " + "\n  ".join(leaks))                    # stop
    model = CostModel(constants_path, tables_path, calibration_path, reading=reading, use_effort_units=use_effort_units)  # costs
    data = load_replay_data(bank_dir, matrix_csv)                                                       # load the bank and the matrix once
    calibration = model.calibration                                                                     # the same calibration the model uses, for the replayed settling waits

    def make_env(inc: dict) -> ReplayEnv:                                                               # incident dict -> fresh ReplayEnv
        """A fresh replay of one incident; every arm and tau gets the same draws because they share (instance, seed)."""
        return ReplayEnv(None, None, calibration, inc["instance_id"], inc["seed"], data=data)           # recorded world

    started = time.time()                                                                               # for the progress line

    def progress(done: int, total: int) -> None:                                                        # incidents done, incidents in total -> prints a counter
        """Overwrite one progress line on stderr."""
        if not quiet and (done == total or done % max(total // 50, 1) == 0):                            # about fifty updates, and the last one
            print(f"\r{done}/{total} incidents, {time.time() - started:.0f} s", end="", file=sys.stderr)  # counter and elapsed time

    rows = run_batch(arm_factory(list(arms), model, bank_dir, order_fn, train_fn, step_fn, belief_providers), list(taus), incidents, make_env, model, "replay",  # run
                     out_dir, result_cls=result_cls, cpu_clock=cpu_clock, progress=progress)            # write
    if not quiet:                                                                                       # finish the progress line
        print(file=sys.stderr)                                                                          # newline
    after = find_leaks(bank_dir, None, None, str(Path(out_dir) / "incidents_replay.csv"))               # check the file that was written
    if after:                                                                                           # cannot happen unless the incidents list was changed
        raise SystemExit("leakage in the written incidents:\n  " + "\n  ".join(after))                  # stop
    return rows                                                                                         # for the caller and the tests


def build_belief_providers(arms, local_model=None, local_base_url=None, jev_base_url=None, jev_model=None, cache_path=None, claude_cli_model=None) -> dict:  # options -> {"C": provider, "D": provider}
    """Arm C: the local verbal model. Arm D: the Jev-compatible server if --jev-base-url is given, else the local log-probability model. Only the arms asked for."""
    wrap = (lambda p: local.CachedProvider(p, cache_path)) if cache_path else (lambda p: p)  # one shared cache file; the provider tag is part of every key
    out = {}                                                                                            # arm name -> provider
    if "C" in arms and local_model:                                                                     # verbal substitute for arm C
        out["C"] = wrap(local.LocalVerbalProvider(local_model, base_url=local_base_url or local.DEFAULT_BASE_URL))  # temperature 0, seed 0
    if "C" in arms and claude_cli_model:                                                                   # a vendor model through the command line wins over the local one
        out["C"] = wrap(claude_cli.ClaudeCliProvider(claude_cli_model))                                     # subscription call, no key
    if "D" in arms and jev_base_url:                                                                    # a Jev-compatible server
        env = dict(llm.effective_env())                                                                 # shell plus .env
        env["TYPESAFE_BASE_URL"] = jev_base_url                                                         # the option wins over the environment
        if jev_model:                                                                                   # the option wins over ND_JEV_MODEL
            env["ND_JEV_MODEL"] = jev_model                                                             # model name for the results tag
        out["D"] = wrap(jev.make_jev_provider(env=env))                                                 # no key needed on a loopback address
    elif "D" in arms and local_model:                                                                   # log-probability substitute for arm D
        out["D"] = wrap(local.LocalTypedProvider(local_model, base_url=local_base_url or local.DEFAULT_BASE_URL))  # temperature 0, seed 0
    return out                                                                                          # arms without a source are left out; run_e4 refuses them


def main(argv: list[str] | None = None) -> int:                                                         # optional argument list -> exit code
    """Command line for E4; defaults read the standard result paths."""
    ap = argparse.ArgumentParser(description=__doc__)                                                   # option parser
    ap.add_argument("--arms", default=",".join(ARM_NAMES), help="comma-separated arms (A,B,E,Ex0.5,Ex2,Ex3)")  # which arms
    ap.add_argument("--taus", default="0.7,0.8,0.9,0.95", help="comma-separated thresholds; 'schedule' is the cost-dependent tau")  # which taus
    ap.add_argument("--n", type=int, default=20, help="replays per scoring instance (DESIGN 8: 20)")    # incidents per instance
    ap.add_argument("--reading", choices=("R2", "R3"), default="R2", help="reading-effort variant (D2)")  # R2 or R3
    ap.add_argument("--units", action="store_true", help="agents plan with the work plan's 1-5 effort units (sensitivity item 6)")  # units mode
    ap.add_argument("--bank", default="results/bank", help="E1 bank folder")                            # input
    ap.add_argument("--matrix", default="results/repair_matrix.csv", help="E2 repair matrix")           # input
    ap.add_argument("--tables", default="results/tables_v1.json", help="likelihood tables built from tuning runs")  # input
    ap.add_argument("--calibration", default="results/calibration_v1.json", help="output of cost.calibrate")  # input
    ap.add_argument("--constants", default="cost/constants_v1.1.json", help="frozen constants")         # input
    ap.add_argument("--out-dir", default="results", help="folder for incidents_replay.csv and raw/steps/replay/")  # output
    ap.add_argument("--local-model", default=None, help="arms C and D on this local chat model (OpenAI-compatible server, no API key)")  # local model name
    ap.add_argument("--local-base-url", default=None, help=f"local server root, default {local.DEFAULT_BASE_URL}")  # local server
    ap.add_argument("--jev-base-url", default=None, help="arm D on a Jev-compatible server at this URL (a loopback address needs no key)")  # Jev-compatible server
    ap.add_argument("--jev-model", default=None, help="model name served there (else ND_JEV_MODEL); labels the results as local-kev:<name>")  # its model
    ap.add_argument("--claude-cli-model", default=None, help="arm C on this Claude model through the claude command line (subscription, no API key)")  # vendor model without a key
    ap.add_argument("--belief-cache", default=None, help="JSON-lines file: model answers are stored there and replayed on a rerun")  # cache file
    args = ap.parse_args(argv)                                                                          # parse the command line
    arms = args.arms.split(",")                                                                         # arm names
    providers = build_belief_providers(arms, args.local_model, args.local_base_url, args.jev_base_url, args.jev_model, args.belief_cache, args.claude_cli_model)  # arms C and D, if asked for
    rows = run_e4(args.bank, args.matrix, args.tables, args.calibration, args.constants, args.out_dir, arms, args.taus.split(","),  # run everything with the options given
                  args.n, args.reading, args.units, belief_providers=providers or None)                 # run everything
    print(f"{len(rows)} incident rows -> {Path(args.out_dir) / 'incidents_replay.csv'}")                # headline
    left_out = invisible_scoring(args.bank)                                                             # DESIGN 3.5: the number excluded per fault is reported
    print(f"invisible scoring instances excluded: {left_out if left_out else 'none'}")                  # which faults lost instances, and how many
    return 0                                                                                            # success


if __name__ == "__main__":                                  # run as: uv run python -m experiments.e4_replay
    sys.exit(main())                                        # exit code
