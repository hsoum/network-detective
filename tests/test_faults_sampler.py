"""Offline tests of the incident sampler: determinism, coverage, seed ranges, locations, severities, plan balance."""
import collections                                                   # count how often each level appears in a plan
import pytest                                                        # raises() for the refused inputs
from contracts import MUST_FAULTS                                    # the 9 Must faults
from lab import PCS, PATH_LINKS                                      # the intended design the sampler draws from
from faults.sampler import (InstanceSpec, make_instance, bank_plan, SEVERITY, LINK_FAULTS,  # the code under test
                            SCORING_MIN, HEALTHY_MIN, _combos, _locations)  # seed boundaries and two helpers

SEEDS = range(0, 300)                                                # enough seeds that every combination of every fault is drawn many times
DESIGN_SEVERITIES = {                                                # DESIGN section 3.3, written out again here so a typo in the sampler is caught
    "dns_lookup_latency": {"500", "1000", "2000"},                   # delay_ms on the DNS server
    "netem_random_loss": {"10", "20", "30"},                         # loss percent
    "link_packet_corruption": {"10", "20", "30"},                    # corruption percent
    "link_capacity_bottleneck": {"200kbit", "400kbit", "800kbit"},   # token-bucket rate
    "incast_traffic_network_limitation": {"100", "300"},             # delay_ms on the load balancer
}                                                                    # end of the table
NIKA_KEYS = {                                                        # the --set keys each NIKA fault needs, from the NIKA brief (docs/RECON.md)
    "dns_service_down": {"host_name"},                               # kill named
    "host_incorrect_dns": {"host_name"},                             # wrong resolver on the PC
    "dns_lookup_latency": {"host_name", "delay_ms"},                 # delay on the DNS server
    "link_packet_corruption": {"host_name", "intf_name", "corruption_percentage"},  # corrupt frames on a cable
    "ospf_neighbor_missing": {"host_name"},                          # comment out the network lines
    "host_incorrect_gateway": {"host_name"},                         # wrong default route
    "link_capacity_bottleneck": {"host_name", "intf_name", "rate"},  # token bucket on a cable
    "incast_traffic_network_limitation": {"host_name", "delay_ms"},  # delay and rate cap on the load balancer
}                                                                    # end of the table


def test_same_fault_and_seed_give_the_same_incident():               # the sampler is a pure function of its inputs
    for fault in MUST_FAULTS:                                        # every fault
        for seed in (0, 1, 7, 999, 1000, 1500):                      # tuning and scoring seeds
            assert make_instance(fault, seed) == make_instance(fault, seed)  # drawn twice, equal


def test_every_combination_can_be_drawn():                           # different seeds explore every incident the fault can be
    for fault in MUST_FAULTS:                                        # every fault
        drawn = {make_instance(fault, s).instance_id.rsplit("__", 1)[0] for s in SEEDS}  # ids without their seed: who, where, how severe
        assert len(drawn) == len(_combos(fault))                     # 300 seeds reach all of them (2 to 12 per fault)


def test_split_follows_the_seed():                                   # tuning below 1000, scoring from 1000, healthy from 2000
    assert make_instance("dns_service_down", 0).split == "tuning"    # first tuning seed
    assert make_instance("dns_service_down", SCORING_MIN - 1).split == "tuning"  # last tuning seed
    assert make_instance("dns_service_down", SCORING_MIN).split == "scoring"  # first scoring seed
    assert make_instance("healthy", HEALTHY_MIN).split == "healthy"  # first healthy seed


def test_refused_inputs():                                           # wrong names and seeds fail loudly instead of being guessed
    with pytest.raises(ValueError):                                  # unknown fault
        make_instance("not_a_fault", 0)                              # not one of the Must faults
    with pytest.raises(ValueError):                                  # negative seed
        make_instance("dns_service_down", -1)                        # seeds start at zero
    with pytest.raises(ValueError):                                  # healthy seed in the tuning range
        make_instance("healthy", 5)                                  # would collide with tuning seeds


