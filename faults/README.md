# faults/ — Yuba

Break the campus network on purpose, record exactly what was broken, undo it, and prove the network is
healthy again. Everything runs against one NIKA `campus_lan -s s` session (`--session <id>`); no NIKA file is edited.

| File | What it does |
|---|---|
| `sampler.py` | `InstanceSpec`, `make_instance(fault_id, seed)`, `bank_plan()`: which incident, where, how severe, for which ticket PC |
| `inject.py` | `inject(lab, spec)`, `ticket(lab, pc)`, `n_users(lab)`, `artifact_present(lab, spec)`: break, confirm, read what the user sees |
| `reset.py` | `reset(lab, gt)`, `reset_report(lab, gt)`, `fresh_session(old_id)`: undo, restart relays, wait for the health probe |
| `nika_proxy.py` | run by **NIKA's** interpreter: `loss`, `discover`, `qdisc`, `remove`, `remove_all` on NIKA's hidden cable proxy |
| `__main__.py` | command line: `plan`, `inject`, `reset`, `selftest` |

## How to run (one command each, from the repository root)

```shell
uv run python -m faults plan                                          # the E1 plan, 60 instances (no lab needed)
uv run python -m faults inject dns_service_down --seed 0 --session S  # break the lab with that incident and leave it broken
uv run python -m faults reset --session S                             # undo whatever is found; prints "healthy: True"
uv run python -m faults selftest --session S --repeat 3               # acceptance test, writes results/faults_selftest.csv
uv run pytest tests/test_faults_sampler.py tests/test_faults_parsers.py tests/test_faults_flow.py tests/test_faults_inject.py   # offline tests
uv run pytest -m live --session S tests/test_faults_live.py           # live smoke test: inject, see, reset
```

`S` is the NIKA session id (`nika session ps`). The self-test runs, for each fault, the first `--repeat` **tuning
instances of `bank_plan()`** (balanced over severities, places and PCs); `--instances scoring` runs the scoring ones
and `--instances seeds --seed-start 0` the literal seeds 0, 1, 2. It saves each row as soon as it is done, details go to
`results/raw/faults_selftest.log` (ignored by git), and `--faults a,b --append` reruns single faults, replacing only their rows.

## Python interface

```python
from faults.sampler import make_instance, bank_plan      # (fault_id, seed) -> InstanceSpec;  () -> list[InstanceSpec]
from faults.inject import inject, ticket, n_users        # inject(lab, spec) -> GroundTruth;  ticket(lab, pc) -> UserCheck | None
from faults.reset import reset, fresh_session            # reset(lab, gt | None) -> bool;  fresh_session(old_id | None) -> new id
```

* `inject` first calls `lab.harden()` (every PC must report True) and `lab.probe()` (the lab must be healthy), then
  injects, then waits until the fault's own **artifact** is confirmed (table below) and, for cable faults, until OSPF
  has re-formed after the splice. `GroundTruth.injected_at` is the time of that last confirmation. On any failure it
  reverses what it may have left (`reset(lab, None)`) and raises `InjectError`.
* `ticket(lab, pc)` is the first abnormal user check out of up to 5, 2 s apart; `None` means the fault is invisible.
* `n_users(lab)` counts the PCs whose user check fails now. `n_users(lab, ticket)` also counts the ticket PC without
  asking it again. Use it when you have a ticket: an intermittent fault (random loss) can look fine on the next look,
  and the plain call then says 0 users for an incident that produced a ticket (it did, on `netem_random_loss` 10 %). The E1 campaign and the live environment call it with the ticket since 2026-12-05, so a visible incident has at least 1 user
  (DEVIATIONS 27); three bank instances recorded before that carry a corrected line.
* `reset(lab, gt)` reverses the fault named in `gt`, restarts `dhcrelay` on both distribution routers, then polls until
  `lab.probe()` is all True (about 90 s at most; the slow user checks run only once the cheap items pass, so the time to
  heal is measured to a few seconds). `gt=None` runs every reversal that finds something. If the targeted reversal is not
  enough it sweeps once more before giving up. `reset_report` returns the same with the evidence.
* `fresh_session(old)` closes `old` (only that one), runs `nika env run campus_lan -s s`, hardens the new lab, waits
  for the health probe and returns the new session id.

## The nine faults, as implemented

PC = the ticket PC, drawn uniformly. "Place" is what the sampler draws from (DESIGN 3.3 and 3.4).

| Fault | Injected by | Place | Severity | What the injection does | Artifact checked | Reversal |
|---|---|---|---|---|---|---|
| `dns_service_down` | NIKA | `dns_server` | – | `pkill -9 named` | `pgrep named` finds nothing | `systemctl restart named` |
| `host_incorrect_dns` | NIKA | PC | – | `/etc/resolv.conf` becomes `nameserver 192.0.2.1` | resolv.conf has 192.0.2.1, not 10.200.0.2 | rewrite `nameserver 10.200.0.2`, delete NIKA's `.nika_bak` |
| `dns_lookup_latency` | NIKA | `dns_server` | 500, 1000, 2000 ms | `tc qdisc add dev eth0 root netem delay N` | `tc qdisc show` delay equals N | `tc qdisc del dev eth0 root`; resolv.conf of both PCs |
| `netem_random_loss` (own) | `nika_proxy.py loss` | one of the two links below, per PC | 10, 20, 30 % | NIKA's hidden cable proxy with `netem loss P%` toward the PC | exactly one proxy, its qdisc says `loss P%` | `nika_proxy.py remove` |
| `link_packet_corruption` | NIKA | same links | 10, 20, 30 % | same proxy with `netem corrupt P%` | proxy qdisc says `corrupt P%` | `nika_proxy.py remove` |
| `ospf_neighbor_missing` | NIKA | the PC's distribution router or its core router | – | `network` lines of `frr.conf` commented out (`frr.conf.bak` kept), FRR restarted | `# network` lines in the file and fewer Full neighbours than designed | `cp frr.conf.bak frr.conf; service frr restart` |
| `host_incorrect_gateway` | NIKA, then `pkill -STOP dhclient` on the PC | PC | – | default route via `x.x.x.254`; the PC's DHCP client is frozen (`params["dhclient"] = "stopped"` in the ground truth) | `ip route show default` goes via `.254`, and `ps` shows dhclient in state T | `pkill -CONT dhclient`, then delete default routes and add the designed gateway |
| `link_capacity_bottleneck` | NIKA | same links | 200, 400, 800 kbit | same proxy with `tbf rate R burst 64kb limit 500kb` | proxy qdisc has `tbf rate R` | `nika_proxy.py remove` |
| `incast_traffic_network_limitation` | NIKA | `load_balancer` | 100, 300 ms | `netem delay D` and a `tbf` of 256 kbit on eth0 | delay equals D and a `tbf` is present | `pkill iperf3` (PCs, load balancer); `tc qdisc del dev eth0 root` |

