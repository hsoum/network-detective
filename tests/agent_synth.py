"""Synthetic world for the offline tests of cost/ and agent/: a small bank, repair matrix, tables and calibration written to disk."""

from __future__ import annotations                           # type hints may name classes defined further down
import csv                                                   # the repair matrix is a CSV file
import gzip                                                  # runs.jsonl.gz is gzip-compressed
import json                                                  # instances, tables and calibration are JSON
from dataclasses import dataclass                            # test-only result record
from pathlib import Path                                     # file-system paths
import numpy as np                                           # seeded random draws
from contracts import MUST_FAULTS, RepairResult, ToolResult  # fault order and the records the environments return
from cost.bank_io import read_matrix                         # typed matrix rows for the calibration
from cost.calibrate import calibrate                         # builds the calibration file from the matrix
from cost.model import CostModel                             # the model under test

REPO = Path(__file__).resolve().parent.parent               # repository root
CONSTANTS = REPO / "cost" / "constants_v1.1.json"           # the frozen constants in force (v1.1), used as they are

# tool -> (labels with "ok" first, base seconds, output lines, output tokens, bytes sent, router hops); real tool names, invented numbers
TOOLS = {                                                                        # tool -> (labels, base seconds, lines, tokens, bytes sent, hops); real tool names, invented numbers
    "dig_name": (("ok", "timeout", "slow", "refused"), 1.0, 12, 120, 90, 4),     # name lookup
    "resolv_conf": (("ok", "wrong"), 0.2, 3, 30, 0, 0),                          # resolver configuration of the PC
    "ping_web": (("ok", "loss", "unreachable", "slow"), 2.2, 10, 100, 1680, 5),  # ping burst to the service
    "route_default": (("ok", "wrong_gateway", "no_address"), 0.2, 3, 40, 0, 0),  # default route of the PC
    "ospf_neighbors_path": (("ok", "missing"), 0.8, 8, 90, 0, 0),                # OSPF adjacencies on the path routers
    "tc_services": (("ok", "shaped"), 0.4, 6, 70, 0, 0),                         # queueing discipline on the servers
}
# fault -> {tool: (abnormal label, probability the tool shows it)}; every other cell is "ok" with 95 percent
SIGNATURE = {                                                                                           # fault -> {tool: (abnormal label, probability)}
    "dns_service_down": {"dig_name": ("timeout", 0.9)},                                                 # lookups time out
    "host_incorrect_dns": {"dig_name": ("timeout", 0.9), "resolv_conf": ("wrong", 0.9)},                # same, but the PC's resolver is wrong
    "dns_lookup_latency": {"dig_name": ("slow", 0.85), "tc_services": ("shaped", 0.6)},                 # late answers
    "netem_random_loss": {"ping_web": ("loss", 0.75)},                                                  # random loss on a link
    "link_packet_corruption": {"ping_web": ("loss", 0.65)},                                             # a look-alike of random loss that no tool here separates
    "ospf_neighbor_missing": {"ping_web": ("unreachable", 0.8), "ospf_neighbors_path": ("missing", 0.8)},  # routing gone
    "host_incorrect_gateway": {"ping_web": ("unreachable", 0.8), "route_default": ("wrong_gateway", 0.85)},  # bad default route
    "link_capacity_bottleneck": {"ping_web": ("slow", 0.7), "tc_services": ("shaped", 0.3)},            # rate cap
    "incast_traffic_network_limitation": {"ping_web": ("slow", 0.7), "tc_services": ("shaped", 0.7)},   # server-side cap
}
TICKET_OUTPUT = {                                                                                       # raw user-check text per ticket label, in the shape of the live outputs captured in tests/test_lab_user_check.py
    "dns_fail": "inet_ok\n;; communications error to 10.200.0.2#53: connection refused\n---\ncode=000 dns=0.000000 conn=0.000000 total=0.008149",  # resolver dead
    "dns_slow": "inet_ok\nweb99.local.\t\t3600\tIN\tA\t10.200.0.7\n;; Query time: 1002 msec\n---\ncode=200 dns=1.006709 conn=1.011064 total=1.877782",  # late lookup
    "slow": "inet_ok\nweb99.local.\t\t3600\tIN\tA\t10.200.0.7\n;; Query time: 4 msec\n---\ncode=200 dns=0.007635 conn=0.011289 total=8.482332",  # slow page
    "connect_fail": "inet_ok\nweb99.local.\t\t3600\tIN\tA\t10.200.0.7\n;; Query time: 5 msec\n---\ncode=000 dns=0.006000 conn=0.000000 total=15.000000",  # no page
    "no_address": ";; UDP setup with 10.200.0.2#53(10.200.0.2) for web99.local failed: network unreachable.\n---\ncode=000 dns=0.000000 conn=0.000000 total=0.000123",  # lost lease
}
TICKET_LABELS = ("dns_fail", "dns_slow", "connect_fail", "slow", "no_address")                          # labels of the user's complaint
TICKET_OF = {                                                                                           # the label each fault mostly produces
    "dns_service_down": "dns_fail", "host_incorrect_dns": "dns_fail", "dns_lookup_latency": "dns_slow",  # DNS family
    "netem_random_loss": "slow", "link_packet_corruption": "slow", "ospf_neighbor_missing": "connect_fail",  # loss and routing
    "host_incorrect_gateway": "connect_fail", "link_capacity_bottleneck": "slow", "incast_traffic_network_limitation": "slow"}  # rest


