"""Cost model in seconds (DESIGN section 6): reading effort, test and repair cost, agent cost, repair threshold tau."""

from __future__ import annotations                           # type hints may name classes defined further down
import json                                                  # constants, tables and calibration are JSON files
import logging                                               # a WARNING says when a table entry is missing and a stand-in is used
import math                                                  # log2 of the number of labels
from pathlib import Path                                     # file-system paths
import numpy as np                                           # fault-indexed vectors
from contracts import MUST_FAULTS, RepairResult, ToolResult  # the fixed fault order and the records the costs are charged on

log = logging.getLogger("cost.model")                                # warnings go through logging so callers and tests can see them
DEFAULT_CONSTANTS = Path(__file__).with_name("constants_v1.1.json")  # the frozen constants in force: reading effort from published reference values only


# ---- pure formulas -----------------------------------------------------------------------------------
def load_json(path: str | Path) -> dict:                    # file path -> parsed JSON
    """Read one JSON file."""
    with open(path, encoding="utf-8") as f:                 # open as UTF-8 text
        return json.load(f)                                 # parse it


def reading_r2(a: float, b_vs: float, b_hh: float, lines: float, n_labels: int) -> float:  # constants, output lines, label count -> seconds
    """R2 in seconds: start-up + scanning time per line + decision time per bit of choice (DESIGN 6.3)."""
    return a + b_vs * lines + b_hh * math.log2(max(n_labels, 1))                           # one label means zero bits of choice


def reading_r3(t_tok: float, tokens: float) -> float:       # seconds per token, token count -> seconds
    """R3 in seconds: seconds per token times the output's token count (DESIGN 6.3)."""
    return t_tok * tokens                                   # linear in the length of the output


def lambda_u(c_nom_bps: float) -> float:                    # nominal capacity in bit/s -> seconds per byte-hop
    """Seconds of link time one byte costs on one hop: 8 bits over the nominal capacity (DESIGN 6.4)."""
    return 8.0 / c_nom_bps                                  # lambda_U = 8 / C_nom


def tau_from_costs(c_ref: float, c_wrong: float, lo: float, hi: float) -> float:  # c_ref, c_wrong, lower and upper bound -> threshold
    """tau = clip(1 - c_ref / c_wrong, lo, hi): the dearer a wrong repair, the surer the agent must be (DESIGN 6.6)."""
    return float(min(max(1.0 - c_ref / c_wrong, lo), hi))                         # clip into the allowed band


def smoothed_rate(fails: float, n: float, alpha: float) -> float:  # failures, rows, pseudo-counts -> failure rate
    """Failure rate with alpha pseudo-counts on each outcome; 0.5 when there is no data and no smoothing."""
    if n + 2.0 * alpha <= 0.0:                                     # no rows and no pseudo-counts: nothing is known
        return 0.5                                                 # the uninformative rate
    return (fails + alpha) / (n + 2.0 * alpha)                     # (fails + a) / (n + 2a)


def t_tok_from_price(usd_per_mtok_in: float, rho_h_usd_per_h: float) -> float:  # input price per million tokens, operator rate -> seconds per token
    """Seconds one token costs to read: the reference model's input price per token over the operator's hourly rate, as for the agent's own cost (D7)."""
    return usd_per_mtok_in / 1e6 / rho_h_usd_per_h * 3600.0                     # USD per token -> operator hours -> seconds



def resolve_constants(raw: dict, overrides: dict | None) -> tuple[dict, dict]:                          # constants file, overrides -> (values, provenance)
    """Value of every constant and where it came from: 'override' (a sensitivity run), 'reference' (published or reference-model value) or 'frozen' (design or assumed)."""
    if "reading_reference" not in raw:                                                                  # a v1.0 file: its reading constants were fallback/fitted pairs, which this model no longer reads
        raise ValueError("constants file has no reading_reference block: reading effort uses published reference values since v1.1 (cost/constants_v1.1.json)")  # say so
    values, source = {}, {}                                                                             # name -> value, name -> provenance
    pending = dict(overrides or {})                                                                     # overrides not yet applied
    price = float(pending.pop("reading_usd_per_mtok_in", raw["reading_reference"]["usd_per_mtok_in"]))  # input price of the reference model, sweepable
    price_swept = "reading_usd_per_mtok_in" in (overrides or {})                                        # did a sensitivity run replace the price?
    for name, entry in raw["constants"].items():                                                        # every constant of the frozen file
        if name in pending:                                                                             # a sensitivity run replaces this one
            values[name], source[name] = pending.pop(name), "override"                                  # the replacement
        elif "value" in entry:                                                                          # a plain constant
            values[name], source[name] = entry["value"], entry.get("provenance", "frozen")              # as written; 'reference' for the published reading constants
        elif name == "t_tok":                                                                           # derived below, once rho_h is known
            values[name], source[name] = None, "reference"                                              # placeholder
        else:                                                                                           # every other constant must carry a value
            raise ValueError(f"constant {name} has no value in the constants file")                     # fail loudly
    if pending:                                                                                         # an override named a constant that does not exist
        raise KeyError(f"unknown constants in overrides: {sorted(pending)}")                            # fail loudly
    if values["t_tok"] is None:                                                                         # price rule: reference input price per token over the operator rate
        values["t_tok"] = t_tok_from_price(price, float(values["rho_h_usd_per_h"]))                     # seconds per token
        source["t_tok"] = "override" if price_swept else "reference"                                    # a swept price is an override
    return values, source                                                                               # resolved values and provenance



