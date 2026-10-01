"""CostModel on a tiny synthetic tables file: reading effort, test and repair cost, agent cost, tau, effort units, constants."""

import json                                                                                           # constants, tables and calibration are JSON
import logging                                                                                        # caplog checks the WARNING lines
import math                                                                                           # logarithms for the expected numbers
import numpy as np                                                                                    # beliefs
import pytest                                                                                         # approx, raises, tmp_path, caplog
from contracts import MUST_FAULTS, RepairResult, ToolResult                                           # records the model charges
from cost.model import DEFAULT_CONSTANTS, CostModel, smoothed_rate, t_tok_from_price, tau_from_costs  # under test

from agent_synth import CONSTANTS, REPO                     # the frozen constants in force (v1.1) and the repository root, by absolute path
V10 = REPO / "cost" / "constants_v1.json"                   # the constants of version 1.0, kept as a record (untouched)
N = len(MUST_FAULTS)                                        # nine faults


def flat(v: float) -> list[float]:                          # probability -> the same probability for every fault
    """The same probability under every fault."""
    return [v] * N                                          # one entry per fault


def tiny_tables() -> dict:                                                                              # no arguments -> tables of three tools over the nine faults
    """Three tools over the nine faults: a DNS lookup, a ping burst, and a heavy download that breaks the traffic cap."""
    dns = [0.1] * 3 + [0.9] * (N - 3)                                                                   # P(ok): the first three faults are DNS faults, so the lookup usually fails there
    return {"faults": list(MUST_FAULTS), "alpha": 0.5, "alpha_cv": {"0.5": 0.0},                        # header
            "tools": {"dig_name": {"labels": ["ok", "timeout"], "p": [dns, [1 - x for x in dns]]},      # lookup
                      "ping_web": {"labels": ["ok", "loss", "unreachable"], "p": [flat(0.9), flat(0.05), flat(0.05)]},  # ping
                      "curl_web": {"labels": ["ok", "slow"], "p": [flat(0.8), flat(0.2)]}},             # download
            "ticket": {"labels": ["dns_fail", "slow"], "p": [flat(0.5), flat(0.5)]},                    # complaint likelihood
            "runtime_median_s": {"dig_name": {f: (3.0 if i < 3 else 1.0) for i, f in enumerate(MUST_FAULTS)},  # slow when DNS is broken
                                 "ping_web": {f: 2.0 for f in MUST_FAULTS}, "curl_web": {f: 1.0 for f in MUST_FAULTS}},  # constant
            "lines_median": {"dig_name": 12, "ping_web": 10, "curl_web": 8},                            # output lines
            "tokens_median": {"dig_name": 120, "ping_web": 100, "curl_web": 80},                        # output tokens
            "bytes_median": {"dig_name": 90, "ping_web": 1680, "curl_web": 5_000_000},                  # bytes sent: curl_web is 40 Mbit/s over its 1 s
            "hops": {"dig_name": 4, "ping_web": 5, "curl_web": 4},                                      # router hops crossed
            "n_runs": {}}                                                                               # not needed here


def tiny_calibration() -> dict:                                                                         # no arguments -> a calibration with round numbers
    """A calibration with round numbers: T_settle 10 s, c_wrong 100 s, c_dmg 30 s for every repair."""
    faults = list(MUST_FAULTS)                                                                          # fault order
    counts = {t: {f: [0, 0] for f in faults} for t in faults}                                           # counts[true fault][repair] = [failed, rows]
    counts[faults[0]][faults[0]] = [1, 5]                                                               # the correct repair of fault 0 failed verification once in 5
    counts[faults[1]][faults[0]] = [4, 4]                                                               # the repair of fault 0 always failed on fault 1
    return {"faults": faults, "t_settle_s": {f: 10.0 for f in faults}, "c_wrong_s": {f: 100.0 for f in faults},  # per-repair numbers
            "c_dmg_s": {f: 30.0 for f in faults}, "p_new_failure": {f: 0.1 for f in faults}, "verify_seconds_median": 1.5,  # more of them
            "verify_fail_counts": counts}                                                               # verification-failure counts