@dataclass(frozen=True)                                     # immutable record
class PlausibleResult:                                      # test-only stand-in for IncidentResult
    """A test-only stand-in for IncidentResult whose outcome block is a plausible guess (the real one is Hichem's TODO)."""
    incident_id: str                                        # identity block, as in contracts.IncidentResult
    arm: str                                                # agent arm
    tau: str                                                # repair threshold
    mode: str                                               # replay or live
    cost_model: str                                         # constants version and reading variant
    seed: int                                               # pairing key
    fault_id: str                                           # true fault
    instance_id: str                                        # fault instance
    ticket_pc: str                                          # PC that called
    cost_tests_s: float                                     # cost block, as in contracts.IncidentResult
    cost_repairs_s: float                                   # repairs
    cost_damage_s: float                                    # clean-up of new failures
    cost_agent_s: float                                     # the agent's own cost
    cost_escalation_s: float                                # human handling
    cost_outage_s: float                                    # users x time
    cost_total_s: float                                     # sum of the six terms
    tokens_in: int                                          # model input tokens
    tokens_out: int                                         # model output tokens
    restored: bool                                          # outcome block: service verified by the agent's own repair
    escalated: bool                                         # handed to a human
    n_tests: int                                            # tests run
    n_repairs: int                                          # repairs made
    n_wrong_repairs: int                                    # repairs aimed at the wrong fault
    first_repair_correct: bool | None                       # first repair aimed at the true fault (None without a repair)
    first_repair_confidence: float | None                   # stated belief at the first repair (None without a repair)
    new_failures: int                                       # repairs that broke something else
    t_restore_s: float                                      # seconds from injection to verified service


@dataclass(frozen=True)                                     # immutable record
class ExtendedResult(PlausibleResult):                      # PlausibleResult plus the extra outcome keys
    """PlausibleResult plus the extra outcome keys the runner computes (used where a test needs them in the row)."""
    repair_confidences: list                                # (confidence, correct) per repair
    first_repair_fault: str | None                          # fault targeted by the first repair
    escalation_reason: str                                  # eig, k_max, j_max or no_test; empty when not escalated
    n_users: int                                            # users affected, the N in the outage term
    provider_tag: str                                       # what produced the beliefs: none, anthropic:<model>, jev:<model> or mock:<model>


def true_likelihood(fault: str, tool: str, fp: float = 0.05) -> dict[str, float]:  # fault, tool, noise level -> {label: probability}
    """The generating distribution of the labels of one tool under one fault."""
    labels = TOOLS[tool][0]                                                        # labels of the tool, "ok" first
    p = {label: 0.0 for label in labels}                                           # start empty
    hit = SIGNATURE.get(fault, {}).get(tool)                                       # (abnormal label, probability) if the fault affects the tool
    if hit:                                                                        # the fault shows on this tool
        p[hit[0]], p["ok"] = hit[1], 1.0 - hit[1]                                  # the abnormal label, else ok
    else:                                                                          # the tool is unaffected: ok, with a little false-positive noise
        p["ok"] = 1.0 - fp                                                         # mostly ok
        for label in labels[1:]:                                                   # the abnormal labels share the noise
            p[label] = fp / (len(labels) - 1)                                      # equal shares
    return p                                                                       # sums to 1


def draw(rng: np.random.Generator, dist: dict[str, float]) -> str:                      # random generator, {label: probability} -> one label
    """One label from a distribution given as {label: probability}."""
    labels = list(dist)                                                                 # candidate labels
    return labels[int(rng.choice(len(labels), p=np.array([dist[k] for k in labels])))]  # weighted draw