def test_dns_faults_go_on_the_dns_server():                          # DESIGN 3.3: location dns_server
    for fault in ("dns_service_down", "dns_lookup_latency"):         # the two DNS faults
        for seed in SEEDS:                                           # many draws
            assert make_instance(fault, seed).host == "dns_server"   # never anywhere else


def test_host_faults_go_on_the_ticket_pc():                          # DESIGN 3.3: location ticket PC
    for fault in ("host_incorrect_dns", "host_incorrect_gateway"):   # the two host faults
        for seed in SEEDS:                                           # many draws
            spec = make_instance(fault, seed)                        # one incident
            assert spec.host == spec.ticket_pc                       # the PC that reports the problem is the PC that is broken


def test_incast_goes_on_the_load_balancer():                         # DESIGN 3.3: location load_balancer
    for seed in SEEDS:                                               # many draws
        assert make_instance("incast_traffic_network_limitation", seed).host == "load_balancer"  # never anywhere else


def test_link_faults_sit_on_the_last_two_links_of_the_path():        # DESIGN 3.4, never on a distribution router
    for fault in LINK_FAULTS:                                        # loss, corruption, bottleneck
        for seed in SEEDS:                                           # many draws
            spec = make_instance(fault, seed)                        # one incident
            assert (spec.host, spec.intf) in PATH_LINKS[spec.ticket_pc][1:]  # one of the two core/server links of this PC's path
            assert not spec.host.startswith("router_dist")           # a distribution router would kill the DHCP relay (DESIGN 3.2)
            assert spec.intf.startswith("eth")                       # a real interface name


def test_ospf_fault_sits_on_a_path_router():                         # DESIGN 3.4: the distribution router or the core router of the PC
    for seed in SEEDS:                                               # many draws
        spec = make_instance("ospf_neighbor_missing", seed)          # one incident
        assert spec.host in (PCS[spec.ticket_pc]["dist"], PCS[spec.ticket_pc]["core"])  # nowhere else
        assert spec.intf == ""                                       # not a link fault


def test_severities_are_exactly_the_design_table():                  # DESIGN 3.3, severity column
    for fault, allowed in DESIGN_SEVERITIES.items():                 # each fault that has a severity
        name = SEVERITY[fault][0]                                    # the parameter that carries it
        seen = {make_instance(fault, s).params[name] for s in SEEDS}  # every value drawn in 300 seeds
        assert seen == allowed                                       # all of them, and nothing else
    for fault in ("dns_service_down", "host_incorrect_dns", "ospf_neighbor_missing", "host_incorrect_gateway"):  # no severity
        assert fault not in SEVERITY                                 # they have none


def test_nika_parameter_keys():                                      # the --set keys NIKA understands
    for fault, keys in NIKA_KEYS.items():                            # each NIKA fault
        for seed in (0, 1, 2, 3):                                    # a few draws
            assert set(make_instance(fault, seed).params) == keys    # exactly the keys NIKA needs
    for seed in (0, 1, 2, 3):                                        # our own loss fault
        spec = make_instance("netem_random_loss", seed)              # one incident
        assert set(spec.params) == {"loss_pct"}                      # host and interface travel in the record, not in params
        assert spec.host and spec.intf                               # and they are set


def test_all_parameter_values_are_text():                            # lab.inject() builds "--set key=value" strings
    for fault in MUST_FAULTS:                                        # every fault
        for seed in (0, 1, 2, 3):                                    # a few draws
            assert all(isinstance(v, str) for v in make_instance(fault, seed).params.values())  # no ints


def test_healthy_instance_breaks_nothing():                          # the control group
    spec = make_instance("healthy", HEALTHY_MIN + 3)                 # one healthy instance
    assert (spec.host, spec.intf, spec.params) == ("", "", {})       # nowhere, nothing
    assert spec.ticket_pc in PCS                                     # but the user still has a PC
    assert spec.instance_id == "healthy__2003"                       # DATA.md: healthy__<n>, with n = the seed


