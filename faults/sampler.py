"""Incident sampler: from (fault_id, seed) to one reproducible incident, and the E1 plan of instances."""

from __future__ import annotations                                   # type hints may name classes defined further down
import zlib                                                          # crc32: a hash of the fault name that is the same in every process
from dataclasses import dataclass                                    # plain record for one incident
import numpy as np                                                   # seeded random generator
from contracts import MUST_FAULTS                                    # the 9 fault ids, in their fixed order
from lab import PCS, PATH_LINKS                                      # intended design: the two user PCs and the links on each PC's path

SCORING_MIN = 1000                                                   # first scoring seed; tuning seeds are 0 .. 999 (DESIGN section 3.5)
HEALTHY_MIN = 2000                                                   # first healthy seed; healthy "incidents" break nothing
SEED_WINDOW = 1000                                                   # how many consecutive seeds bank_plan searches inside one split

SEVERITY = {                                                         # fault -> (parameter that carries the severity, allowed values, unit shown in the instance id)
    "dns_lookup_latency": ("delay_ms", ("500", "1000", "2000"), "ms"),  # added delay on every reply of the DNS server
    "netem_random_loss": ("loss_pct", ("10", "20", "30"), "pct"),    # share of frames the cable drops toward the PC
    "link_packet_corruption": ("corruption_percentage", ("10", "20", "30"), "pct"),  # share of frames with flipped bits
    "link_capacity_bottleneck": ("rate", ("200kbit", "400kbit", "800kbit"), ""),  # token-bucket rate, unit is inside the value
    "incast_traffic_network_limitation": ("delay_ms", ("100", "300"), "ms"),  # delay added on the load balancer's egress
}                                                                    # end of the severity table
LINK_FAULTS = ("netem_random_loss", "link_packet_corruption", "link_capacity_bottleneck")  # faults that sit on a path link
Combo = tuple[str, int, int]                                         # one way to draw an incident: (ticket PC, index of the location, index of the severity)
FACTOR_PAIRS = ((0, 1), (0, 2), (1, 2))                              # positions in a Combo taken two at a time: (PC, location), (PC, severity), (location, severity)


@dataclass(frozen=True)                                              # frozen: an incident description cannot change after it is drawn
class InstanceSpec:                                                  # the description of one incident, as returned by make_instance
    """One incident to inject: which fault, on which host, how severe, for which ticket PC."""

    fault_id: str                                                    # one of contracts.MUST_FAULTS, or "healthy"
    seed: int                                                        # tuning 0-999, scoring >= 1000, healthy >= 2000
    split: str                                                       # "tuning" | "scoring" | "healthy"
    ticket_pc: str                                                   # PC whose user check is the ticket: "pc_1_1_1_1" | "pc_2_1_1_1"
    host: str                                                        # container the fault goes on ("" for healthy)
    intf: str                                                        # interface of a link fault, else ""
    params: dict[str, str]                                           # NIKA --set values, or {"loss_pct": "20"} for our own loss fault

    @property                                                        # read like a field: spec.instance_id
    def instance_id(self) -> str:                                    # build the id from the fields of the record
        """Stable name of this incident: DATA.md format plus the seed, so every instance is unique."""
        if self.fault_id == "healthy":                               # nothing is broken: the number is all that tells two apart
            return f"healthy__{self.seed}"                           # healthy__2000, healthy__2001, ...: like every id, it ends with the seed
        place = f"{self.host}-{self.intf}"                           # <host>-<intf>; the interface part stays empty for non-link faults
        return f"{self.fault_id}__{self.ticket_pc}__{place}__{self.severity_token}__{self.seed}"  # DATA.md plus __<seed>

    @property                                                        # read like a field: spec.severity_token
    def severity_token(self) -> str:                                 # turn the injected severity into the short text used in ids
        """Severity as written in the instance id, e.g. "1000ms", "20pct", "400kbit"; "none" when the fault has none."""
        if self.fault_id not in SEVERITY:                            # dns_service_down, host_incorrect_dns, ospf..., host_incorrect_gateway
            return "none"                                            # these faults have a single severity
        name, _, unit = SEVERITY[self.fault_id]                      # which parameter holds it and its unit
        return self.params[name] + unit                              # the value as injected, plus its unit