def build_world(root: Path, seed: int = 0, k: int = 5, n_tuning: int = 3, n_scoring: int = 3, alpha: float = 0.5,  # folder, seed, repetitions, instances per split, smoothing
                equivalents: tuple = ()) -> dict:                                                       # repair pairs that also restore service -> paths and rows
    """Write bank/instances.jsonl, bank/runs.jsonl.gz, repair_matrix.csv, tables_v1.json, calibration_v1.json under root."""
    rng = np.random.default_rng(seed)                                                                   # every random draw below is seeded
    bank = root / "bank"                                                                                # the bank folder
    bank.mkdir(parents=True, exist_ok=True)                                                             # make sure it exists
    instances, runs, matrix = [], [], []                                                                # rows of the three files
    for fault in MUST_FAULTS:                                                                           # every fault
        for split, seeds in (("tuning", range(n_tuning)), ("scoring", range(1000, 1000 + n_scoring))):  # tuning seeds < 1000
            for s in seeds:                                                                             # each instance
                iid = f"{fault}__pc_1_1_1_1__h{s}-eth0__sev{s}"                                         # unique instance id
                main = TICKET_OF[fault]                                                                 # the label this fault usually produces
                tdist = {t: (0.85 if t == main else 0.15 / (len(TICKET_LABELS) - 1)) for t in TICKET_LABELS}  # ticket noise
                users = 1 + int(rng.integers(2))                                                        # PCs affected (drawn before the ticket label, as always)
                tlabel = draw(rng, tdist)                                                               # what the user's first abnormal check showed
                instances.append({"instance_id": iid, "fault_id": fault, "split": split, "seed": s, "ticket_pc": "pc_1_1_1_1",  # identity
                                  "host": "h", "intf": "eth0", "params": {}, "n_users": users, "visible": True,  # where, who
                                  "ticket_label": tlabel, "ticket_output": TICKET_OUTPUT[tlabel], "ticket_seconds": 1.5, "injected_at": 0.0,  # ticket
                                  "persisted": True, "reset_ok": True})                                 # bookkeeping
                for tool, (labels, base, lines, tokens, sent, hops) in TOOLS.items():                   # E1: every tool, k repetitions
                    for rep in range(k):                                                                # each repetition
                        label = draw(rng, true_likelihood(fault, tool))                                 # what the tool printed
                        runs.append({"instance_id": iid, "fault_id": fault, "split": split, "tool": tool, "rep": rep, "label": label,  # identity
                                     "seconds": base * (3.0 if label != "ok" else 1.0) + float(rng.random()) * 0.1,  # abnormal runs are slower
                                     "lines": lines, "tokens": tokens, "bytes_sent": sent, "hops": hops,  # size and traffic
                                     "output": f"{tool} {rep} {label} " + "word " * (tokens // 8), "ts": float(len(runs))})  # raw text
                if split != "tuning":                                                                   # E2 runs on tuning instances only
                    continue                                                                            # no repairs for scoring instances
                for repair in MUST_FAULTS:                                                              # E2: every repair on every fault
                    ok = repair == fault or (fault, repair) in equivalents                              # the repair restores service
                    for rep in range(k if repair == fault else 1):                                      # correct x k, wrong x 1
                        broke = (not ok) and rng.random() < 0.25                                        # a wrong repair sometimes breaks something else
                        matrix.append({"instance_id": iid, "fault_id": fault, "repair": "repair_" + repair, "correct": repair == fault,  # which
                                       "rep": rep, "seconds": float(2 + 4 * rng.random()) if ok else float(1 + 2 * rng.random()),  # repair time
                                       "changed": ok or bool(rng.integers(2)),                          # a wrong repair may find nothing to change
                                       "settle_seconds": float(4 + 8 * rng.random()) if ok else 60.0,   # time to stable service, or the poll cap
                                       "service_up": ok, "new_failures": "ospf:router_core_1" if broke else "",  # outcome
                                       "verify_seconds": 1.5, "rollback_seconds": 0.0 if ok else 5.0, "rollback_ok": True,  # verification and undo
                                       "cleanup_seconds": float(20 + 10 * rng.random()) if broke else 0.0, "ts": float(len(matrix))})  # clean-up
    with open(bank / "instances.jsonl", "w", encoding="utf-8") as f:                                    # E1 instances
        f.writelines(json.dumps(i) + "\n" for i in instances)                                           # one line each
    with gzip.open(bank / "runs.jsonl.gz", "wt", encoding="utf-8") as f:                                # E1 runs
        f.writelines(json.dumps(r) + "\n" for r in runs)                                                # one line each
    matrix_csv = root / "repair_matrix.csv"                                                             # E2 matrix
    with open(matrix_csv, "w", newline="", encoding="utf-8") as f:                                      # CSV with a header
        w = csv.DictWriter(f, fieldnames=list(matrix[0]))                                               # columns of DATA.md
        w.writeheader()                                                                                 # header row
        w.writerows(matrix)                                                                             # data rows
    tables = build_tables(instances, runs, alpha)                                                       # tuning-only likelihood tables
    tables_json = root / "tables_v1.json"                                                               # where the model reads them
    tables_json.write_text(json.dumps(tables), encoding="utf-8")                                        # write
    users = {i["instance_id"]: i["n_users"] for i in instances}                                         # users affected per instance
    cal = calibrate(read_matrix(matrix_csv), users)                                                     # T_settle, c_wrong, verify-failure counts
    cal_json = root / "calibration_v1.json"                                                             # where the model reads it
    cal_json.write_text(json.dumps(cal), encoding="utf-8")                                              # write
    return {"root": root, "bank": bank, "matrix": matrix_csv, "tables": tables_json, "calibration": cal_json, "tables_dict": tables,  # paths
            "instances": instances, "runs": runs, "matrix_rows": matrix, "calibration_dict": cal}       # and the rows


def median_seconds(runs: list[dict], tool: str, fault: str) -> float:                                   # runs, tool, fault -> seconds
    """Median wall-clock seconds of one tool under one fault over the given runs."""
    return float(np.median([r["seconds"] for r in runs if r["tool"] == tool and r["fault_id"] == fault]))  # median


def build_tables(instances: list[dict], runs: list[dict], alpha: float) -> dict:                        # instances, runs, smoothing -> tables dict
    """tables_v1.json from the TUNING runs only: additive smoothing alpha, medians for the cost terms."""
    tuning = [r for r in runs if r["split"] == "tuning"]                                                # scoring runs must not leak into the tables
    tools = {}                                                                                          # per-tool likelihoods
    for tool, (labels, *_rest) in TOOLS.items():                                                        # each tool
        counts = np.full((len(labels), len(MUST_FAULTS)), alpha)                                        # smoothing pseudo-counts
        for r in tuning:                                                                                # count tuning runs
            if r["tool"] == tool:                                                                       # of this tool
                counts[labels.index(r["label"]), MUST_FAULTS.index(r["fault_id"])] += 1                 # one more
        tools[tool] = {"labels": list(labels), "p": (counts / counts.sum(axis=0)).tolist()}             # P(label | fault)
    tcounts = np.full((len(TICKET_LABELS), len(MUST_FAULTS)), alpha)                                    # ticket labels
    for i in instances:                                                                                 # tuning instances only
        if i["split"] == "tuning":                                                                      # keep the split clean
            tcounts[TICKET_LABELS.index(i["ticket_label"]), MUST_FAULTS.index(i["fault_id"])] += 1      # one more
    runtime = {t: {f: median_seconds(tuning, t, f) for f in MUST_FAULTS} for t in TOOLS}                # x_run per tool and fault
    nruns = {t: {f: sum(1 for r in tuning if r["tool"] == t and r["fault_id"] == f) for f in MUST_FAULTS} for t in TOOLS}  # runs per cell
    return {"faults": list(MUST_FAULTS), "alpha": alpha, "alpha_cv": {str(alpha): 0.0}, "tools": tools,  # likelihoods
            "ticket": {"labels": list(TICKET_LABELS), "p": (tcounts / tcounts.sum(axis=0)).tolist()},   # complaint likelihood
            "runtime_median_s": runtime, "lines_median": {t: v[2] for t, v in TOOLS.items()},           # costs: seconds and output size
            "tokens_median": {t: v[3] for t, v in TOOLS.items()}, "bytes_median": {t: v[4] for t, v in TOOLS.items()},  # tokens and bytes
            "hops": {t: v[5] for t, v in TOOLS.items()}, "n_runs": nruns}                               # hops and sample sizes


def make_model(world: dict, reading: str = "R2", calibration: bool = True, **kw) -> CostModel:          # world, reading variant, calibration switch, extra options -> CostModel
    """A CostModel over the synthetic world with the real frozen constants."""
    return CostModel(CONSTANTS, world["tables"], world["calibration"] if calibration else None, reading=reading, **kw)  # build it


class ScriptedEnv:                                          # an Environment answering from scripts
    """An Environment that answers from scripts: fixed labels per tool, fixed repair outcomes. For logic tests of the runner."""

    def __init__(self, ticket: str, labels: dict[str, str], repairs: dict[str, dict], n_users: int = 1, tools: list[str] | None = None):  # ticket label, label per tool, repair outcomes, users, tools offered
        self.ticket, self.labels, self.repair_script, self._users = ticket, labels, repairs, n_users    # what it will say and do
        self._tools, self._t, self.calls = tools, 5.0, []                                               # tools offered, clock, log of calls
        self._last = (1.5, 0.0)                                                                         # (verify seconds, clean-up seconds) of the latest repair

    def tools(self) -> list[str] | None:                    # no arguments -> tool list, or None for all
        """Tools this environment offers (None means all)."""
        return self._tools                                  # as configured

    def ticket_label(self) -> str:                          # no arguments -> label
        """The scripted complaint."""
        return self.ticket                                  # as configured

    def ticket_output(self) -> str:                                                          # no arguments -> raw text
        """The scripted complaint's raw user-check text."""
        return TICKET_OUTPUT.get(self.ticket, f"scripted user check showing {self.ticket}")  # a realistic text per label

    def n_users(self) -> int:                               # no arguments -> count
        """The scripted number of affected users."""
        return self._users                                  # as configured

    def elapsed(self) -> float:                             # no arguments -> seconds
        """The scripted clock."""
        return self._t                                      # advanced by every call

    def advance(self, seconds: float) -> None:              # seconds -> the clock moves
        """Let time pass."""
        self._t += seconds                                  # clock moves

    def run_tool(self, tool: str) -> ToolResult:                                                 # tool name -> ToolResult
        """Return the scripted label for the tool after 2 s."""
        self.calls.append(("tool", tool))                                                        # remember the call
        self._t += 2.0                                                                           # every test takes 2 s here
        label = self.labels[tool]                                                                # scripted answer
        return ToolResult(tool, "h", f"{tool} {label}", 2.0, 3, 30, 0, 0, label, label != "ok")  # the record

    def repair(self, fault_id: str) -> RepairResult:                                                    # fault id -> RepairResult
        """Return the scripted outcome of the repair: dict with up, new_failures, cleanup."""
        self.calls.append(("repair", fault_id))                                                         # remember the call
        spec = self.repair_script.get(fault_id, {"up": False})                                          # default: the repair fails
        cleanup = float(spec.get("cleanup", 20.0)) if spec.get("new_failures") else 0.0                 # clean-up time if something broke
        self._last = (1.5, cleanup)                                                                     # verification 1.5 s
        self._t += 3.0 + 10.0 + 1.5 + cleanup                                                           # repair, wait, verification, clean-up
        return RepairResult("repair_" + fault_id, "h", 3.0, True, True, 10.0, bool(spec.get("up")), tuple(spec.get("new_failures", ())), ())  # record

    def last_repair_timing(self) -> tuple[float, float]:    # no arguments -> (verify seconds, clean-up seconds)
        """(verification seconds, clean-up seconds) of the latest repair."""
        return self._last                                   # as set by repair()


class FakeProvider:                                         # stand-in for the belief providers of arms C and D
    """A belief provider like arms C and D have: .belief(ticket_text, [(tool, command, raw output, label), ...], order_seed=None)."""

    def __init__(self, belief, tokens_in: int = 1200, tokens_out: int = 80, latency_s: float = 2.5):    # belief, tokens in, tokens out, latency
        self.belief_out, self.tokens, self.latency, self.calls = belief, (tokens_in, tokens_out), latency_s, []  # answer, tokens, seconds, log
        self.seeds, self.last_call = [], {}                                                             # order seeds received, record of the latest call

    def belief(self, ticket, history, order_seed=None):                                                 # ticket text, history, optional (incident seed, step) -> (belief, tokens in, tokens out, latency)
        """Record the call (and its order seed) and answer, leaving a last_call record like the real providers."""
        self.calls.append((ticket, list(history)))                                                      # remember the arguments
        self.seeds.append(order_seed)                                                                   # and the seed, if any
        order = tuple(range(len(MUST_FAULTS))) if order_seed is None else tuple(int(i) for i in np.random.default_rng(list(order_seed)).permutation(len(MUST_FAULTS)))  # a shuffle per seed
        self.last_call = {"order": order, "order_seed": order_seed, "tokens_in": self.tokens[0], "tokens_out": self.tokens[1],  # what the runner logs
                          "latency_s": self.latency, "api_calls": 1, "retried": False, "parse_failed": False, "sampling": "fake"}  # the rest of the record
        return self.belief_out, self.tokens[0], self.tokens[1], self.latency                            # belief, tokens in, tokens out, seconds