def runtime_vector(entry: dict, faults: tuple[str, ...], tool: str) -> np.ndarray:                      # one tool's per-fault medians, fault order, tool name -> seconds per fault
    """Median seconds of one tool under each fault, in fault order; a fault without runs gets the tool's median."""
    got = [entry.get(f) for f in faults]                                                                # None where the bank has no run of this tool under that fault
    have = [v for v in got if v is not None]                                                            # the measured entries
    if not have:                                                                                        # the tool was never measured
        raise ValueError(f"tables have no runtime median for tool {tool} under any fault")              # fail loudly
    if len(have) < len(got):                                                                            # some faults are missing
        log.warning("WARNING: tool %s has no runtime median under %d fault(s); using its median over the others", tool, len(got) - len(have))  # say so
    fill = float(np.median(have))                                                                       # stand-in for the gaps
    return np.array([fill if v is None else float(v) for v in got], dtype=float)                        # one entry per fault


def likelihood_matrix(entry: dict, name: str, n_faults: int) -> np.ndarray:                             # table entry, its name, number of faults -> array (labels, faults)
    """Likelihood table P(label | fault) as an array of shape (labels, faults); each fault column must sum to 1."""
    L = np.array(entry["p"], dtype=float)                                                               # rows = labels, columns = faults
    if L.ndim != 2 or L.shape != (len(entry["labels"]), n_faults):                                      # shape does not match labels x faults
        raise ValueError(f"likelihood of {name} has shape {L.shape}, expected ({len(entry['labels'])}, {n_faults})")  # name it
    if not np.allclose(L.sum(axis=0), 1.0, atol=1e-6):                                                  # a column is not a distribution over labels
        raise ValueError(f"likelihood of {name}: each fault column must sum to 1")                      # fail loudly
    return L                                                                                            # ready for Bayes updates