def _split_of(fault_id: str, seed: int) -> str:                      # map a seed to its split and validate it
    """Which split a seed belongs to; refuses seeds that do not fit the fault."""
    if seed < 0:                                                     # negative seeds are never valid
        raise ValueError(f"seed must be >= 0, got {seed}")           # fail loudly
    if fault_id == "healthy":                                        # healthy instances have their own range
        if seed < HEALTHY_MIN:                                       # a healthy seed below 2000 would collide with tuning or scoring
            raise ValueError(f"healthy seeds start at {HEALTHY_MIN}, got {seed}")  # fail loudly
        return "healthy"                                             # the third split
    return "tuning" if seed < SCORING_MIN else "scoring"             # tuning seeds 0-999, scoring seeds from 1000


def _locations(fault_id: str, pc: str) -> list[tuple[str, str]]:     # list the places a fault may go
    """Every (host, interface) a fault of this kind may go on when `pc` is the ticket PC (DESIGN section 3.4)."""
    if fault_id in ("dns_service_down", "dns_lookup_latency"):       # DNS faults sit on the resolver
        return [("dns_server", "")]                                  # one place
    if fault_id in ("host_incorrect_dns", "host_incorrect_gateway"):  # host faults sit on the user's PC
        return [(pc, "")]                                            # one place: the ticket PC itself
    if fault_id in LINK_FAULTS:                                      # link faults sit on a router-to-router link of the PC's path
        return list(PATH_LINKS[pc][1:])                              # the last two links: none of them touches a distribution router
    if fault_id == "ospf_neighbor_missing":                          # the OSPF fault sits on a router of the PC's path
        return [(PCS[pc]["dist"], ""), (PCS[pc]["core"], "")]        # its distribution router or its core router
    if fault_id == "incast_traffic_network_limitation":              # the incast fault sits on the service front
        return [("load_balancer", "")]                               # one place
    return [("", "")]                                                # healthy: nowhere


def _values(fault_id: str) -> tuple[str, ...]:                       # list the severity levels of a fault
    """Severity values of a fault, in the order of the DESIGN table; one empty value when it has none."""
    return SEVERITY[fault_id][1] if fault_id in SEVERITY else ("",)  # faults without severity get a single dummy level


def _combos(fault_id: str) -> list[Combo]:                           # list every incident a fault can be
    """Every incident the sampler can draw for this fault, in a fixed order (PC, then location, then severity)."""
    return [(pc, loc, sev)                                           # one combination
            for pc in PCS                                            # either user PC
            for loc in range(len(_locations(fault_id, pc)))          # each place the fault may go for that PC
            for sev in range(len(_values(fault_id)))]                # each severity level


def _params(fault_id: str, host: str, intf: str, value: str) -> dict[str, str]:  # build the injection parameters
    """The --set values NIKA gets for this fault (or the loss helper's value for our own fault)."""
    if fault_id == "healthy":                                        # nothing to inject
        return {}                                                    # no parameters
    if fault_id == "netem_random_loss":                              # our own fault: host and interface go to the helper as arguments
        return {"loss_pct": value}                                   # only the loss percentage is a parameter
    params = {"host_name": host}                                     # every NIKA fault needs the host
    if intf:                                                         # link faults name the interface too
        params["intf_name"] = intf                                   # NIKA's key for the interface
    if fault_id in SEVERITY:                                         # faults with a severity carry it under NIKA's key
        params[SEVERITY[fault_id][0]] = value                        # e.g. delay_ms=1000
    return params                                                    # ready for lab.inject(fault_id, **params)


def _draw(fault_id: str, seed: int) -> Combo:                        # pick the combination a seed stands for
    """The combination a seed selects: one uniform draw from numpy's seeded generator."""
    combos = _combos(fault_id)                                       # every possible incident of this fault
    rng = np.random.default_rng([zlib.crc32(fault_id.encode()), seed])  # stream fixed by fault name and seed
    return combos[int(rng.integers(len(combos)))]                    # uniform over combinations = uniform over each factor


def _spec_of(fault_id: str, seed: int, combo: Combo) -> InstanceSpec:  # expand a combination into a full record
    """Turn a combination into the full incident description."""
    pc, loc, sev = combo                                             # ticket PC and the two indices
    host, intf = _locations(fault_id, pc)[loc]                       # where the fault goes for this PC
    params = _params(fault_id, host, intf, _values(fault_id)[sev])   # injection parameters
    return InstanceSpec(fault_id, seed, _split_of(fault_id, seed), pc, host, intf, params)  # the record


def make_instance(fault_id: str, seed: int) -> InstanceSpec:         # public entry point: seed in, incident out
    """Draw the incident of (fault_id, seed): the same pair always gives the same incident."""
    if fault_id != "healthy" and fault_id not in MUST_FAULTS:        # only the 9 Must faults (and healthy) exist
        raise ValueError(f"unknown fault_id {fault_id!r}")           # fail loudly
    _split_of(fault_id, seed)                                        # refuse seeds outside the fault's ranges before drawing
    return _spec_of(fault_id, seed, _draw(fault_id, seed))           # draw, then describe


