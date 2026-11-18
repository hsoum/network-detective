"""Build demo/index.html: one self-contained page (incident player, results, evidence) made only from recorded results."""

from __future__ import annotations                                       # type hints may name classes defined further down
import argparse                                                          # command-line options
import csv                                                               # the recorded incident tables
import hashlib                                                           # fingerprints of the input files
import json                                                              # step traces, summary.json, the embedded data block
import os                                                                # atomic replace of the page
import re                                                                # the deviation table and the outside-reference check
import sys                                                               # exit code
from pathlib import Path                                                 # file-system paths

ROOT = Path(__file__).resolve().parent.parent                            # repository root
DEMO = Path(__file__).resolve().parent                                   # this folder
TEMPLATE = DEMO / "template.html"                                        # the page without its data
TOPOLOGY = DEMO / "topology.json"                                        # the lab's collision domains, recorded from the running containers
THREE = DEMO / "vendor" / "three.min.js"                                 # the 3D drawing library, kept in the repository so the page works offline
OPS = DEMO / "ops.js"                                                    # the script of the network view
HOST_CAUSES = {                                                          # causes that sit on one host: fault -> which host
    "dns_service_down": "dns", "dns_lookup_latency": "dns",              # the resolver host
    "host_incorrect_dns": "pc", "host_incorrect_gateway": "pc",          # the user's own PC
    "incast_traffic_network_limitation": "web",                          # the web front (load balancer)
}                                                                        # end of the host causes
LINK_CAUSES = ("netem_random_loss", "link_packet_corruption", "link_capacity_bottleneck") # causes that sit on a cable between two path routers
ROUTER_CAUSES = ("ospf_neighbor_missing",)                               # causes that sit on a router of the path
KINDS = ("ticket", "test", "repair", "verify", "rollback", "escalate")   # step kinds written by agent.runner.add_step
TERMS = ("cost_tests_s", "cost_repairs_s", "cost_damage_s", "cost_agent_s", "cost_escalation_s", "cost_outage_s")  # the six cost terms (DESIGN 6.1)
ROW_FIELDS = TERMS + ("cost_total_s", "restored", "escalated", "n_tests", "n_repairs", "n_wrong_repairs", "n_failed_repairs", "new_failures",  # costs and outcome
                      "t_restore_s", "first_repair_fault", "first_repair_confidence", "escalation_reason", "n_users", "tokens_in", "tokens_out", "repair_log")  # the rest
