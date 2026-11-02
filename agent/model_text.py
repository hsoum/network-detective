"""Text read by both model arms (C and D): option sentences, the shared question and the observation formatter."""

from __future__ import annotations                                      # type hints may use newer syntax
import math                                                             # ceil for the rough token estimate

import numpy as np                                                      # the seeded Generator that draws each call's option order

from contracts import MUST_FAULTS                                       # the nine causes, in belief-vector order

N_OPTIONS = len(MUST_FAULTS)                                            # nine options, one per Must fault
LETTERS = "ABCDEFGHI"                                                   # the label shown next to each option
MAX_OBS_LINES = 40                                                      # output lines kept per observation (design brief)
MAX_LINE_CHARS = 400                                                    # safety cap per line, so one huge line cannot flood a prompt

OPTION_TEXT = (                                                         # one plain sentence per cause, in MUST_FAULTS order; frozen wording (changing it changes the stimulus)
    "The DNS server's name service (named) has stopped, so the DNS server answers no queries at all.",  # dns_service_down
    "The user's PC is set to ask a DNS server address that does not exist, while the real DNS server works.",  # host_incorrect_dns
    "The DNS server is running but every answer from it comes back very late (hundreds of milliseconds to seconds).",  # dns_lookup_latency
    "A link between two routers on the path randomly drops a share of the packets going toward the user's PC.",  # netem_random_loss
    "A link between two routers on the path damages a share of the packets going toward the user's PC, so they are discarded on arrival.",  # link_packet_corruption
    "A router on the path no longer forms OSPF neighbour relations, so the routes through it disappear.",  # ospf_neighbor_missing
    "The user's PC is set to use a default gateway address that does not exist, so its traffic to other subnets goes nowhere.",  # host_incorrect_gateway
    "A link between two routers on the path is limited to a very low data rate, so transfers are slow although nothing is lost.",  # link_capacity_bottleneck
    "The load balancer's outgoing traffic is delayed and capped at a low data rate, as under a many-to-one traffic burst, so replies from the web service are slow.",  # incast_traffic_network_limitation
)
if not (len(LETTERS) == len(OPTION_TEXT) == N_OPTIONS):                 # a changed fault list must be matched here
    raise ValueError("LETTERS and OPTION_TEXT need one entry per cause in contracts.MUST_FAULTS")  # fail loudly at import

NETWORK_CONTEXT = (                                                     # design facts from docs/DESIGN.md section 3.1, the same for every incident
    "A small campus network with two user PCs: pc_1_1_1_1 (10.1.1.0/24, gateway 10.1.1.1 on router_dist_1_1) and pc_2_1_1_1 (10.2.1.0/24, gateway 10.2.1.1 on router_dist_2_1).",  # users
    "The web service web99.local is the load balancer 10.200.0.7 (nginx in front of three backends); names are resolved by the DNS server 10.200.0.2 (BIND).",  # service and DNS
    "The routers run OSPF: router_core_1, router_core_2 and router_core_3 form the core, and server_access_router serves the server subnet 10.200.0.0/24.",  # routing
    "Exactly one fault is present.",                                    # single-fault assumption shared with the Bayes arms
)
QUESTION = "Which one of the nine candidate causes is the most likely reason for the problem the user reported, given the ticket and all the observations so far?"  # same words for arms C and D

SAMPLE_TICKET = (                                                       # a real user-check output captured live on 2026-10-14 (dns_service_down), as in tests/test_lab_user_check.py
    "inet_ok\n"                                                         # the PC still holds its IPv4 address
    ";; communications error to 10.200.0.2#53: connection refused\n"    # dig: the resolver refused the query
    "---\n"                                                             # separator between the dig and curl parts
    "code=000 dns=0.000000 conn=0.000000 total=0.008149"                # curl gave up at once
)
SAMPLE_HISTORY = [                                                      # one observation in the shape ModelArm passes: (tool, command, raw output, label)
    ("named_status", "pgrep -a named", "", "down"),                     # real tool and label set (tools/catalog.py); pgrep prints nothing when no process matches (docs/RECON.md 5.1(c) shows NONE for the `|| echo NONE` variant)
]


def check_order(order=None) -> tuple[int, ...]:                         # which cause each letter shows
    """Validate an option order: a permutation of 0..8 (letter A shows cause order[0]); None keeps the MUST_FAULTS order."""
    if order is None:                                                   # the default
        return tuple(range(N_OPTIONS))                                  # A is the first Must fault, B the second, ...
    order = tuple(int(i) for i in order)                                # accept any sequence of ints
    if sorted(order) != list(range(N_OPTIONS)):                         # must use every cause exactly once
        raise ValueError(f"option order must be a permutation of 0..{N_OPTIONS - 1}, got {order}")  # reject repeats and gaps
    return order                                                        # validated permutation


def _is_int(x) -> bool:                                                 # a real integer, not a bool
    return isinstance(x, (int, np.integer)) and not isinstance(x, bool)  # numpy integers count, True and False do not