def _level_use(combo: Combo, chosen: list[Combo]) -> int:            # count how many levels of a combination are already taken
    """How often the single levels of `combo` (PC, location, severity) already occur among the chosen combinations."""
    return sum(a == b for other in chosen for a, b in zip(combo, other))  # one point per factor level shared


def _pair_use(combo: Combo, chosen: list[Combo]) -> int:             # count how many level pairs of a combination are already taken
    """How often pairs of levels of `combo` already occur together, so that a PC is not always tied to one link."""
    return sum(combo[i] == other[i] and combo[j] == other[j]         # one point per pair of factors that both match
               for other in chosen for i, j in FACTOR_PAIRS)         # every chosen combination, every pair of factors


def _pick_balanced(combos: list[Combo], n: int, earlier: list[Combo]) -> list[Combo]:  # greedy balanced choice
    """Choose n combinations, spreading PCs, locations and severities as evenly as the sets allow."""
    picked: list[Combo] = []                                         # combinations chosen for this split so far

    def cost(c: Combo) -> tuple[int, int, int, int, int, int]:       # smaller tuple = better candidate, compared left to right
        both = earlier + picked                                      # everything chosen so far for this fault, in both splits
        return (                                                     # the criteria, strongest first
            both.count(c),                                           # 1. never repeat a combination while an unused one is left
            _level_use(c, picked),                                   # 2. use levels that this split has used least
            _level_use(c, both),                                     # 3. then levels that both splits have used least
            _pair_use(c, picked),                                    # 4. then level pairs that this split has used least
            _pair_use(c, both),                                      # 5. then level pairs that both splits have used least
            combos.index(c))                                         # 6. ties are settled by the fixed order of the combinations

    for _ in range(n):                                               # one pick per instance wanted
        picked.append(min(combos, key=cost))                         # take the best candidate; cost reads `picked` as it grows
    return picked                                                    # n combinations for this split


def _first_seed(fault_id: str, combo: Combo, start: int, used: set[int]) -> int:  # search a seed for a combination
    """Smallest seed from `start` on that draws `combo` and is not used yet."""
    for seed in range(start, start + SEED_WINDOW):                   # the split's own seed window
        if seed not in used and _draw(fault_id, seed) == combo:      # this seed gives exactly the wanted incident
            return seed                                              # first one wins, so plans stay small and readable
    raise RuntimeError(f"no seed in {start}..{start + SEED_WINDOW - 1} draws {combo} for {fault_id}")  # cannot happen in practice


def _plan_one(fault_id: str, windows: list[tuple[int, int]]) -> list[InstanceSpec]:  # plan one fault
    """Instances of one fault: for each (first seed, count) a balanced set, scoring avoiding the tuning picks."""
    combos = _combos(fault_id)                                       # everything this fault can be
    chosen: list[Combo] = []                                         # combinations used in earlier splits of this fault
    plan: list[InstanceSpec] = []                                    # result, in E1 order
    for start, n in windows:                                         # one window per split
        picked = _pick_balanced(combos, n, chosen)                   # which incidents this split gets
        used: set[int] = set()                                       # seeds already given out inside this window
        for combo in picked:                                         # in the order they were picked
            seed = _first_seed(fault_id, combo, start, used)         # a seed that draws this incident
            used.add(seed)                                           # never hand out one seed twice
            plan.append(_spec_of(fault_id, seed, combo))             # the finished description
        chosen += picked                                             # later splits avoid these combinations when they can
    return plan                                                      # tuning first, then scoring (or the healthy window)


def bank_plan(n_tuning: int = 3, n_scoring: int = 3, n_healthy: int = 6) -> list[InstanceSpec]:  # public entry point for E1
    """E1 order: fault by fault (tuning then scoring instances), then the healthy instances."""
    plan: list[InstanceSpec] = []                                    # result
    for fault_id in MUST_FAULTS:                                     # contracts order
        plan += _plan_one(fault_id, [(0, n_tuning), (SCORING_MIN, n_scoring)])  # tuning seeds from 0, scoring from 1000
    plan += _plan_one("healthy", [(HEALTHY_MIN, n_healthy)])         # healthy seeds from 2000, last
    return plan                                                      # 9 x (3 + 3) + 6 = 60 instances with the defaults