FLOAT_FIELDS = set(TERMS) | {"cost_total_s", "t_restore_s", "first_repair_confidence"}  # cells read as numbers with a decimal point
INT_FIELDS = {"n_tests", "n_repairs", "n_wrong_repairs", "n_failed_repairs", "new_failures", "n_users", "tokens_in", "tokens_out"}  # cells read as whole numbers
BOOL_FIELDS = {"restored", "escalated"}                                  # cells read as True or False
STEP_KIND_OF_TERM = {"cost_tests_s": ("test",), "cost_repairs_s": ("repair", "verify"), "cost_damage_s": ("rollback",), "cost_escalation_s": ("escalate",)}  # which steps add up to which term
BELIEF_SCALE = 100000                                                    # beliefs are stored as whole numbers out of 100000 to keep the page small
MAIN_ARMS = {                                                            # the registered arms, in plain words (agent/arms.py)
    "A": ("Fixed order", "Runs the tests in a fixed order, cheapest first, whatever it has already learnt."),  # arm A
    "B": ("Decision tree", "Follows a decision tree trained beforehand on separate tuning incidents."),  # arm B
    "E": ("Information per second", "Picks the test that is expected to teach the most per second of cost; its belief is the exact probability."),  # arm E
    "Ex0.5": ("Under-confident E", "Same rule as E, but it states a belief flatter than the exact one (power 0.5)."),  # arm E x 0.5
    "Ex2": ("Over-confident E", "Same rule as E, but it states a belief sharper than the exact one (power 2)."),  # arm E x 2
    "Ex3": ("Very over-confident E", "Same rule as E, but it states a belief much sharper than the exact one (power 3)."),  # arm E x 3
}
MODEL_SOURCES = ("local_chat", "local_kev", "claude_cli", "claude_cli/lowtau", "claude_cli_haiku", "claude_cli_haiku/lowtau")  # result folders of the exploratory model arms
TAG_WORDS = {                                                            # provider tag prefix -> how the model gives its belief
    "local": "a local language model that states its probabilities in words",  # arm C on a local model
    "local-logprob": "a local language model whose probabilities are read from its token scores",  # arm D variant
    "local-kev": "a local model behind the typed-probability interface",  # arm D on Kev
    "claude-cli": "a vendor language model that states its probabilities in words",  # arm C on a vendor model
}
REPRODUCE = (                                                            # the commands of the main README, in order
    ("uv sync", "install the Python environment"),                       # set-up
    ("uv run pytest tests -q", "run the offline test suite"),            # tests
    ("uv run python -m experiments.check_leakage", "check that tuning and scoring data are separate"),  # leakage check
    ("uv run python -m experiments.e4_replay --taus 0.7,0.8,0.9,0.95,schedule", "replay every arm on the scoring incidents"),  # E4
    ("uv run python -m experiments.e6_sensitivity", "the sensitivity analyses"),  # E6
    ("uv run python -m analysis --results results --out results/analysis", "statistics, verdicts, tables and figures"),  # analysis
    ("uv run python -m demo.build", "rebuild this page from the recorded results"),  # this page
    ("uv run python -m demo.serve", "serve this page with live replay on this computer"),  # the local server
)
LIMITS = (                                                               # known limits, stated on the Evidence tab
    "Replay serves the observations recorded in the initial faulty state. After a repair that did not fix the service, the next tests still show that first recorded state, not the network as the failed repair left it.",  # replay limit
    "restored = True means the service of the user who opened the ticket is back. It does not mean that the whole network was checked and found healthy.",  # meaning of restored
    "The statistics describe {n} recorded scoring instances. Replays of one instance share its recorded measurements, so they are not independent incidents; the instance-clustered intervals show this.",  # sample limit
    "A clean-up after a repair that broke something else is an estimated charge taken from the repair measurements. No clean-up action is executed.",  # clean-up limit
    "The agent's own cost is the CPU time of its decisions, so it changes slightly from one run to the next. Every other cost term is replayed exactly.",  # agent cost
)


def read_csv(path: Path) -> list[dict]:                                  # CSV file -> list of row dicts ([] when the file is absent)
    """All rows of a CSV file as dicts of text cells."""
    if not Path(path).is_file():                                         # optional inputs may be missing
        return []                                                        # nothing recorded
    csv.field_size_limit(10 ** 9)                                        # repair logs can be long
    with open(path, newline="", encoding="utf-8") as fh:                 # text file
        return list(csv.DictReader(fh))                                  # one dict per row


def read_json(path: Path, default=None):                                 # JSON file -> parsed content, or the default when absent
    """Parsed JSON file, or the default when the file does not exist."""
    if not Path(path).is_file():                                         # optional inputs may be missing
        return default                                                   # say so with the default
    return json.loads(Path(path).read_text(encoding="utf-8"))            # parsed


def fingerprint(path: Path) -> str:                                      # file -> first 12 hex digits of its SHA-256, "" when absent
    """Short SHA-256 of a file, so the page says exactly which data it was built from."""
    if not Path(path).is_file():                                         # optional inputs may be missing
        return ""                                                        # nothing to fingerprint
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]      # short and stable


def number(text: str):                                                   # CSV cell -> float, or the text when it is not a number
    """A CSV cell as a number when it is one."""
    try:                                                                 # most cells of the analysis tables are numbers
        return float(text)                                               # as a number
    except (TypeError, ValueError):                                      # names, verdicts, empty cells
        return text                                                      # unchanged


def encode_row(row: dict) -> list:                                       # CSV row (text cells) -> values in ROW_FIELDS order
    """The cells of one incident row the page shows, typed, in ROW_FIELDS order. Values are read, never recomputed."""
    out = []                                                             # one value per field
    for name in ROW_FIELDS:                                              # fixed order
        cell = row.get(name, "")                                         # text cell
        cell = "" if cell is None else str(cell)                         # the server passes real values, the CSV passes text
        if name in FLOAT_FIELDS:                                         # a number with a decimal point
            out.append(float(cell) if cell != "" else None)              # empty when there was no repair
        elif name in INT_FIELDS:                                         # a whole number
            out.append(int(float(cell)) if cell != "" else 0)            # counts
        elif name in BOOL_FIELDS:                                        # True or False
            out.append(cell == "True")                                   # as written by the runner
        elif name == "repair_log":                                       # one JSON cell
            out.append(json.loads(cell) if cell else [])                 # (fault, confidence, aimed right, service restored) per repair
        else:                                                            # names and reasons
            out.append(cell or None)                                     # empty cells become null
    return out                                                           # compact row


