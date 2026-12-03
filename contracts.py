"""Records passed between the streams. Version 1.0, frozen with docs/DESIGN.md on 2026-10-14."""

from __future__ import annotations                      # lets a type hint name a class defined further down
from dataclasses import dataclass                       # plain records: named fields, no logic

MUST_FAULTS = (                                         # the 9 Must faults, in a fixed order (index = position in belief vectors)
    "dns_service_down",                                 # named killed on dns_server
    "host_incorrect_dns",                               # ticket PC points at a resolver that does not exist
    "dns_lookup_latency",                               # dns_server answers, but late
    "netem_random_loss",                                # our own fault: random loss on a path link
    "link_packet_corruption",                           # bits flipped on a path link
    "ospf_neighbor_missing",                            # a path router stops forming OSPF adjacencies
    "host_incorrect_gateway",                           # ticket PC sends off-subnet traffic to a gateway that does not exist
    "link_capacity_bottleneck",                         # a path link capped by a token bucket
    "incast_traffic_network_limitation",                # many senders flood the load balancer, which is also rate-limited
)


@dataclass(frozen=True)                                 # frozen: a record cannot change after it is written
class GroundTruth:                                      # faults/ inject() returns this: the fault we really broke
    fault_id: str                                       # one of MUST_FAULTS
    host: str                                           # container the fault went on, e.g. "dns_server"
    intf: str                                           # interface for link faults ("" when not a link fault)
    params: dict[str, str]                              # the --set key=value settings passed to NIKA (or to our loss helper)
    ticket_pc: str                                      # the PC whose user reports the problem
    instance_id: str                                    # stable name of (fault, location, severity), shared by all replays of it
    seed: int                                           # random seed the incident was drawn from (tuning < 1000 <= scoring)
    session_id: str                                     # NIKA session the incident ran in
    injected_at: float                                  # Unix time of the injection, in seconds


@dataclass(frozen=True)                                 # one diagnostic test, as tools/ run_tool() returns it
class ToolResult:
    tool: str                                           # tool name from the frozen catalogue, e.g. "dig_name"
    host: str                                           # vantage host(s) the tool ran on, comma-separated when several
    output: str                                         # raw text the tool printed (all hosts, concatenated with headers)
    seconds: float                                      # wall-clock runtime around docker exec, all hosts included (D1)
    lines: int                                          # output line count, input to reading effort R2 (D2)
    tokens: int                                         # output token count under cl100k_base, input to reading effort R3 (D2)
    bytes_sent: int                                     # traffic the test put on the network (tx_bytes delta), priced as user impact (D3)
    hops: int                                           # router hops that traffic crossed (0 for local inspections)
    label: str                                          # outcome label from the tool's fixed set, e.g. "ok", "timeout", "loss"
    abnormal: bool                                      # label != "ok"; kept for readers that only need yes or no


@dataclass(frozen=True)                                 # one repair attempt, as repair/ repair() returns it
class RepairResult:
    action: str                                         # repair applied, named after the fault it targets, e.g. "repair_dns_service_down"
    host: str                                           # host(s) the repair changed, comma-separated
    seconds: float                                      # wall-clock time of the repair itself, localisation step included
    command_ok: bool                                    # the commands ran without error; this alone does not mean fixed
    changed: bool                                       # False when the repair found nothing to change (a no-op)
    settle_seconds: float                               # waiting time before verification
    service_up: bool                                    # verify() after the settling wait: dig answers and curl returns 200
    new_failures: tuple[str, ...]                       # probe items healthy before the repair and broken after; empty when none
    undo: tuple[tuple[str, str], ...]                   # (host, command) pairs that roll this repair back if verification fails


@dataclass(frozen=True)                                 # one decision step of one incident: one line of results/raw/steps/*.jsonl
class StepRecord:
    incident_id: str                                    # same id as the IncidentResult row
    arm: str                                            # "A", "B", "C", "D", "E", "Ex0.5", "Ex2", "Ex3"
    step: int                                           # 0 = ticket, then 1, 2, ... in order
    kind: str                                           # "ticket", "test", "repair", "verify", "rollback", "escalate"
    name: str                                           # tool or repair name ("" for escalate)
    label: str                                          # outcome label of a test, "pass"/"fail" for verify, "" otherwise
    belief: tuple[float, ...]                           # belief the agent acted on, over MUST_FAULTS, before this step
    eig_bits: float                                     # expected information gain of the chosen test (0 when not a test)
    cost_s: float                                       # cost of this step in seconds, as charged to the incident
    runner_up: str                                      # second-best test by gain per cost ("" when not a test)
    ratio_best: float                                   # gain per second of the chosen test
    ratio_runner_up: float                              # gain per second of the runner-up (for the decision-fragility analysis)
    elapsed_s: float                                    # wall-clock (live) or replayed time since injection


@dataclass(frozen=True)                                 # one finished incident: one row of results/incidents_*.csv
class IncidentResult:
    # --- identity: which incident, which agent, under which settings
    incident_id: str                                    # unique per (arm, tau, mode, seed)
    arm: str                                            # agent arm, as in StepRecord
    tau: str                                            # "0.7", "0.8", "0.9", "0.95" or "schedule" (cost-dependent tau, D8)
    mode: str                                           # "live" or "replay"
    cost_model: str                                     # e.g. "v1.0-R2": frozen constants version and reading-effort variant
    seed: int                                           # incident seed (the pairing key across arms)
    fault_id: str                                       # true fault, one of MUST_FAULTS
    instance_id: str                                    # fault instance (location and severity), from GroundTruth
    ticket_pc: str                                      # PC whose user reported the problem
    # --- cost in seconds of person time (docs/DESIGN.md §6.1), one column per term
    cost_tests_s: float                                 # sum of test costs: running time + reading effort + priced traffic
    cost_repairs_s: float                               # sum of repair costs, wrong ones included
    cost_damage_s: float                                # clean-up of new failures caused by wrong repairs
    cost_agent_s: float                                 # the agent's own running cost (tokens converted, or CPU time)
    cost_escalation_s: float                            # human handling time when escalated, else 0
    cost_outage_s: float                                # users affected x time to restore
    cost_total_s: float                                 # sum of the six terms above
    tokens_in: int                                      # model input tokens over the incident (0 for arms A, B, E)
    tokens_out: int                                     # model output tokens over the incident
    # --- outcome: what happened, and what H0-H3 need to be tested
    restored: bool                                      # service verified after one of the agent's own repairs
    escalated: bool                                     # incident handed to a human
    n_tests: int                                        # diagnostic tests run
    n_repairs: int                                      # repairs attempted
    n_wrong_repairs: int                                # repairs aimed at a fault that was not the true one
    first_repair_correct: bool | None                   # first repair aimed at the true fault (None when no repair was made)
    first_repair_confidence: float | None               # belief in the repaired cause at the first repair (None when no repair)
    new_failures: int                                   # repairs that broke something that worked before
    t_restore_s: float                                  # seconds from injection to verified service (escalated: elapsed + human time)
    repair_confidences: list                            # (confidence, correct) at every repair, for the calibration analysis
    first_repair_fault: str | None                      # fault targeted by the first repair (None when no repair)
    escalation_reason: str                              # "eig", "k_max", "j_max" or "no_test"; empty when not escalated
    n_users: int                                        # users affected, the N of the outage term
    provider_tag: str                                   # what produced the beliefs: "none", or the model behind arms C and D
    n_failed_repairs: int                               # repairs after which verification failed
    repair_log: list                                    # (fault targeted, confidence, aimed at true fault, service restored) per repair