def write(path, obj) -> str:                                # path, object -> path of the JSON file written
    """Write a JSON file and return its path as text."""
    path.write_text(json.dumps(obj), encoding="utf-8")      # serialise
    return str(path)                                        # CostModel takes paths


def constants_with(tmp_path, mutate, name="constants.json") -> str:  # folder, change function -> path of a modified copy of the constants
    """A copy of the frozen constants after mutate(dict) has changed it."""
    raw = json.load(open(CONSTANTS, encoding="utf-8"))               # frozen file
    mutate(raw)                                                      # the change under test
    return write(tmp_path / name, raw)                               # saved next to the test


@pytest.fixture                                                                                         # fresh files for every test
def paths(tmp_path):                                                                                    # tables and calibration of the tiny world
    """Tables and calibration of the tiny world, written to disk."""
    return {"tables": write(tmp_path / "tables.json", tiny_tables()), "cal": write(tmp_path / "cal.json", tiny_calibration())}  # two files


def model(paths, **kw) -> CostModel:                                  # paths, options -> CostModel over the tiny world
    """The model over the tiny world with the frozen constants."""
    return CostModel(CONSTANTS, paths["tables"], paths["cal"], **kw)  # build it


def test_r2_reading_effort_by_hand(paths):                                                       # R2 by hand
    m = model(paths, reading="R2")                                                               # a = 1.2, b_vs = 0.08, b_hh = 0.08
    assert m.reading_effort("dig_name") == pytest.approx(1.2 + 0.08 * 12 + 0.08 * math.log2(2))  # 2.24 s
    assert m.reading_effort("ping_web") == pytest.approx(1.2 + 0.08 * 10 + 0.08 * math.log2(3))  # three labels, 1.58 bits


def test_r3_reading_effort_is_tokens_times_the_reference_price_per_token(paths):               # R3 is the token count times the reference model's input price per token
    m = model(paths, reading="R3")                                                             # R3 variant
    t_tok = 2.00 / 1e6 / 50.0 * 3600.0                                                         # seconds per token: 2.00 USD per million tokens over 50 USD per hour
    assert t_tok == pytest.approx(1.44e-4)                                                     # = 1.44e-4 s per token
    assert m.constants["t_tok"] == pytest.approx(t_tok) and m.sources["t_tok"] == "reference"  # the constant, and its provenance
    assert m.reading_effort("dig_name") == pytest.approx(t_tok * 120)                          # dig_name prints 120 tokens
    assert m.reading_effort("ping_web") == pytest.approx(t_tok * 100)                          # ping_web prints 100 tokens


def test_t_tok_follows_the_operator_rate_like_the_agents_own_cost(paths):                    # t_tok follows the operator rate, like the agent's own cost
    assert t_tok_from_price(2.0, 50.0) == pytest.approx(1.44e-4)                             # the helper agrees with the hand computation
    m = model(paths, reading="R3", overrides={"rho_h_usd_per_h": 250})                       # a dearer operator makes a token cheaper in seconds
    assert m.constants["t_tok"] == pytest.approx(2.0 / 1e6 / 250.0 * 3600.0)                 # the rate in the formula
    assert m.sources["t_tok"] == "reference" and m.sources["rho_h_usd_per_h"] == "override"  # t_tok is derived, rho_h was overridden


def test_the_price_sweep_replaces_the_reference_price(paths):                                           # the price sweep replaces the reference price
    cheap = model(paths, reading="R3", overrides={"reading_usd_per_mtok_in": 0.042})                    # the cheapest input price in agent.llm.PRICES
    dear = model(paths, reading="R3", overrides={"reading_usd_per_mtok_in": 10.0})                      # the dearest one
    assert cheap.constants["t_tok"] == pytest.approx(0.042 / 1e6 / 50.0 * 3600.0)                       # cheap token time
    assert dear.constants["t_tok"] == pytest.approx(10.0 / 1e6 / 50.0 * 3600.0)                         # dear token time
    assert cheap.sources["t_tok"] == dear.sources["t_tok"] == "override" and cheap.label == "v1.1-R3-sweep"  # a swept price counts as an override and the label says so
    assert model(paths, reading="R3").label == "v1.1-R3"                                                # without the sweep the label is plain