def encode_steps(steps: list[dict]) -> list[list]:                       # step dicts (StepRecord fields) -> compact step lists
    """Steps as short lists: kind, name, label, belief, gain, cost, runner-up, the two ratios, clock."""
    out = []                                                             # one list per step
    for st in sorted(steps, key=lambda s: s["step"]):                    # in step order
        out.append([KINDS.index(st["kind"]), st["name"], st["label"],    # what happened
                    [round(float(b) * BELIEF_SCALE) for b in st["belief"]],  # the belief the agent acted on, before this step
                    round(float(st["eig_bits"]), 4), float(st["cost_s"]), st["runner_up"],  # gain, exact cost, best alternative
                    round(float(st["ratio_best"]), 4), round(float(st["ratio_runner_up"]), 4), round(float(st["elapsed_s"]), 3)])  # gain per second, clock
    return out                                                           # compact steps


def steps_match_row(steps: list[dict], row: dict) -> bool:               # step dicts, CSV row -> do the step costs add up to the row's terms
    """True when the step costs of each kind add up to the matching cost term of the row (the trace belongs to the row)."""
    for term, kinds in STEP_KIND_OF_TERM.items():                        # the four terms that are sums of step costs
        total = sum(float(s["cost_s"]) for s in steps if s["kind"] in kinds)  # sum over the steps
        if abs(total - float(row[term])) > 1e-6:                         # the trace and the row disagree
            return False                                                 # a stale or foreign trace
    return True                                                          # consistent


def bank_instances(results: Path) -> list[dict]:                         # results folder -> every bank instance, a re-run replacing its earlier line
    """All instances of the bank, read the way the experiments read them (cost.bank_io.read_instances)."""
    from cost.bank_io import read_instances                              # a later line for the same instance replaces an earlier one
    try:                                                                 # a test tree may have no bank
        return read_instances(Path(results) / "bank")                    # in first-seen order
    except FileNotFoundError:                                            # no instances file
        return []                                                        # nothing recorded


def scoring_instances(results: Path) -> list[dict]:                      # results folder -> visible scoring instances, sorted by id
    """The scoring instances that were replayed, in the fixed order experiments/e4_replay.py uses."""
    return sorted((i for i in bank_instances(results) if i.get("split") == "scoring" and i.get("visible", True)), key=lambda i: i["instance_id"])  # visible scoring ones


def arm_key(row: dict, source: str) -> str:                              # CSV row, source name -> key of the arm on the page
    """Registered arms keep their name; model arms are keyed by arm and provider tag so two models never mix."""
    return row["arm"] if source == "main" else f"{row['arm']}|{row['provider_tag']}"  # for example C|local:qwen2.5-7b


def first_seed_rows(rows: list[dict], source: str) -> dict:              # CSV rows -> {(instance, arm key, tau): row with the lowest seed}
    """One row per (instance, arm, tau): the first seed."""
    picked = {}                                                          # key -> row
    for row in rows:                                                     # every recorded incident
        key = (row["instance_id"], arm_key(row, source), row["tau"])     # what the player lets the user choose
        if key not in picked or int(row["seed"]) < int(picked[key]["seed"]):  # a lower seed
            picked[key] = row                                            # keep it
    return picked                                                        # the embedded incidents


def read_steps(folder: Path, wanted: set[str]) -> dict[str, list[dict]]:  # step folder, incident ids -> {incident id: step dicts}
    """Step lines of the wanted incidents from every <arm>.jsonl of a folder."""
    found: dict[str, list[dict]] = {}                                    # incident id -> steps
    prefix = '{"incident_id": "'                                         # how the runner starts every line
    for path in sorted(Path(folder).glob("*.jsonl")) if Path(folder).is_dir() else []:  # one file per arm
        with open(path, encoding="utf-8") as fh:                         # can be tens of megabytes
            for line in fh:                                              # one step per line
                if line.startswith(prefix):                              # fast path: read the id without parsing the line
                    iid = line[len(prefix):line.index('"', len(prefix))]  # the incident id
                    if iid not in wanted:                                # another seed
                        continue                                         # skip without parsing
                if not line.strip():                                     # blank line
                    continue                                             # nothing to read
                st = json.loads(line)                                    # the step
                if st["incident_id"] in wanted:                          # one we embed
                    found.setdefault(st["incident_id"], []).append(st)   # keep it
    return found                                                         # steps by incident