def test_instance_id_format():                                       # DATA.md: <fault>__<pc>__<host>-<intf>__<severity>, plus the seed
    link = InstanceSpec("link_capacity_bottleneck", 1003, "scoring", "pc_1_1_1_1", "router_core_3", "eth0",  # a link fault built by hand: fault, seed, split, PC, host, interface
                        {"host_name": "router_core_3", "intf_name": "eth0", "rate": "400kbit"})  # a link fault by hand
    assert link.instance_id == "link_capacity_bottleneck__pc_1_1_1_1__router_core_3-eth0__400kbit__1003"  # spelled out
    delay = InstanceSpec("dns_lookup_latency", 2, "tuning", "pc_2_1_1_1", "dns_server", "",  # a fault with a severity but no interface, built by hand
                         {"host_name": "dns_server", "delay_ms": "1000"})  # a fault with severity but no interface
    assert delay.instance_id == "dns_lookup_latency__pc_2_1_1_1__dns_server-__1000ms__2"  # empty interface keeps its dash
    plain = InstanceSpec("dns_service_down", 0, "tuning", "pc_1_1_1_1", "dns_server", "", {"host_name": "dns_server"})  # no severity
    assert plain.instance_id == "dns_service_down__pc_1_1_1_1__dns_server-__none__0"  # "none" stands for no severity
    loss = InstanceSpec("netem_random_loss", 5, "tuning", "pc_1_1_1_1", "router_core_3", "eth0", {"loss_pct": "10"})  # our own fault
    assert loss.instance_id == "netem_random_loss__pc_1_1_1_1__router_core_3-eth0__10pct__5"  # percent shown as pct


def test_instance_ids_are_unique_per_fault_and_seed():               # a campaign keyed by instance_id must never merge two incidents
    ids = [make_instance(f, s).instance_id for f in MUST_FAULTS for s in range(0, 40)]  # 360 incidents
    assert len(ids) == len(set(ids))                                 # no two share an id


def test_plan_has_the_promised_shape():                              # 9 faults x (3 tuning + 3 scoring) + 6 healthy
    plan = bank_plan()                                               # defaults
    assert len(plan) == 9 * 6 + 6                                    # 60 instances
    assert {s.fault_id for s in plan} == set(MUST_FAULTS) | {"healthy"}  # every Must fault is covered
    for fault in MUST_FAULTS:                                        # per fault
        splits = collections.Counter(s.split for s in plan if s.fault_id == fault)  # how many in each split
        assert splits == {"tuning": 3, "scoring": 3}                 # three each
    assert sum(s.split == "healthy" for s in plan) == 6              # the control group
    assert [s.fault_id for s in plan[:6]] == ["dns_service_down"] * 6  # E1 order: fault by fault, in the contracts order
    assert plan[-1].fault_id == "healthy"                            # healthy last


def test_plan_ids_are_unique_and_seed_ranges_are_respected():        # no tuning/scoring overlap
    plan = bank_plan()                                               # defaults
    assert len({s.instance_id for s in plan}) == len(plan)           # unique ids
    for s in plan:                                                   # every instance
        if s.split == "tuning":                                      # tuning seeds 0-999
            assert 0 <= s.seed < SCORING_MIN                         # in range
        elif s.split == "scoring":                                   # scoring seeds from 1000
            assert SCORING_MIN <= s.seed < HEALTHY_MIN               # in range, below the healthy seeds
        else:                                                        # healthy seeds from 2000
            assert s.seed >= HEALTHY_MIN                             # in range
        assert s == make_instance(s.fault_id, s.seed)                # the plan only contains what make_instance would draw
    by_seed = collections.Counter((s.fault_id, s.seed) for s in plan)  # (fault, seed) pairs
    assert max(by_seed.values()) == 1                                # no seed is used twice for one fault