def test_the_reading_constants_are_the_published_values_and_say_so(paths):                              # the reading constants are the published values and say so
    m = model(paths)                                                                                    # R2 variant
    assert (m.constants["a"], m.constants["b_vs"], m.constants["b_hh"]) == (1.2, 0.08, 0.08)            # Kieras 2001 and Cockburn, Gutwin and Greenberg 2007
    assert all(m.sources[k] == "reference" for k in ("a", "b_vs", "b_hh", "t_tok"))                     # all four are 'reference'
    assert m.sources["omega"] == "frozen" and m.sources["K_max"] == "frozen"                            # design and assumed values keep 'frozen'
    raw = json.load(open(CONSTANTS, encoding="utf-8"))                                                  # the constants file as written
    for k in ("a", "b_vs", "b_hh", "t_tok"):                                                            # each reading constant
        assert "fitted" not in raw["constants"][k] and "fallback" not in raw["constants"][k]            # no fitted or fallback slot
        assert raw["constants"][k]["sweep"] and raw["constants"][k]["source"]                           # a sweep and a source for each
    assert raw["constants"]["a"]["sweep_kind"] == "multiplier" and raw["constants"]["a"]["sweep"] == [0.5, 2.0]  # the multipliers x0.5 and x2 are kept
    assert "1.35" in raw["constants"]["a"]["note"] and "Card, Moran and Newell" in raw["constants"]["a"]["note"]  # the alternative published value is listed in the note
    assert not {"words_per_minute", "words_per_token", "min_readings_for_fit"} & set(raw["constants"])  # the study-related constants are gone
    assert raw["reading_reference"] == {"provider": "anthropic", "model": "claude-sonnet-5-5", "usd_per_mtok_in": 2.0, "price_date": "2026-10-14",  # the reference model reader, exactly as declared
                                        "source": "https://platform.claude.com/docs/en/about-claude/pricing", "why": "reference model reader for R3; fixed for every arm"}  # its source and purpose


def test_the_reference_price_and_the_sweep_come_from_the_dated_price_table():                           # the reference price and the sweep come from the dated price table
    llm = pytest.importorskip("agent.llm")                                                              # the price table of arm C
    raw = json.load(open(CONSTANTS, encoding="utf-8"))                                                  # the constants file as written
    ref = raw["reading_reference"]                                                                      # the reference block
    assert llm.price_per_mtok(ref["provider"], ref["model"])[0] == ref["usd_per_mtok_in"] and ref["price_date"] == llm.PRICE_DATE  # the reference model's input price is the table's
    inputs = [p_in for p_in, _ in llm.PRICES.values()]                                                  # every input price in the table
    assert raw["constants"]["t_tok"]["sweep"] == [min(inputs), max(inputs)] == [0.042, 10.0]            # the sweep is the cheapest and the dearest of them


def test_a_version_1_0_constants_file_is_refused_with_a_clear_message(paths):  # a version 1.0 constants file is refused with a clear message
    with pytest.raises(ValueError, match="reading_reference"):                 # its reading constants were fallback/fitted pairs
        CostModel(V10, paths["tables"], paths["cal"])                          # built from the old file


def test_version_1_1_changes_only_the_reading_block_of_version_1_0():                                   # version 1.1 changes only the reading block of version 1.0
    old, new = json.load(open(V10, encoding="utf-8")), json.load(open(CONSTANTS, encoding="utf-8"))     # both files
    assert (old["version"], new["version"]) == ("v1.0", "v1.1")                                         # their versions
    reading = {"a", "b_vs", "b_hh", "t_tok", "words_per_minute", "words_per_token", "min_readings_for_fit"}  # the constants that belonged to the reading study or its fallback
    shared_old = {k: v for k, v in old["constants"].items() if k not in reading}                        # every other constant, in v1.0
    shared_new = {k: v for k, v in new["constants"].items() if k not in reading}                        # and in v1.1
    assert shared_old == shared_new                                                                     # are identical
    assert old["verify_check"] == new["verify_check"] and old["effort_units"] == new["effort_units"]    # so are the user-check size and the effort-unit map