def draw_order(order_seed=None, default=None) -> tuple[tuple[int, ...], int | tuple[int, ...] | None]:  # (order, seed as logged)
    """Option order of one belief() call: a permutation from numpy.random.default_rng(order_seed); None keeps `default` (MUST_FAULTS order)."""
    if order_seed is None:                                              # dry runs and fixed-order sensitivity runs
        return check_order(default), None                               # the fixed order, no seed to log
    if _is_int(order_seed):                                             # one integer seed
        parts = [order_seed]                                            # a single entropy value
    else:                                                               # a sequence such as (incident_seed, step)
        try:                                                            # any iterable of integers
            parts = list(order_seed)                                    # the entropy values, in order
        except TypeError:                                               # a float, an object
            raise ValueError(f"order_seed must be an int or a sequence of ints, got {order_seed!r}") from None  # tell the caller
    if not parts or not all(_is_int(p) and p >= 0 for p in parts):      # numpy takes only non-negative integers as seed material
        raise ValueError(f"order_seed must be a non-negative int or a non-empty sequence of them, got {order_seed!r}")  # reject junk early
    parts = [int(p) for p in parts]                                     # plain ints for the log
    rng = np.random.default_rng(parts[0] if len(parts) == 1 else parts)  # the Generator named in the design
    order = tuple(int(i) for i in rng.permutation(N_OPTIONS))           # order[k] = index in MUST_FAULTS of the cause shown with the k-th letter
    return order, (parts[0] if len(parts) == 1 else tuple(parts))       # the seed in the form the run log keeps


def order_from_seed(order_seed=None, default=None) -> tuple[int, ...]:  # just the permutation
    """The option order draw_order gives for this seed."""
    return draw_order(order_seed, default)[0]                           # the seed echo is only needed by the providers


def option_lines(order=None) -> list[str]:                              # "A. sentence" lines in the shown order
    """The lettered option list as it appears in the arm C prompt."""
    order = check_order(order)                                          # which cause goes at each letter
    return [f"{LETTERS[pos]}. {OPTION_TEXT[idx]}" for pos, idx in enumerate(order)]  # one line per option


def option_criteria(order=None, keys: str = "letters") -> dict[str, str]:  # option key -> sentence, for Jev's criteria map
    """The same sentences keyed by letter (default) or by fault id, in the shown order."""
    order = check_order(order)                                          # which cause goes at each position
    if keys not in ("letters", "names"):                                # only two key styles exist
        raise ValueError("keys must be 'letters' or 'names'")           # reject typos early
    names = [LETTERS[pos] if keys == "letters" else MUST_FAULTS[idx] for pos, idx in enumerate(order)]  # the key of each option
    return {name: OPTION_TEXT[idx] for name, idx in zip(names, order)}  # insertion order = shown order


def truncate_output(text, max_lines: int = MAX_OBS_LINES, max_chars: int = MAX_LINE_CHARS) -> str:  # raw output -> bounded text
    """Keep the first max_lines lines, cut over-long lines, and say how much was dropped."""
    lines = ("" if text is None else str(text)).splitlines()            # physical lines, without line endings
    if not any(line.strip() for line in lines):                         # empty or blank output
        return "(no output)"                                            # an explicit marker, never an empty block
    kept = []                                                           # lines that will be shown
    for line in lines[:max_lines]:                                      # only the first max_lines lines
        if len(line) > max_chars:                                       # one enormous line
            line = line[:max_chars] + f" [line cut at {max_chars} characters]"  # cut it and say so
        kept.append(line)                                               # keep the (possibly cut) line
    if len(lines) > max_lines:                                          # something was dropped
        kept.append(f"[truncated {len(lines) - max_lines} lines]")      # the marker required by the design brief
    return "\n".join(kept)                                              # back to one text block


def observation_fields(entry) -> tuple[str, str, str]:                  # history tuple -> the three fields the models may read
    """(tool, command, raw output) of one history entry; the label, entry[3], is deliberately not shown to the models."""
    if len(entry) < 3:                                                  # needs at least tool, command, output
        raise ValueError(f"a history entry must be (tool, command, raw output, label), got {tuple(entry)!r}: (name, label) pairs carry no evidence text")  # tell the caller the contract
    return str(entry[0]), str(entry[1]), str(entry[2])                  # plain text for all three


def format_observation(position: int, entry) -> str:                    # one history tuple -> one text block
    """One observation block: tool, command and the truncated raw output."""
    tool, command, output = observation_fields(entry)                   # validated fields
    return "\n".join([                                                  # one block per observation
        f"Observation {position} - tool: {tool}",                       # which test ran
        f"Command: {command}",                                          # the exact command
        "Output:",                                                      # header of the raw text
        truncate_output(output),                                        # the raw text, bounded
    ])


def format_observations(history) -> str:                                # whole history -> text
    """All observations in order, separated by blank lines; a stated 'none yet' when the history is empty."""
    if not history:                                                     # nothing run yet
        return "None yet. Only the ticket is known."                    # tells the model that this is not an omission
    return "\n\n".join(format_observation(i, entry) for i, entry in enumerate(history, start=1))  # numbered from 1


def state_text(ticket, history) -> str:                                 # everything the models know about the incident
    """Network facts, the ticket and the observations: the evidence block shared by arms C and D."""
    parts = ["NETWORK", *NETWORK_CONTEXT, ""]                           # fixed design facts first
    parts += ["TICKET (what the user saw)", truncate_output(ticket), ""]  # the first observation of the incident
    parts += ["OBSERVATIONS SO FAR", format_observations(history)]      # the tests run so far
    return "\n".join(parts)                                             # one text block


def estimate_tokens(text: str) -> int:                                  # rough size of a text
    """About four characters per token; a rough guard only, the real count always comes from the API's usage field."""
    return math.ceil(len(text) / 4)                                     # round up so a guard never under-counts