class CostModel:                                            # all costs of the design, in seconds
    """Every cost of DESIGN section 6 in seconds, built from frozen constants, measured tables and a calibration."""

    def __init__(self, constants_path, tables_path, calibration_path=None, reading: str = "R2",         # constants file (None: constants_v1.1.json), tables, calibration, reading variant
                 use_effort_units: bool = False, *, overrides: dict | None = None,                      # effort-unit planning, then the keyword-only options
                 charge_effort_units: bool = False):                                                    # sweep overrides and effort-unit charging
        if reading not in ("R2", "R3"):                                                                 # the two reading-effort variants of D2
            raise ValueError(f"reading must be 'R2' or 'R3', got {reading!r}")                          # fail loudly
        raw, tables = load_json(constants_path or DEFAULT_CONSTANTS), load_json(tables_path)            # frozen constants and measured tables
        self.reading, self.use_effort_units, self.charge_effort_units = reading, use_effort_units, charge_effort_units  # variant flags
        self.constants, self.sources = resolve_constants(raw, overrides)                                # values in use and where each came from
        c = self.constants                                                                              # shorthand for the resolved values
        self.k_max, self.j_max, self.eig_min_bits = int(c["K_max"]), int(c["J_max"]), float(c["eig_min_bits"])  # loop limits (7.1)
        self.t_h_s, self.omega = float(c["T_h_s"]), float(c["omega"])                                   # escalation handling time and outage weight (6.5)
        self.tau_lo, self.tau_hi = (float(x) for x in c["tau_bounds"])                                  # clip band of the tau schedule (6.6)
        self.lambda_u = lambda_u(float(c["C_nom_bps"]))                                                 # seconds per byte-hop (6.4)
        if tuple(tables["faults"]) != tuple(MUST_FAULTS):                                               # belief vectors are indexed by this order
            raise ValueError("tables_v1.json faults differ from contracts.MUST_FAULTS (same names, same order required)")  # fail loudly
        self.faults = tuple(MUST_FAULTS)                                                                # hypothesis order of every belief vector
        self.tools = tuple(tables["tools"])                                                             # tool order of the tables
        n = len(self.faults)                                                                            # number of hypotheses
        self._labels = {t: tuple(tables["tools"][t]["labels"]) for t in self.tools}                     # label set of each tool
        self._L = {t: likelihood_matrix(tables["tools"][t], t, n) for t in self.tools}                  # P(label | fault) per tool
        self.ticket_labels = tuple(tables["ticket"]["labels"])                                          # label set of the ticket (observation 0)
        self.ticket_likelihood = likelihood_matrix(tables["ticket"], "ticket", n)                       # P(ticket label | fault)
        self._runtime = {t: runtime_vector(tables["runtime_median_s"].get(t, {}), self.faults, t) for t in self.tools}  # x_run(t | f)
        self._reading = {t: self._reading_of(t, tables) for t in self.tools}                            # R(t), a fixed attribute of each tool
        self._traffic = {t: self.traffic_cost(tables["bytes_median"].get(t) or 0, tables["hops"].get(t) or 0) for t in self.tools}  # priced traffic
        self._rate = {t: self._sending_rate(t, tables) for t in self.tools}                             # average sending rate in bit/s
        cap_bps = float(c["cap_fraction"]) * float(c["C_nom_bps"])                                      # the traffic cap in bit/s (6.4)
        self._allowed = {t: self._rate[t] <= cap_bps for t in self.tools}                               # tools under the cap stay candidates
        self._units = self._effort_units(raw) if use_effort_units or charge_effort_units else {}        # work-plan units, if asked for
        self._providers = raw.get("providers", {})                                                      # token price lists by provider
        self._verify_reading = self._verify_reading_of(raw["verify_check"])                             # R of the verification check
        self._cal = load_json(calibration_path) if calibration_path else None                           # repair-matrix calibration, if given
        uniform = np.full(n, 1.0 / n)                                                                   # the prior belief
        costs = [self._measured_cost(t, uniform) for t in self.tools if self._allowed[t]]               # measured cost of each candidate test
        self.c_ref = float(np.median(costs)) if costs else float("nan")                                 # c_ref = median test cost (6.6)
        tags = [raw["version"], reading]                                                                # label parts
        if use_effort_units or charge_effort_units:                                                     # tests priced in work-plan units
            tags.append("units")                                                                        # say so in the label
        if any(self.sources[k] == "override" for k in self.constants):                                  # a sensitivity override is active
            tags.append("sweep")                                                                        # say so in the label
        self.label = "-".join(tags)                                                                     # e.g. "v1.1-R2", recorded in every IncidentResult row

    # ---- construction helpers -------------------------------------------------------------------------
    def _reading_of(self, tool: str, tables: dict) -> float:                                            # tool name, tables -> R(t) in seconds
        """R(t) in seconds from the tool's median output size and the published reference constants."""
        c = self.constants                                                                              # resolved constants
        if self.reading == "R2":                                                                        # lines and number of labels
            value = reading_r2(c["a"], c["b_vs"], c["b_hh"], tables["lines_median"].get(tool) or 0, len(self._labels[tool]))  # R2
        else:                                                                                           # tokens
            value = reading_r3(c["t_tok"], tables["tokens_median"].get(tool) or 0)                      # R3
        return float(value)                                                                             # seconds

    def _verify_reading_of(self, check: dict) -> float:                                         # verify_check block -> R(verify) in seconds
        """Reading effort of the verification check (the user check), by the variant in use."""
        c = self.constants                                                                      # resolved constants
        if self.reading == "R2":                                                                # lines and labels of the user-check output
            return reading_r2(c["a"], c["b_vs"], c["b_hh"], check["lines"], check["n_labels"])  # R2
        return reading_r3(c["t_tok"], check["tokens"])                                          # R3

    def _sending_rate(self, tool: str, tables: dict) -> float:     # tool name, tables -> average bit/s
        """Average sending rate of a tool in bit/s: bytes sent over its typical running time."""
        bits = 8.0 * float(tables["bytes_median"].get(tool) or 0)  # bits the test puts on the network
        run = float(np.median(self._runtime[tool]))                # typical wall-clock seconds over the faults
        if bits <= 0.0:                                            # local inspections send nothing
            return 0.0                                             # far below any cap
        return bits / run if run > 0.0 else math.inf               # an instantaneous sender has an unbounded rate

    def _effort_units(self, raw: dict) -> dict:                                        # raw constants -> work-plan units per tool
        """Work-plan units of every tool in the tables; refuse a tool the map does not cover."""
        table = {t: float(v["units"]) for t, v in raw["effort_units"]["map"].items()}  # tool -> units
        missing = [t for t in self.tools if t not in table]                            # tools with no assigned units
        if missing:                                                                    # the sensitivity run cannot price them
            raise ValueError(f"effort_units map has no entry for tools {missing}")     # name them
        return table                                                                   # tool -> units

    def _measured_cost(self, tool: str, belief: np.ndarray) -> float:                                   # tool name, belief -> measured test cost in seconds
        """c(t | b) = expected running time + reading effort + priced traffic (DESIGN 6.2), in seconds."""
        return float(self._runtime[tool] @ np.asarray(belief, dtype=float)) + self._reading[tool] + self._traffic[tool]  # three terms

    def _calibration(self, table: str, fault_id: str) -> float:                                         # table name, fault id -> one calibrated number
        """One calibrated number for the repair of fault_id; fail loudly when absent."""
        if self._cal is None:                                                                           # built without results/calibration_v1.json
            raise RuntimeError("this CostModel was built without a calibration file (run cost.calibrate first)")  # say so
        value = self._cal[table].get(fault_id)                                                          # None when the matrix had no usable rows
        if value is None:                                                                               # no evidence for this repair
            raise KeyError(f"calibration has no {table} for the repair of {fault_id} (not enough repair-matrix rows)")  # say so
        return float(value)                                                                             # seconds

    @property                                               # read like an attribute
    def calibration(self) -> dict | None:                   # no arguments -> calibration dict or None
        """The calibration dict (results/calibration_v1.json) or None when the model was built without one."""
        return self._cal                                    # as loaded

    # ---- tests ----------------------------------------------------------------------------------------
    def labels(self, tool: str) -> tuple[str, ...]:         # tool name -> its labels, ok first
        """The labels a tool can print, 'ok' first."""
        return self._labels[tool]                           # from the tables

    def likelihood(self, tool: str) -> np.ndarray:          # tool name -> array (labels, faults)
        """L_t[o, f] = P(label o | fault f) for one tool."""
        return self._L[tool]                                # shape (labels, faults)

    def reading_effort(self, tool: str) -> float:           # tool name -> R(t) in seconds
        """R(t) in seconds, R2 or R3 according to the variant chosen at construction."""
        return self._reading[tool]                          # precomputed

    def traffic_cost(self, bytes_sent: float, hops: float) -> float:  # bytes sent, router hops -> seconds of link time
        """Priced traffic lambda_U * U(t), with U = bytes sent x router hops crossed (DESIGN 6.4)."""
        return self.lambda_u * float(bytes_sent) * float(hops)        # seconds of link time

    def allowed(self, tool: str) -> bool:                   # tool name -> True if the tool is under the traffic cap
        """False when the tool's average sending rate exceeds the traffic cap (it leaves the candidate set)."""
        return self._allowed[tool]                          # decided at construction from the tables

    def sending_rate_bps(self, tool: str) -> float:         # tool name -> average bit/s
        """Average sending rate of a tool in bit/s (bytes sent over typical running time)."""
        return self._rate[tool]                             # computed at construction

    def expected_test_cost(self, tool: str, belief) -> float:  # tool name, belief -> cost used for choosing
        """c(t | b) for choosing: expected running time under belief b + reading effort + priced traffic."""
        if self.use_effort_units:                              # sensitivity run: the agent believes the work plan's costs
            return self._units[tool]                           # 1 to 5, whatever the belief
        return self._measured_cost(tool, belief)               # DESIGN 6.2

    def charged_test_cost(self, result: ToolResult) -> float:                                           # ToolResult -> cost charged to the incident
        """Realised cost of a test that ran: its measured seconds + reading effort + priced traffic."""
        if self.charge_effort_units:                                                                    # sensitivity run scored in units too
            return self._units[result.tool]                                                             # 1 to 5
        return result.seconds + self._reading[result.tool] + self.traffic_cost(result.bytes_sent, result.hops)  # realised terms

    # ---- repairs, agent, escalation -------------------------------------------------------------------
    def repair_cost_parts(self, result: RepairResult, verify_seconds: float) -> tuple[float, float]:  # RepairResult, verify seconds -> (repair part, verify part)
        """(repair part, verify part): x_run(r) + T_settle(r), and c(verify). Repairs send no counted traffic, so U(r) = 0."""
        repair_part = result.seconds + result.settle_seconds                                          # the repair itself and the wait before checking
        verify_part = verify_seconds + self._verify_reading                                           # running the user check and reading its answer
        return repair_part, verify_part                                                               # their sum is c_rep(r)

    def charged_repair_cost(self, result: RepairResult, verify_seconds: float) -> float:  # RepairResult, verify seconds -> c_rep(r)
        """c_rep(r) = repair seconds + settling wait + c(verify) (DESIGN 6.5); damage is charged separately."""
        return sum(self.repair_cost_parts(result, verify_seconds))                        # repair part + verify part

    def agent_cost(self, tokens_in: int, tokens_out: int, cpu_s: float, provider: str) -> float:        # tokens in, tokens out, CPU seconds, provider -> seconds
        """The agent's own cost in seconds: CPU time for Bayesian arms, tokens at a dated price for model arms."""
        if provider in ("none", "", None):                                                              # Bayesian arms (A, B, E, Ex*)
            return float(cpu_s)                                                                         # measured CPU time
        prices = self._providers.get(provider)                                                          # price list of this provider
        if prices is None:                                                                              # unknown provider name
            raise KeyError(f"unknown provider {provider!r}; known: {sorted(self._providers)}")          # name the choices
        p_in, p_out = prices.get("usd_per_mtok_in"), prices.get("usd_per_mtok_out")                     # USD per million tokens
        if p_in is None or p_out is None:                                                               # the dated price list was never filled in
            raise ValueError(f"no price for provider {provider!r} in the constants file; fill the dated price list (never guessed)")  # say so
        usd = (tokens_in * float(p_in) + tokens_out * float(p_out)) / 1e6                               # the token bill in USD
        return usd / float(self.constants["rho_h_usd_per_h"]) * 3600.0                                  # operator hours -> seconds (D1)

    # ---- repair threshold -----------------------------------------------------------------------------
    def tau(self, fault_id: str, spec: str) -> float:                                                   # fault id, 'schedule' or a number -> threshold
        """Repair threshold for the repair of fault_id: a fixed number ('0.9') or 'schedule' (DESIGN 6.6)."""
        if spec == "schedule":                                                                          # cost-dependent threshold
            return tau_from_costs(self.c_ref, self._calibration("c_wrong_s", fault_id), self.tau_lo, self.tau_hi)  # clipped
        value = float(spec)                                                                             # fixed threshold; ValueError for text that is not a number
        if not 0.0 < value <= 1.0:                                                                      # a probability threshold
            raise ValueError(f"tau must be in (0, 1], got {spec!r}")                                    # fail loudly
        return value                                                                                    # the same for every repair

    # ---- calibration lookups --------------------------------------------------------------------------
    def t_settle(self, fault_id: str) -> float:             # fault id -> seconds
        """Settling wait T_settle(r) of the repair of fault_id, seconds (95th percentile of the matrix)."""
        return self._calibration("t_settle_s", fault_id)    # from the calibration

    def c_dmg(self, fault_id: str) -> float:                # fault id -> seconds
        """Mean clean-up seconds when the repair of fault_id broke something else."""
        return self._calibration("c_dmg_s", fault_id)       # from the calibration

    @property                                                                                           # read like an attribute
    def verify_seconds_median(self) -> float:                                                           # no arguments -> seconds
        """Median seconds of one verification check in the repair matrix."""
        if self._cal is None:                                                                           # no calibration loaded
            raise RuntimeError("this CostModel was built without a calibration file (run cost.calibrate first)")  # say so
        return float(self._cal["verify_seconds_median"])                                                # from the calibration

    def verify_fail_vector(self, fault_id: str) -> np.ndarray:                                          # fault id of the repair -> P(verification fails | true fault) per fault
        """P(verification fails | true fault f, repair of fault_id applied) for every f, with smoothing (DESIGN 7.1)."""
        if self._cal is None:                                                                           # no calibration loaded
            raise RuntimeError("this CostModel was built without a calibration file (run cost.calibrate first)")  # say so
        counts = self._cal["verify_fail_counts"]                                                        # counts[f][r] = [fails, rows]
        alpha = float(self.constants["verify_fail_smoothing"])                                          # pseudo-counts per outcome
        pairs = [counts.get(f, {}).get(fault_id, [0, 0]) for f in self.faults]                          # (fails, rows) per true fault
        return np.array([smoothed_rate(fails, n, alpha) for fails, n in pairs], dtype=float)            # one rate per fault