**Why `host_incorrect_gateway` freezes the DHCP client (and no other fault does).** Left alone, `dhclient`'s lease handling removes the
injected default route and puts the real one back within about a minute (the tools stream saw 42 to 55 s after injection), so
the fault would heal itself. NIKA's injector re-adds the PC's address without a lifetime, so for this fault the address cannot
expire while `dhclient` is stopped: the PC then behaves like a host configured by hand with a wrong gateway, which is what the
fault is meant to model. Every other fault keeps the leased address (`valid_lft` is about 30 s), which would expire if the client
were stopped, so they never freeze it. `inject` stops the client after NIKA's injection and its artifact check, and fails the
injection when `ps -o stat= -C dhclient` does not show state `T`. `reset` resumes any stopped client first (for this fault, and in
the `gt=None` sweep whenever one is found), then restores the route. The self-test checks this fault for persistence over 90 s
instead of 30 s (column `persisted_30s` of the CSV keeps its name).

The links of the cable faults are `lab.PATH_LINKS[pc][1:]`: for `pc_1` `router_core_3` eth0 (core_1 to core_3) or `server_access_router`
eth7 (core_3 to the server router), for `pc_2` `router_core_3` eth1 or `server_access_router` eth7. They act on frames
leaving the proxy toward the peer of the endpoint, i.e. from the server side toward the PC, so downloads suffer. The
`server_access_router` link is shared by both PCs (both are hurt); the core_3 links hurt one PC only. No cable fault touches a
distribution router: NIKA's splice there kills the DHCP relay (DESIGN 3.2).

## Instances and the E1 plan

`make_instance(fault_id, seed)` draws one uniform combination (ticket PC, place, severity) from
`numpy.random.default_rng([crc32(fault_id), seed])`: the same pair always gives the same incident (with the numpy of `uv.lock`).
Tuning seeds are 0 to 999, scoring seeds 1000 and up, healthy seeds 2000 and up.

**Instance id** = the DATA.md format `<fault_id>__<ticket_pc>__<host>-<intf>__<severity>` **plus `__<seed>`**, for example
`link_capacity_bottleneck__pc_2_1_1_1__server_access_router-eth7__400kbit__0`. The interface part is empty for non-link faults
(`dns_server-`), the severity is `none` when the fault has none, a healthy instance is `healthy__<seed>`. The seed is added because five
faults have fewer than six distinct (PC, place, severity) combinations (2, 2, 2, 4 and 4), so ids without it cannot be unique, and a
campaign keyed by `instance_id` (tools/bank.py resumes that way) would merge or skip instances. **DATA.md should say so.**

**`bank_plan()`** gives each fault 3 tuning and 3 scoring instances, then 6 healthy ones, fault by fault in the `contracts.MUST_FAULTS`
order (E1 order). It first chooses the combinations, then the smallest seed of the split that draws each one. A combination is
chosen greedily by: (1) not used yet by this fault; (2) levels of PC, place and severity least used in this split; (3) least used in
both splits; (4) level pairs least used, so a PC is not always tied to the same link; (5) fixed order. Checked by
`tests/test_faults_sampler.py`: inside each split every level of ticket PC, place and severity appears as evenly as the sets allow
(counts differ by at most one); over a fault's six instances every PC and place appears 3 times and every severity twice (three times
for a two-level severity); both places of each PC are used; no combination is repeated while an unused one exists. `plan` prints it.

**Acceptance test result** (`results/faults_selftest.csv`, 27 rows = 9 faults x 3, session 20261014-155416-7f94b1): every fault injected, visible to the
user check, still visible after 30 s and reset to a healthy network in 3 of 3 runs. `host_incorrect_gateway` reached 3 of 3 after the
`dhclient` freeze (DEVIATIONS 11; the first pass had 2 of 3 persisting, see `results/raw/faults_selftest.log`).

**A command that did not run.** `lab.exec_failure` decides when a docker exec did not run (timeout, exit 125, 126 or 127, a docker or shell
error line). `ticket`, `n_users`, `reset`'s polling and the health probe then raise or report `lab.ExecFailure` instead of reading the empty
output as a healthy network (DEVIATIONS 29). A live check of 12 incidents on 2026-12-05 (four faults, arms A, B and E, `results/live_check_20261205/`) ran with the changed code: 12 restored, no measurement failure, `n_users` at least 1 on every row. No command failed during it, so the retry itself was not triggered on the live network; that branch is tested against stubs (DEVIATIONS 32).