def test_the_default_constants_file_is_version_1_1(paths):                                              # the default constants file is version 1.1
    assert DEFAULT_CONSTANTS.name == "constants_v1.1.json" and DEFAULT_CONSTANTS.resolve() == CONSTANTS.resolve()  # the default path and the one the tests use are the same file
    assert CostModel(None, paths["tables"], paths["cal"]).label == "v1.1-R2"                            # None as the path means the default


def test_expected_cost_is_runtime_under_belief_plus_reading_plus_traffic(paths):                # expected cost: runtime under the belief + reading + traffic
    m = model(paths)                                                                            # R2
    dns_belief = np.zeros(N)                                                                    # all belief on the first fault, a DNS fault
    dns_belief[0] = 1.0                                                                         # certain
    other = np.zeros(N)                                                                         # all belief on the last fault
    other[-1] = 1.0                                                                             # certain
    traffic = 8.0 / 1e9 * 90 * 4                                                                # lambda_U x bytes x hops for dig_name
    assert m.expected_test_cost("dig_name", dns_belief) == pytest.approx(3.0 + 2.24 + traffic)  # slow lookup under a DNS fault
    assert m.expected_test_cost("dig_name", other) == pytest.approx(1.0 + 2.24 + traffic)       # quick lookup elsewhere
    mixed = 0.5 * dns_belief + 0.5 * other                                                      # half and half
    assert m.expected_test_cost("dig_name", mixed) == pytest.approx(2.0 + 2.24 + traffic)       # the expectation under the belief


def test_priced_traffic_is_eight_over_nominal_capacity_per_byte_hop(paths):  # traffic is priced at 8 / C_nom per byte-hop
    m = model(paths)                                                         # C_nom = 1 Gbit/s
    assert m.traffic_cost(1000, 5) == pytest.approx(1000 * 5 * 8.0 / 1e9)    # 4e-5 s
    assert m.traffic_cost(0, 7) == 0.0                                       # local inspections cost nothing


def test_cap_removes_fast_senders_and_a_looser_cap_restores_them(paths):                        # the cap removes fast senders, and a looser cap restores them
    m = model(paths)                                                                            # cap = 1 percent of 1 Gbit/s = 10 Mbit/s
    assert m.sending_rate_bps("curl_web") == pytest.approx(40e6)                                # 5 MB over 1 s
    assert [m.allowed(t) for t in ("dig_name", "ping_web", "curl_web")] == [True, True, False]  # the download is removed
    loose = model(paths, overrides={"cap_fraction": 0.1})                                       # a 100 Mbit/s cap
    assert loose.allowed("curl_web")                                                            # now allowed


def test_charged_test_cost_uses_the_realised_seconds(paths):                              # charged test cost uses the realised seconds
    m = model(paths)                                                                      # R2
    result = ToolResult("dig_name", "pc", "out", 7.5, 12, 120, 90, 4, "timeout", True)    # this run took 7.5 s
    assert m.charged_test_cost(result) == pytest.approx(7.5 + 2.24 + 8.0 / 1e9 * 90 * 4)  # seconds + R + priced traffic


def test_charged_repair_cost_adds_repair_wait_and_verification(paths):                        # charged repair cost: repair + wait + verification
    m = model(paths)                                                                          # R2
    r = RepairResult("repair_x", "h", 3.0, True, True, 10.0, True, (), ())                    # 3 s repair, 10 s wait
    verify_reading = 1.2 + 0.08 * 6 + 0.08 * math.log2(6)                                     # the user-check output: 6 lines, 6 labels
    assert m.charged_repair_cost(r, 1.5) == pytest.approx(3.0 + 10.0 + 1.5 + verify_reading)  # x_run + T_settle + c(verify)
    repair_part, verify_part = m.repair_cost_parts(r, 1.5)                                    # the same, split
    assert (repair_part, verify_part) == pytest.approx((13.0, 1.5 + verify_reading))          # for the step log