def collect_runs(results: Path, instance_index: dict[str, int]) -> tuple[list[dict], dict, dict]:  # results folder, instance order -> (runs, arms, counts)
    """Embedded incidents of the registered arms and of every model arm whose traces exist, with the arms they belong to."""
    runs, arms, counts = [], {}, {"replay_incidents": 0, "exploratory_incidents": 0}  # what the page embeds and how many rows exist
    for source in ("main",) + MODEL_SOURCES:                             # registered arms first
        folder = Path(results) if source == "main" else Path(results) / source  # where that run wrote
        rows = read_csv(folder / "incidents_replay.csv")                 # its incident table
        counts["replay_incidents" if source == "main" else "exploratory_incidents"] += len(rows)  # recorded incidents
        picked = first_seed_rows(rows, source)                           # one per (instance, arm, tau)
        steps = read_steps(folder / "raw" / "steps" / "replay", {r["incident_id"] for r in picked.values()})  # their traces
        for (inst, key, tau), row in sorted(picked.items()):             # fixed order
            if row["incident_id"] not in steps or inst not in instance_index:  # no trace on this machine, or not a scoring instance
                continue                                                 # cannot be played
            trace = steps[row["incident_id"]]                            # its steps
            runs.append({"id": row["incident_id"], "source": source, "arm": key, "instance": instance_index[inst], "tau": tau, "seed": int(row["seed"]),  # identity
                         "row": encode_row(row), "steps": encode_steps(trace), "consistent": steps_match_row(trace, row)})  # recorded numbers
            if key not in arms:                                          # first incident of this arm
                arms[key] = describe_arm(row, source)                    # its label on the page
    return runs, arms, counts                                            # everything the player needs


def describe_arm(row: dict, source: str) -> dict:                        # CSV row, source -> label, description and tags of its arm
    """How the page names an arm; model arms are tagged exploratory with the model name."""
    if source == "main":                                                 # a registered arm
        title, text = MAIN_ARMS.get(row["arm"], (row["arm"], ""))        # plain words
        return {"name": row["arm"], "title": title, "text": text, "exploratory": False, "model": "", "source": source}  # registered
    kind, _, model = row["provider_tag"].partition(":")                  # for example local-kev : kev-0.8b-v1.0
    text = f"Arm {row['arm']}: {TAG_WORDS.get(kind, 'a model')}. Exploratory, not part of the registered comparison."  # plain words
    return {"name": row["arm"], "title": model or row["provider_tag"], "text": text, "exploratory": True, "model": model, "source": source.split("/")[0]}  # tagged


def parse_deviations(path: Path) -> list[dict]:                          # docs/DEVIATIONS.md -> one dict per numbered entry
    """The numbered rows of the deviation table: number, date, change, against, reason."""
    if not Path(path).is_file():                                         # the log may be missing in a test tree
        return []                                                        # nothing to list
    out = []                                                             # entries in file order
    for line in Path(path).read_text(encoding="utf-8").splitlines():     # one table row per line
        if not re.match(r"\|\s*\d+\s*\|", line):                         # not a numbered row
            continue                                                     # header, rule or prose
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]  # split on bars that are not escaped
        cells += [""] * (5 - len(cells))                                 # a short row still gives five cells
        out.append({"n": cells[0], "date": cells[1], "change": cells[2], "against": cells[3], "reason": " | ".join(cells[4:])})  # a stray bar stays in the reason
    return out                                                           # every entry