def test_plan_is_deterministic():                                    # same call, same plan
    assert bank_plan() == bank_plan()                                # equal lists of records


def _role(spec: InstanceSpec) -> int:                                # which of the fault's places a spec uses: 0 = first, 1 = second
    return _locations(spec.fault_id, spec.ticket_pc).index((spec.host, spec.intf))  # position in the PC's list of places


FACTORS = {"ticket PC": lambda s: s.ticket_pc, "place": _role, "severity": lambda s: s.severity_token}  # what the plan spreads


def test_plan_is_balanced():                                         # "spread over severities and locations as evenly as the sets allow"
    plan = bank_plan()                                               # defaults
    for fault in MUST_FAULTS:                                        # per fault
        six = [s for s in plan if s.fault_id == fault]               # its six instances
        groups = {"all six": (six, 0), "tuning": ([s for s in six if s.split == "tuning"], 1),  # each group with the largest spread allowed:
                  "scoring": ([s for s in six if s.split == "scoring"], 1)}  # perfectly even overall, off by one inside a split of three
        for name, factor in FACTORS.items():                         # ticket PC, place, severity
            levels = {factor(make_instance(fault, seed)) for seed in SEEDS}  # every level this factor can take for this fault
            for group_name, (group, allowed) in groups.items():      # whole fault, then each split
                counts = collections.Counter(factor(s) for s in group)  # instances per level
                spread = [counts.get(level, 0) for level in levels]  # a level nobody uses counts as zero
                assert max(spread) - min(spread) <= allowed, (fault, name, group_name, counts)  # as even as the sets allow


def test_plan_covers_every_ticket_pc_and_every_severity_per_split():  # nothing is missing from a split that could have it
    plan = bank_plan()                                               # defaults
    for fault, allowed in DESIGN_SEVERITIES.items():                 # faults with 3 severity levels must show all three in each split
        if len(allowed) != 3:                                        # incast has only two levels
            continue                                                 # checked below
        for split in ("tuning", "scoring"):                          # each split
            seen = {s.severity_token for s in plan if s.fault_id == fault and s.split == split}  # severities in this split
            assert len(seen) == 3                                    # all three levels
    for fault in MUST_FAULTS:                                        # every fault
        for split in ("tuning", "scoring"):                          # each split
            assert len({s.ticket_pc for s in plan if s.fault_id == fault and s.split == split}) == 2  # both PCs are used


def test_plan_uses_both_places_for_both_pcs():                       # the PC is not always tied to the same link or router
    plan = bank_plan()                                               # defaults
    for fault in LINK_FAULTS + ("ospf_neighbor_missing",):           # faults with two places per PC
        cells = {(s.ticket_pc, _role(s)) for s in plan if s.fault_id == fault}  # (PC, first or second place) over all six instances
        assert len(cells) == 4                                       # both places for both PCs


def test_plan_sizes_can_be_changed():                                # bank_plan(n_tuning, n_scoring, n_healthy)
    plan = bank_plan(n_tuning=2, n_scoring=1, n_healthy=4)           # a smaller campaign
    assert len(plan) == 9 * 3 + 4                                    # 27 fault instances and 4 healthy
    assert sum(s.split == "tuning" for s in plan) == 18              # two per fault
    assert sum(s.split == "scoring" for s in plan) == 9              # one per fault


def test_frozen_plan_has_not_drifted():                              # a guard: instances recorded earlier must still be what bank_plan() returns
    ids = [s.instance_id for s in bank_plan()]                       # all 60 ids
    assert ids[0] == "dns_service_down__pc_1_1_1_1__dns_server-__none__0"  # first instance of E1
    assert ids[3] == "dns_service_down__pc_2_1_1_1__dns_server-__none__1001"  # first scoring instance of the first fault
    assert ids[-1].startswith("healthy__")                           # last instance is a healthy one
    assert len(set(ids)) == 60                                       # and all of them are different