def test_agent_cost_is_cpu_for_bayesian_arms(paths):        # agent cost is CPU time for Bayesian arms
    m = model(paths)                                        # frozen constants
    assert m.agent_cost(0, 0, 0.004, "none") == 0.004       # measured CPU seconds
    assert m.agent_cost(0, 0, 0.004, "") == 0.004           # empty provider means the same


def test_agent_cost_converts_tokens_at_a_dated_price(paths, tmp_path):                                  # tokens are converted at a dated price
    def price(raw):                                                                                     # fill one provider's price list
        raw["providers"]["anthropic"].update({"usd_per_mtok_in": 3.0, "usd_per_mtok_out": 15.0, "price_date": "2026-10-14"})  # test numbers
    m = CostModel(constants_with(tmp_path, price), paths["tables"], paths["cal"])                       # model with a priced provider
    usd = (2_000_000 * 3.0 + 100_000 * 15.0) / 1e6                                                      # 6 + 1.5 USD
    assert m.agent_cost(2_000_000, 100_000, 0.0, "anthropic") == pytest.approx(usd / 50.0 * 3600.0)     # at 50 USD per operator hour


def test_agent_cost_refuses_to_guess_a_missing_price(paths):  # a missing price is refused, never guessed
    m = model(paths)                                          # the frozen constants leave prices null
    with pytest.raises(ValueError, match="no price"):         # never invent a price
        m.agent_cost(10, 10, 0.0, "anthropic")                # unpriced provider
    with pytest.raises(KeyError):                             # not a provider at all
        m.agent_cost(10, 10, 0.0, "nobody")                   # unknown name


def test_fixed_tau_is_the_number_asked_for(paths):          # a fixed tau is the number asked for
    m = model(paths)                                        # any model
    assert m.tau(MUST_FAULTS[0], "0.9") == 0.9              # fixed
    assert m.tau(MUST_FAULTS[5], "0.95") == 0.95            # the same for every repair
    for bad in ("0", "1.5", "abc"):                         # nonsense thresholds
        with pytest.raises(ValueError):                     # refused
            m.tau(MUST_FAULTS[0], bad)                      # bad spec


def test_schedule_tau_follows_the_formula_and_is_clipped(paths, tmp_path):                              # the schedule follows the formula and is clipped
    m = model(paths)                                                                                    # c_wrong = 100 s for every repair
    assert m.c_ref == pytest.approx((1.0 * 6 / 9 + 3.0 * 3 / 9 + 2.24 + 2.0 + 1.2 + 0.8 + 0.08 * math.log2(3)) / 2, abs=1e-3)  # median of the two allowed tools
    assert m.tau(MUST_FAULTS[0], "schedule") == pytest.approx(tau_from_costs(m.c_ref, 100.0, 0.70, 0.99))  # 1 - c_ref / c_wrong
    cal = tiny_calibration()                                                                            # vary c_wrong
    cal["c_wrong_s"][MUST_FAULTS[0]] = m.c_ref * 1.5                                                    # a cheap mistake: 1 - 1/1.5 = 0.33
    cal["c_wrong_s"][MUST_FAULTS[1]] = 1e9                                                              # a catastrophic mistake: 1 - tiny
    m2 = CostModel(CONSTANTS, paths["tables"], write(tmp_path / "cal2.json", cal))                      # model with those numbers
    assert m2.tau(MUST_FAULTS[0], "schedule") == 0.70                                                   # clipped from below
    assert m2.tau(MUST_FAULTS[1], "schedule") == 0.99                                                   # clipped from above