def model_facts(results: Path, pcs: list[str]) -> dict:                  # results folder, ticket PCs -> faults, tools and thresholds from the project's code
    """Names and wording taken from the code itself: fault order and sentences, tool commands, thresholds and limits."""
    from agent.model_text import OPTION_TEXT                             # one plain sentence per fault (frozen wording)
    from contracts import MUST_FAULTS                                    # the fault order of every belief vector
    from tools import catalog                                            # the 15 diagnostic tools
    facts = {"faults": list(MUST_FAULTS), "fault_text": list(OPTION_TEXT), "limits": None, "tau_schedule": None,  # fault names and sentences
             "tools": {s.name: s.separates for s in catalog.SPECS}, "commands": {}}  # what each test tells apart
    for pc in pcs:                                                       # commands differ by PC (gateway address)
        try:                                                             # an invented PC of a test tree has no design values
            facts["commands"][pc] = {s.name: catalog.command_for(s.name, pc) for s in catalog.SPECS}  # exact shell commands
        except KeyError:                                                 # unknown PC
            facts["commands"][pc] = {}                                   # the page then shows the tool name only
    tables, calibration = Path(results) / "tables_v1.json", Path(results) / "calibration_v1.json"  # inputs of the cost model
    if tables.is_file() and calibration.is_file():                       # absent in a test tree
        from cost.model import CostModel                                 # every cost and threshold
        model = CostModel(ROOT / "cost" / "constants_v1.1.json", tables, calibration)  # the frozen constants
        facts["tau_schedule"] = [model.tau(f, "schedule") for f in MUST_FAULTS]  # the cost-dependent threshold of each fault
        facts["limits"] = {"k_max": model.k_max, "j_max": model.j_max, "t_h_s": model.t_h_s, "omega": model.omega, "eig_min_bits": model.eig_min_bits, "label": model.label}  # stopping rules
    return facts                                                         # for the page


def node_role(host: str) -> str:                                         # host name -> its tier on the map
    """The tier a lab host is drawn on, read from its name."""
    for prefix, role in (("pc_", "pc"), ("switch_", "switch"), ("router_dist", "dist"), ("router_core", "core"),  # users, access, distribution, core
                         ("server_access_router", "server_router"), ("web_server", "web"), ("backend_web", "web")):  # server gateway, web hosts
        if host.startswith(prefix):                                      # the name says what it is
            return role                                                  # its tier
    return "service"                                                     # DNS server, DHCP server, load balancer


def cables(topology: dict) -> list[list[str]]:                           # recorded collision domains -> one [a, b] per cable
    """Cables of the map: a two-host domain is one cable; a shared segment is drawn as cables to the host that also sits elsewhere."""
    seats = {}                                                           # host -> number of domains it sits on
    for members in topology["domains"].values():                         # every domain
        for host in members:                                             # every host on it
            seats[host] = seats.get(host, 0) + 1                         # one more seat
    out = []                                                             # the cables
    for _, members in sorted(topology["domains"].items()):               # stable order
        if len(members) == 2:                                            # a point-to-point link
            out.append(list(members))                                    # one cable
        elif len(members) > 2:                                           # a shared segment
            hub = max(members, key=lambda host: (seats[host], host))     # its gateway: the host that is also on another domain
            out.extend([hub, host] for host in members if host != hub)   # one cable from the gateway to each other host
    return out                                                           # every cable once


def walk(links: list[list[str]], start: str, goal: str) -> list[str]:    # cables, two hosts -> the hosts crossed from one to the other
    """Shortest path over the cables (breadth first); [] when there is none."""
    near = {}                                                            # host -> its neighbours
    for a, b in links:                                                   # every cable
        near.setdefault(a, []).append(b)                                 # works in
        near.setdefault(b, []).append(a)                                 # both directions
    came, todo = {start: None}, [start]                                  # how each host was reached, hosts still to expand
    while todo:                                                          # until nothing is left
        here = todo.pop(0)                                               # oldest first: shortest path
        if here == goal:                                                 # arrived
            path = []                                                    # rebuilt backwards
            while here is not None:                                      # up to the start
                path.append(here)                                        # this hop
                here = came[here]                                        # the one before
            return path[::-1]                                            # start first
        for nxt in sorted(near.get(here, [])):                           # stable order
            if nxt not in came:                                          # not seen yet
                came[nxt] = here                                         # remember the way
                todo.append(nxt)                                         # expand later
    return []                                                            # no way