def test_schedule_tau_needs_a_calibration_and_a_measured_cost(paths, tmp_path):    # the schedule needs a calibration and a measured cost
    bare = CostModel(CONSTANTS, paths["tables"])                                   # no calibration file
    with pytest.raises(RuntimeError, match="calibration"):                         # nothing to base the schedule on
        bare.tau(MUST_FAULTS[0], "schedule")                                       # asks for the schedule
    cal = tiny_calibration()                                                       # a calibration with a hole
    cal["c_wrong_s"][MUST_FAULTS[2]] = None                                        # no wrong-repair data for this repair
    m = CostModel(CONSTANTS, paths["tables"], write(tmp_path / "cal3.json", cal))  # model with the hole
    with pytest.raises(KeyError, match="c_wrong_s"):                               # fail loudly, never guess
        m.tau(MUST_FAULTS[2], "schedule")                                          # the hole


def test_calibration_lookups(paths):                        # calibration lookups
    m = model(paths)                                        # tiny calibration
    assert m.t_settle(MUST_FAULTS[0]) == 10.0               # T_settle
    assert m.c_dmg(MUST_FAULTS[0]) == 30.0                  # clean-up time
    assert m.verify_seconds_median == 1.5                   # median verification


def test_verify_fail_vector_applies_smoothing(paths):                                                   # verification-failure rates use smoothing
    m = model(paths)                                                                                    # smoothing 0.5 pseudo-counts per outcome
    v = m.verify_fail_vector(MUST_FAULTS[0])                                                            # P(verification fails | true fault f, repair of fault 0)
    assert v[0] == pytest.approx(smoothed_rate(1, 5, 0.5))                                              # (1 + 0.5) / (5 + 1) = 0.25
    assert v[1] == pytest.approx(4.5 / 5.0)                                                             # (4 + 0.5) / (4 + 1) = 0.9
    assert v[2] == pytest.approx(0.5)                                                                   # never measured: uninformative
    raw = CostModel(CONSTANTS, paths["tables"], paths["cal"], overrides={"verify_fail_smoothing": 0.0})  # raw rates
    assert raw.verify_fail_vector(MUST_FAULTS[0])[:2] == pytest.approx([0.2, 1.0])                      # 1/5 and 4/4


def test_effort_units_change_planning_costs_only(paths):                                                # effort units change planning costs only
    m = model(paths, use_effort_units=True)                                                             # the agent believes the work plan's costs
    b = np.full(N, 1.0 / N)                                                                             # any belief
    assert [m.expected_test_cost(t, b) for t in ("dig_name", "ping_web", "curl_web")] == [1.0, 1.0, 3.0]  # the documented map
    assert m.expected_test_cost("dig_name", np.eye(N)[0]) == 1.0                                        # independent of the belief
    result = ToolResult("dig_name", "pc", "out", 7.5, 12, 120, 90, 4, "timeout", True)                  # a realised run
    assert m.charged_test_cost(result) == pytest.approx(7.5 + 2.24 + 8.0 / 1e9 * 90 * 4)                # still scored in measured seconds
    assert m.label.endswith("-units")                                                                   # the label says so


def test_charge_effort_units_scores_in_units_too(paths):                                  # effort units can also score the incident
    m = model(paths, use_effort_units=True, charge_effort_units=True)                     # scored in units as well
    result = ToolResult("curl_web", "pc", "out", 7.5, 8, 80, 5_000_000, 4, "slow", True)  # a realised run
    assert m.charged_test_cost(result) == 3.0                                             # the work plan's cost of the nearest taxonomy entry (iperf3)


def test_effort_units_cover_all_fifteen_tools():                                                        # the effort-unit map covers all fifteen tools
    raw = json.load(open(CONSTANTS, encoding="utf-8"))                                                  # frozen constants
    tools = ["dig_name", "dig_server", "resolv_conf", "curl_web", "ping_web", "ping_gateway", "route_default", "traceroute_web",  # DESIGN 4
             "mtr_web", "nstat_pc", "ospf_neighbors_path", "routes_path", "link_counters_path", "tc_services", "named_status"]  # the 15 tools
    units = raw["effort_units"]                                                                         # the map and the taxonomy
    for t in tools:                                                                                     # each of our tools
        entry = units["map"][t]                                                                         # its assignment
        assert entry["units"] == units["taxonomy_units"][entry["nearest"]]                              # units are those of the taxonomy entry it points at
        assert 1 <= entry["units"] <= 5                                                                 # the work plan's scale