def cause_sites(pc: str) -> list[dict]:                                  # ticket PC -> where each cause would sit, in belief order
    """For one user PC: the hosts and cables each of the nine causes points at ({'nodes': [], 'links': []} when unknown)."""
    import lab                                                           # the intended design
    from contracts import MUST_FAULTS                                    # the fault order of every belief vector
    if pc not in lab.PCS:                                                # an invented PC of a test tree
        return [{"nodes": [], "links": []} for _ in MUST_FAULTS]         # nothing to place
    routers = lab.path_routers(pc)                                       # the routers of this user's path
    hosts = {"dns": "dns_server", "pc": pc, "web": "load_balancer"}      # the single-host places
    out = []                                                             # one entry per cause
    for fault in MUST_FAULTS:                                            # in belief order
        if fault in HOST_CAUSES:                                         # one host
            out.append({"nodes": [hosts[HOST_CAUSES[fault]]], "links": []})  # that host
        elif fault in LINK_CAUSES:                                       # a cable of the path
            out.append({"nodes": [], "links": [[a, b] for a, b in zip(routers, routers[1:])]})  # any of the router-to-router cables
        elif fault in ROUTER_CAUSES:                                     # a router of the path
            out.append({"nodes": list(routers), "links": []})            # any of them
        else:                                                            # a cause this page has no place for
            out.append({"nodes": [], "links": []})                       # drawn nowhere
    return out                                                           # nine entries


def injected_site(instance: dict, known: set[str]) -> dict:              # bank instance, drawn hosts -> where its fault really is
    """The place of the injected fault, from the instance's own record: a cable for an interface of the path, else the host."""
    import lab                                                           # the intended design
    host, intf, pc = instance.get("host", ""), instance.get("intf", ""), instance.get("ticket_pc", "")  # what the record says
    if host not in known:                                                # an invented host
        return {"nodes": [], "links": []}                                # nothing is drawn
    if intf and pc in lab.PCS:                                           # a fault on an interface
        routers = lab.path_routers(pc)                                   # dist, core, server-side core, server router
        for k, (side, name) in enumerate(lab.PATH_LINKS[pc]):            # the three router-to-router cables of the path
            if (side, name) == (host, intf):                             # this interface faces the user on that cable
                return {"nodes": [], "links": [[routers[k], routers[k + 1]]]}  # the cable
    return {"nodes": [host], "links": []}                                # the host itself


def network_block(instances: list[dict], topology: Path = TOPOLOGY) -> dict:  # page instances, topology file -> what the network view draws
    """The map of the lab and how the recorded steps land on it: hosts, cables, request paths, where tools run, where causes sit."""
    import lab                                                           # the intended design
    from tools import catalog                                            # the 15 diagnostic tools
    recorded = json.loads(Path(topology).read_text(encoding="utf-8"))    # the collision domains of the running lab
    links = cables(recorded)                                             # one entry per cable
    known = set(recorded["hosts"])                                       # every drawn host
    pcs = sorted(lab.PCS)                                                # the user PCs of the design
    paths = {pc: {"web": walk(links, pc, "load_balancer"), "dns": walk(links, pc, "dns_server"),  # page request and lookup
                  "gateway": walk(links, pc, lab.PCS[pc]["dist"])} for pc in pcs}  # and the way to the gateway
    tools = {}                                                           # tool -> where it runs and where its packets go
    for spec in catalog.SPECS:                                           # every tool
        goal = ""                                                        # no packets by default
        if spec.sends_traffic:                                           # the command puts packets on the network
            goal = "gateway" if "{gateway}" in spec.command else "dns" if spec.command.startswith("dig") else "web"  # read from the command itself
        tools[spec.name] = {"hosts": {pc: catalog.vantage_hosts(spec.name, pc) for pc in pcs},  # the hosts the command runs on
                            "target": {pc: (paths[pc][goal][-1] if goal else "") for pc in pcs}, "path": goal}  # where its packets end, and which path they take
    return {"nodes": [{"id": host, "role": node_role(host)} for host in recorded["hosts"]], "links": links, "paths": paths, "tools": tools,  # the map and the tools
            "sites": {pc: cause_sites(pc) for pc in pcs}, "truth": [injected_site(i, known) for i in instances],  # places of the causes and of the injected faults
            "recorded": {"scenario": recorded["scenario"], "date": recorded["recorded"], "source": recorded["source"]}}  # where the map comes from


def results_block(results: Path) -> dict:                                # results folder -> what the Results tab shows
    """summary.json as it is, plus the hypothesis, per-fault and reliability tables written by the analysis."""
    summary = read_json(Path(results) / "analysis" / "summary.json", {}) or {}  # the analysis' own numbers
    tables = Path(results) / "analysis" / "tables"                       # its tables
    block = {k: summary.get(k) for k in ("tau", "n_boot", "seed", "n_incidents", "arm_summary", "planned_comparisons", "extra_comparisons",  # copied unchanged
                                         "calibration", "replay_vs_live", "clustered", "hypotheses", "h3_exploratory")}  # the rest
    if block["clustered"]:                                               # the per-instance differences are not shown
        block["clustered"] = {k: v for k, v in block["clustered"].items() if k != "instance_diffs"}  # dropped to save space
    for key in ("hypotheses", "h3_exploratory"):                         # the scatter points are not shown either
        for value in ([block[key]] if key == "h3_exploratory" else list((block[key] or {}).values())):  # each hypothesis block
            if isinstance(value, dict) and "points" in value:            # H3 carries its points
                value["n_points_listed"] = len(value.pop("points"))      # keep only how many there were
    block["hypothesis_table"] = read_csv(tables / "hypotheses.csv")      # statement, rule, verdict and evidence in words
    tau = str(block["tau"])                                              # the primary threshold
    block["per_fault"] = [{k: number(v) if k not in ("arm", "tau", "fault_id") else v for k, v in row.items()}  # numbers as numbers
                          for row in read_csv(tables / "per_fault_summary.csv") if row.get("tau") == tau]  # at the primary threshold only
    block["reliability"] = [{k: number(v) if k != "arm" else v for k, v in row.items()}  # stated confidence and observed accuracy, numbers as numbers
                            for row in read_csv(tables / "reliability.csv") if number(row.get("n")) not in (0.0, "", None)]  # only the bins a repair decision fell into
    return block                                                         # for the Results tab


def build_data(results: Path = ROOT / "results", deviations: Path = ROOT / "docs" / "DEVIATIONS.md", evidence: Path = DEMO / "evidence.json") -> dict:  # inputs -> the page's data block
    """Everything the page shows, read from the recorded results."""
    results = Path(results)                                              # the results folder
    bank = scoring_instances(results)                                    # replayed instances, in the order of E4
    instances = [{"id": i["instance_id"], "fault": i["fault_id"], "ticket_pc": i.get("ticket_pc", ""), "n_users": i.get("n_users"), "host": i.get("host", ""),  # which incident
                  "intf": i.get("intf", ""), "params": i.get("params", {}), "ticket_label": i.get("ticket_label", ""), "ticket_output": i.get("ticket_output", "")}  # its ticket
                 for i in bank]                                          # one entry per instance
    runs, arms, counts = collect_runs(results, {i["id"]: n for n, i in enumerate(instances)})  # embedded incidents
    live = read_csv(results / "incidents_live.csv")                      # the live validation set
    all_bank = bank_instances(results)                                   # every bank instance, for the count per split
    counts.update({"live_incidents": len(live), "scoring_instances": len(instances), "embedded_incidents": len(runs),  # how much backs the page
                   "inconsistent_traces": sum(1 for r in runs if not r["consistent"]),  # traces whose steps do not add up to their row
                   "bank_instances": {split: sum(1 for i in all_bank if i.get("split") == split) for split in sorted({i.get("split", "") for i in all_bank})}})  # per split
    files = {"results/incidents_replay.csv": results / "incidents_replay.csv", "results/incidents_live.csv": results / "incidents_live.csv",  # the inputs
             "results/analysis/summary.json": results / "analysis" / "summary.json", "results/bank/instances.jsonl": results / "bank" / "instances.jsonl"}  # of the page
    return {"kinds": list(KINDS), "terms": list(TERMS), "row_fields": list(ROW_FIELDS), "belief_scale": BELIEF_SCALE,  # how to read the compact lists
            "model": model_facts(results, sorted({i["ticket_pc"] for i in instances})),  # names and thresholds from the code
            "network": network_block(instances),                     # the network view
            "instances": instances, "arms": arms, "runs": runs, "counts": counts,  # the incident player
            "results": results_block(results),                           # the Results tab
            "deviations": parse_deviations(deviations), "evidence": read_json(evidence, {}) or {},  # the Evidence tab
            "limits": [text.replace("{n}", str(len(instances))) for text in LIMITS], "reproduce": [list(c) for c in REPRODUCE],  # stated limits and commands
            "sources": {name: fingerprint(path) for name, path in files.items()}}  # which files the page was built from