def test_overrides_replace_constants_and_unknown_names_fail(paths):  # overrides replace constants, and unknown names fail
    m = model(paths, overrides={"omega": 0.1, "T_h_s": 300})         # a sensitivity run
    assert (m.omega, m.t_h_s) == (0.1, 300.0)                        # applied
    assert m.label == "v1.1-R2-sweep"                                # labelled as a sweep
    with pytest.raises(KeyError, match="unknown constants"):         # typo protection
        model(paths, overrides={"omegaa": 1})                        # not a constant


def test_loop_limits_come_from_the_constants(paths):                           # loop limits come from the constants
    m = model(paths)                                                           # frozen values
    assert (m.k_max, m.j_max, m.eig_min_bits) == (20, 3, 0.01)                 # DESIGN 7.1
    assert (m.tau_lo, m.tau_hi, m.t_h_s, m.omega) == (0.70, 0.99, 900.0, 1.0)  # DESIGN 6.5 and 6.6


def test_default_label_is_version_and_reading_variant(paths):  # the default label is version and reading variant
    assert model(paths).label == "v1.1-R2"                     # the example in contracts.IncidentResult
    assert model(paths, reading="R3").label == "v1.1-R3"       # R3 variant


def test_unknown_reading_variant_is_refused(paths):         # an unknown reading variant is refused
    with pytest.raises(ValueError, match="R2"):             # only R2 and R3 exist
        model(paths, reading="R4")                          # not a variant


def test_tables_must_use_the_contract_fault_order(paths, tmp_path):        # the contract's fault order is required
    t = tiny_tables()                                                      # a copy
    t["faults"] = list(reversed(MUST_FAULTS))                              # same names, other order
    with pytest.raises(ValueError, match="MUST_FAULTS"):                   # belief vectors would be misindexed
        CostModel(CONSTANTS, write(tmp_path / "t.json", t), paths["cal"])  # refused


def test_likelihood_columns_must_be_distributions(paths, tmp_path):        # likelihood columns must be distributions
    t = tiny_tables()                                                      # a copy
    t["tools"]["ping_web"]["p"][0][0] = 0.5                                # column 0 now sums to 0.6
    with pytest.raises(ValueError, match="sum to 1"):                      # refused
        CostModel(CONSTANTS, write(tmp_path / "t.json", t), paths["cal"])  # bad table


def test_a_fault_without_runs_gets_the_tools_median_and_a_warning(paths, tmp_path, caplog):       # a fault without runs gets the tool's median and a warning
    t = tiny_tables()                                                                             # a copy
    del t["runtime_median_s"]["dig_name"][MUST_FAULTS[0]]                                         # no run of dig_name under the first fault
    with caplog.at_level(logging.WARNING, logger="cost.model"):                                   # capture warnings
        m = CostModel(CONSTANTS, write(tmp_path / "t.json", t), paths["cal"])                     # build
    assert any("no runtime median" in r.getMessage() for r in caplog.records)                     # said so
    b = np.zeros(N)                                                                               # all belief on the fault with the gap
    b[0] = 1.0                                                                                    # certain
    assert m.expected_test_cost("dig_name", b) == pytest.approx(1.0 + 2.24 + 8.0 / 1e9 * 90 * 4)  # the median of the others (1.0 s)


def test_likelihood_accessors(paths):                             # likelihood accessors
    m = model(paths)                                              # tiny world
    assert m.tools == ("dig_name", "ping_web", "curl_web")        # table order
    assert m.labels("ping_web") == ("ok", "loss", "unreachable")  # ok first
    assert m.likelihood("dig_name").shape == (2, N)               # labels x faults
    assert m.ticket_labels == ("dns_fail", "slow")                # complaint labels
    assert m.ticket_likelihood.shape == (2, N)                    # labels x faults