def render(data: dict, template: Path = TEMPLATE) -> str:                # data block, template file -> the page
    """The template with the data block put in; '<' is escaped so no text of the data can close the script tag."""
    blob = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).replace("<", "\\u003c")  # stable order, compact
    page = Path(template).read_text(encoding="utf-8")                    # the page without data
    if "/*ND_DATA*/" not in page:                                        # a broken template
        raise ValueError(f"{template} has no /*ND_DATA*/ placeholder")   # fail loudly
    page = page.replace("/*ND_THREE*/", THREE.read_text(encoding="utf-8")).replace("/*ND_OPS*/", OPS.read_text(encoding="utf-8"))  # the 3D library and the network view, inlined
    return page.replace("/*ND_DATA*/", blob)                             # the finished page; the data goes in last so no text of it is ever read as a placeholder


def outside_references(html: str) -> list[str]:                          # page text -> every place that would fetch from another machine
    """References the browser would load from the network: the page must have none (the defense room may be offline)."""
    patterns = (r"""(?:src|href|action|poster|srcset)\s*=\s*["']?\s*(?:https?:)?//[^\s"'>]*""",  # tags that load something
                r"""url\(\s*["']?\s*(?:https?:)?//[^)]*""",              # stylesheet images and fonts
                r"""@import[^;]*""",                                     # imported stylesheets
                r"""(?:fetch|importScripts|EventSource|WebSocket)\(\s*["'`](?:https?:|wss?:)?//[^)]*""")  # script requests to another machine
    found = []                                                           # every hit
    for pattern in patterns:                                             # each kind of reference
        found.extend(m.group(0)[:120] for m in re.finditer(pattern, html, re.I) if "www.w3.org" not in m.group(0))  # an XML namespace is a name, not a download
    return found                                                         # empty for a self-contained page


def build(out: Path = DEMO / "index.html", results: Path = ROOT / "results", deviations: Path = ROOT / "docs" / "DEVIATIONS.md",  # where to write, inputs -> path written
          evidence: Path = DEMO / "evidence.json") -> str:               # optional test-count file
    """Build the page and write it; refuses when no step trace exists, so a fresh clone keeps the committed page."""
    data = build_data(results, deviations, evidence)                     # read everything
    if not data["runs"]:                                                 # results/raw/ is not in git
        raise FileNotFoundError(f"no step traces under {Path(results) / 'raw' / 'steps' / 'replay'}: run experiments.e4_replay first, or open the committed demo/index.html")  # say what to do
    page = render(data)                                                  # the finished page
    leaks = outside_references(page)                                     # must open without a network
    if leaks:                                                            # a reference slipped in
        raise ValueError(f"the page would load from the network: {leaks[:3]}")  # fail loudly
    out = Path(out)                                                      # the page file
    tmp = out.with_suffix(out.suffix + ".tmp")                           # written beside it first
    tmp.write_text(page, encoding="utf-8", newline="\n")                 # same bytes on every system
    os.replace(tmp, out)                                                 # then swapped in, so a half-written page never exists
    return str(out)                                                      # where it is


def main(argv: list[str] | None = None) -> int:                          # optional argument list -> exit code
    """Command line: uv run python -m demo.build"""
    ap = argparse.ArgumentParser(description=__doc__)                    # option parser
    ap.add_argument("--results", default=str(ROOT / "results"), help="recorded results folder")  # input
    ap.add_argument("--deviations", default=str(ROOT / "docs" / "DEVIATIONS.md"), help="deviation log")  # input
    ap.add_argument("--evidence", default=str(DEMO / "evidence.json"), help="optional JSON file with the size of the test suite")  # input
    ap.add_argument("--out", default=str(DEMO / "index.html"), help="page to write")  # output
    args = ap.parse_args(argv)                                           # parse the command line
    try:                                                                 # a fresh clone has no traces
        out = build(args.out, args.results, args.deviations, args.evidence)  # build and write
    except FileNotFoundError as err:                                     # nothing to build from
        print(err, file=sys.stderr)                                      # say what is missing
        return 1                                                         # the committed page is left as it is
    data = json.loads(re.search(r'<script id="nd-data" type="application/json">(.*?)</script>', Path(out).read_text(encoding="utf-8"), re.S).group(1))  # read back what was written
    print(f"{out}: {Path(out).stat().st_size / 1e6:.2f} MB, {data['counts']['embedded_incidents']} incidents embedded "  # size and content
          f"({len(data['arms'])} arms, {data['counts']['scoring_instances']} instances), {data['counts']['inconsistent_traces']} traces not matching their row")  # and a consistency count
    return 0                                                             # success


if __name__ == "__main__":                                               # run as: uv run python -m demo.build
    sys.exit(main())                                                     # exit code
