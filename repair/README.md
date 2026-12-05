# repair/ — Sid Ahmed

Fix the cause the agent picked, then check from a user PC that the service is really back. Also the
repair matrix (E2, the measured side effects of every repair on every fault) and arm B (the decision
tree). Contract: `docs/DESIGN.md` §5, §6.5-6.6, §7.2 (arm B), §8 (E2); records in `contracts.py`.

| File | What it holds |
|---|---|
| `catalog.py` | `REPAIR_NAMES`, `repair(lab, fault_id, ticket_pc, settle_s=None) -> RepairResult`, and `run_repair`, the same call with the extra numbers the matrix writes |
| `verify.py` | `verify(lab, pc)` (the user check) and `new_failures(before, after)` (probe comparison) |
| `matrix.py` | the E2 campaign, `uv run python -m repair.matrix --session S` |
| `arm_b.py` | `train_tree(...)`, `tree_step(...)`, `render(tree)` |
| `proxy_helper.py` | script run by NIKA's own interpreter: looks at cables, removes the first hidden proxy |

## The nine repairs as implemented

Every repair moves the network *toward the intended design* of `lab.py`. It first looks (one or two
commands), changes something only if the look shows a deviation, and reports `changed`. The look is
part of the repair, so its time is part of `seconds`. There is no rollback (DEVIATIONS 6): `undo=()`.

| Repair (fault it targets) | What it looks at | What it changes | `changed` is False when |
|---|---|---|---|
| `dns_service_down` | nothing (the resolver is `dns_server`) | `systemctl restart named && systemctl is-active named` | never: **always acts** |
| `host_incorrect_dns` | `cat /etc/resolv.conf` on the ticket PC | rewrites it to `nameserver 10.200.0.2` | the `nameserver` lines already are exactly `[10.200.0.2]` |
| `dns_lookup_latency` | `tc qdisc show dev eth0` on `dns_server` | `tc qdisc del dev eth0 root` | the root qdisc is `fq_codel`, `noqueue`, `pfifo_fast` or `mq` |
| `netem_random_loss`, `link_packet_corruption`, `link_capacity_bottleneck` (**one shared procedure**) | `proxy_helper.py remove_first` walks `lab.PATH_LINKS[pc]` (all three links, nearest the PC first) and calls NIKA's `discover` on each | removes the first hidden cable proxy it finds, then waits until the two routers it joins have their designed Full OSPF neighbours again (cap 60 s) | none of the three links has a proxy |
| `ospf_neighbor_missing` | per path router (`lab.path_routers(pc)`, in order): commented `# network` lines in `/etc/frr/frr.conf`; if none anywhere: `Full` neighbour count against `lab.OSPF_FULL_NEIGHBOURS` | 1. the first router with commented lines: restore `frr.conf.bak` (or uncomment in place when no clean copy exists) and `service frr restart`; 2. else restart FRR on the path router with the lowest share of its designed neighbours (path order breaks ties); 3. else restart FRR on the ticket PC's distribution router | never: **always acts** |
| `host_incorrect_gateway` | `ip route show default` on the ticket PC | deletes every default route, adds `default via <design gateway> dev eth0` | the only default route already is the design gateway |
| `incast_traffic_network_limitation` | `pgrep -x iperf3` on both PCs and `load_balancer`; `tc qdisc show dev eth0` on `load_balancer` | `pkill -x iperf3` where something ran; removes a non-default root qdisc on `load_balancer` | no `iperf3` anywhere and the default queue on `load_balancer` |

Details that matter when you defend it:

- **`pkill -x`, never `pkill -f`.** `-f` matches the shell that runs the command and kills it (the recon's
  `pkill -f iperf3; echo killed` never printed "killed", RECON §6 item 20).
- **Cable repairs.** NIKA's own `remove` ends with a fixed 60 s wait for BGP sessions
  (`_await_routing_stability`); this lab runs OSPF only, so that wait is a sleep. `proxy_helper.py` replaces it
  (a no-op in the helper) and `catalog.wait_adjacencies` waits instead for what really takes time: the OSPF
  adjacencies of the two routers across the new cable (about 42 s here, probably OSPF's 40 s DR wait timer).
  Without this wait the service is back at once on the two core-to-core links (the ring offers a second path;
  the server-access link has none) but the probe taken right after still sees the adjacency down, and every
  correct cable repair would be scored as "caused a new failure".
  The helper walks the three links in one NIKA process (3.5 s start-up paid once, about 1.8 s per link).
  Why a private copy and not `faults/nika_proxy.py`: that helper takes one link per call (a start-up each) and
  keeps NIKA's 60 s wait. Merging the two is a one-line change in `catalog.replace_faulty_cable` if wanted.
- **`systemctl` in the images is a Python replacement for systemd.** `restart named` works; it is the command
  an operator would type. (In a fresh session the first restart of a *healthy* named leaves the original process
  running next to the new one: no failure, but the cache is not emptied. After that, one process.)

## Settling and verification

`repair(...)` takes `lab.probe()` before the repair, applies it, settles, verifies, takes `lab.probe()` again.

| Mode | How | `settle_seconds` | `service_up` |
|---|---|---|---|
| measure (`settle_s=None`) | user check on the ticket PC, then every 2 s after a failure, until ok or 60 s | wait before the check that passed; 60.0 if it never passed | that last check |
| fixed (`settle_s=x`) | sleep `x`, one check | `x` | that check |

`seconds` is the wall-clock time of the repair itself (look + change; for cables also the OSPF wait). It
excludes the probes and the settling. `new_failures` = probe items True before and False after
(`verify.new_failures`; an item missing from the second probe is not counted).

## How to run

```sh
uv run pytest                                              # offline tests (no Docker, no NIKA)
uv run pytest -m live --session <id> tests/test_repair_live.py -s   # live: each correct repair, wrong repairs
uv run python -m repair.matrix --session <id> --dry-run    # print the planned attempts, touch nothing
uv run python -m repair.matrix --session <id> --only dns_service_down --out results/raw/proof.csv
uv run python -m repair.matrix --session <id>              # the whole E2 campaign -> results/repair_matrix.csv
```

### E2 (`matrix.py`)

For each fault of `faults.sampler.bank_plan()` and its **tuning** instances (3 per fault): the correct repair
5 times (instances 0, 1, 2, 0, 1), each of the 8 wrong repairs once (instance `k mod 3` for the k-th wrong
repair, catalogue order), plus a second run of a wrong pair — on the next instance — if its first run had
`changed=True` or a new failure. One attempt = `faults.inject.inject` → `run_repair` (measure mode) →
`faults.reset.reset` → one CSV row, written at once. Re-running the same command skips every row already in
the file (key: instance, repair, rep), so an interrupted campaign resumes. The first thing a run does is a
full-sweep reset, because `inject()` refuses a lab that is not healthy. If a reset fails, the campaign closes the
session, starts a fresh one with `faults.reset.fresh_session`, **logs its id** and continues there. Three
failed attempts in a row stop the run.

To spread the campaign over several sessions, run one `--only FAULT --out results/raw/repair_matrix_<fault>.csv`
per session and concatenate the files afterwards (same header, no overlap between faults).

Columns are exactly those of `docs/DATA.md`. Three of them need a note:

- `cleanup_seconds` is the duration of `reset()` when the repair left a new failure, else 0. It includes
  reversing the original fault if the repair did not fix it, so it is an upper bound of the time to clear the
  damage alone.
- `rollback_seconds` is always `0.0` and `rollback_ok` always empty: DESIGN §5 has no rollback.
- `verify_seconds` is the duration of the final user check (the one that gave `service_up`).

Reading the CSV (what the cost model and the belief update need):

```python
import pandas as pd
m = pd.read_csv("results/repair_matrix.csv").assign(new=lambda d: d.new_failures.fillna("") != "")
t_settle = m[m.correct].groupby("repair").settle_seconds.quantile(0.95)      # T_settle(r), DESIGN section 5
p_new = m[~m.correct].groupby("repair").new.mean()                           # share of wrong runs that broke something
c_dmg = m[m.new].groupby("repair").cleanup_seconds.mean()                    # upper bound of the clean-up time
p_fail = m.groupby(["fault_id", "repair"]).service_up.apply(lambda s: 1 - s.mean())  # P(verify fails | fault, repair)
```

## Arm B (`arm_b.py`)

```python
tree = train_tree(samples, cost_s, tau)        # samples: [({tool: label, ...}, true_fault), ...]; cost_s: {tool: seconds}
step = tree_step(tree, observed, excluded)     # observed: {tool: label}; excluded: frozenset of faults whose repair failed
# step is ("test", tool) | ("repair", fault, share) | ("escalate",)
print(render(tree))                            # the tree as indented text
```

ID3 on categorical labels, one branch per label. At each node every tool not yet used on the path is scored
as *information gain in bits ÷ cost in seconds* (`cost_s[tool]`; a cost of 0, for example the ticket, is priced
at 1 µs so it goes first); ties go to the tool earlier in `cost_s`. A split is allowed only if every branch gets
at least `min_leaf` (5) incidents; a node stops splitting when its majority share is at least `tau`, when it is
`max_depth` (6) tests deep, or when no allowed split has a positive gain. **Every node, leaf or not, stores its
class counts** (`freq`, `n`). The tree is plain JSON data: `tau`, `max_depth`, `min_leaf`, `tools`, `root`.

`tree_step` walks with `observed`. Rules, in order:

1. At an internal node whose tool is not in `observed`: `("test", tool)`.
2. A label that training never produced at that node **stops the walk there**, and that node's own class
   counts are used as if it were a leaf. (Every label that training did produce at a node has at least
   `min_leaf` incidents, because a split with a smaller branch is not allowed.)
3. At a leaf: drop the faults in `excluded`, renormalise the counts; `("repair", fault, share)` for the most
   frequent one (alphabetical on ties) if its share is at least `tree["tau"]`, else `("escalate",)`. Nothing
   left after the exclusions: `("escalate",)`.

To let the tree use the ticket label for free, put it in every sample as an extra tool (`"ticket"`) with
`cost_s["ticket"] = 0.0`, and pass it in `observed` from the start. The threshold is part of the tree: train one
tree per τ. A schedule τ(r) per fault would need `tree_step` to return the best share even when it is below τ;
that is not in the interface.

## Live results (2026-10-14, session 20261014-155625-7ee78f, `uv run pytest -m live ... -s`: 12 passed)

Each correct repair on its own fault, measure mode, one run each (a single measurement, not a distribution:
E2 gives the distributions). Severities as in DESIGN §3.3.

| Repair (ticket PC, where) | `seconds` | `settle_seconds` | `changed` | `service_up` | `new_failures` | `host` |
|---|---|---|---|---|---|---|
| `dns_service_down` (pc_1) | 2.60 | 0.00 | True | True | () | dns_server |
| `host_incorrect_dns` (pc_1) | 0.23 | 0.00 | True | True | () | pc_1_1_1_1 |
| `dns_lookup_latency` 1000 ms (pc_1) | 0.29 | 0.00 | True | True | () | dns_server |
| `netem_random_loss` 20 % (pc_1, core_3:eth0) | 54.18 | 0.00 | True | True | () | router_core_3,router_core_1 |
| `link_packet_corruption` 20 % (pc_2, core_3:eth1) | 54.72 | 0.00 | True | True | () | router_core_3,router_core_2 |
| `ospf_neighbor_missing` (pc_2, dist_2_1) | 3.30 | 12.46 | True | True | () | router_dist_2_1 |
| `host_incorrect_gateway` (pc_2) | 0.22 | 0.00 | True | True | () | pc_2_1_1_1 |
| `link_capacity_bottleneck` 200 kbit (pc_1, core_3:eth0) | 54.72 | 0.00 | True | True | () | router_core_3,router_core_1 |
| `incast_traffic_network_limitation` 300 ms (pc_1) | 0.85 | 0.00 | True | True | () | load_balancer |

Also seen live (same session):

- **Cable repair time.** NIKA's own `insert` took 83.5 s and its `remove` 75.3 s (about 60 s of each is the BGP wait).
  `proxy_helper.py` without that wait: insert 16.3 s, remove 12.4 s (3 links looked at, 1 removed); the OSPF wait
  adds about 42 s, hence 54-55 s per cable repair. With the wait left out, the probe taken right after a correct
  cable repair listed `ospf:router_core_1` and `ospf:router_core_3` as new failures (NIKA-injected corruption and bottleneck, 2 of 2 runs).
  A cable on the third link (`server_access_router:eth7`, no second path): repair 56.6 s, settle 8.6 s, no new failure.
- **OSPF.** Fault on `router_core_2` (pc_2): repair 2.97 s, settle 10.2 s. On `router_core_1` (pc_1): 3.07 s, 18.3 s.
  With `frr.conf.bak` deleted (uncomment-in-place branch, `router_dist_2_1`): 2.89 s, 10.1 s. Fallback rules on a
  healthy lab: restart on `router_dist_1_1` 3.9 s, settle 10.2 s; with FRR stopped on `router_core_3`, the router with
  the lowest share (tie with `server_access_router` broken by path order) was restarted: 4.1 s, settle 10.2 s.
- **Incast.** NIKA starts `iperf3 -s` (ports 5201, 5202) on the load balancer and no sender on the PCs; with `iperf3`
  started by hand on both PCs and the load balancer, one repair killed all three (0.65 s) and listed the three hosts.
- **Wrong repair.** `repair_ospf_neighbor_missing` while only DNS is down: restarts FRR on `router_dist_1_1`
  (`changed=True`, 4.3 s), `service_up=False`, `settle_seconds=60.0`, `new_failures=()` (the adjacency is back
  by the time the probe is taken). Needless restarts on a healthy lab: `dns_service_down` 3.6 s;
  `ospf_neighbor_missing` 3.8 s + 10.2 s settle (the user is without service while FRR restarts).
- **No-ops.** On a healthy lab the seven non-restart repairs all report `changed=False`, `host=""`, `command_ok=True`.

### E2 on `dns_service_down` (5 correct + 8 wrong + 1 repeat = 14 rows, about 15 min)

`uv run python -m repair.matrix --session <id> --only dns_service_down --out results/raw/repair_matrix_dns_proof.csv`
(file kept in the git-ignored `results/raw/`). `settle_s` is `settle_seconds`; every new_failures cell is empty.

| instance | repair | correct | rep | seconds | changed | settle_s | service_up |
|---|---|---|---|---|---|---|---|
| pc1 seed 0 | dns_service_down | True | 0 | 2.77 | True | 0.0 | True |
| pc2 seed 1 | dns_service_down | True | 1 | 2.74 | True | 0.0 | True |
| pc1 seed 3 | dns_service_down | True | 2 | 2.69 | True | 0.0 | True |
| pc1 seed 0 | dns_service_down | True | 3 | 2.72 | True | 0.0 | True |
| pc2 seed 1 | dns_service_down | True | 4 | 2.55 | True | 0.0 | True |
| pc1 seed 0 | host_incorrect_dns | False | 0 | 0.14 | False | 60.0 | False |
| pc2 seed 1 | dns_lookup_latency | False | 0 | 0.09 | False | 60.0 | False |
| pc1 seed 3 | netem_random_loss | False | 0 | 7.91 | False | 60.0 | False |
| pc1 seed 0 | link_packet_corruption | False | 0 | 8.73 | False | 60.0 | False |
| pc2 seed 1 | ospf_neighbor_missing | False | 0 | 4.74 | True | 60.0 | False |
| pc1 seed 3 | ospf_neighbor_missing | False | 1 | 4.39 | True | 60.0 | False |
| pc1 seed 3 | host_incorrect_gateway | False | 0 | 0.13 | False | 60.0 | False |
| pc1 seed 0 | link_capacity_bottleneck | False | 0 | 7.30 | False | 60.0 | False |
| pc2 seed 1 | incast_traffic_network_limitation | False | 0 | 0.66 | False | 60.0 | False |

Only the OSPF restart "did something", so only it was repeated. A wrong repair that finds nothing costs its look
(0.1 s for one command, 7-9 s for the three cables: a NIKA start-up plus 1.8 s per link) and then the full 60 s of
settling, because the original fault is still there. Every attempt took about 85 s (wrong) or 21 s (right).
Estimate for the whole E2 (nine faults, about 130 attempts): the 60 s settling of the wrong repairs and the cable
injections (NIKA's `insert` takes about 85 s) dominate; plan for 4 to 5 hours.

## UNVERIFIED

- Every number above is **one measurement**. Nothing here is a distribution; E2 produces those.
- `host_incorrect_dns` was repaired live on pc_1 only (the code is the same for pc_2; E2 uses both).
- A cable repair does not look beyond `lab.PATH_LINKS[ticket_pc]`. A proxy on the *other* PC's own link (the
  first entry of its list) is never found; `faults/sampler.py` never puts a fault there. Not tested live.
- The OSPF wait is measured (about 42 s here), not derived; the cause is probably FRR's DR wait timer, not checked.
  A change of FRR or of its timers changes the repair time of the three cable repairs.
- `new_failures` is read from a probe taken after settling. A restart that makes the service fail for 10-20 s
  and then recovers (the OSPF fallback) leaves no new failure behind; its cost shows only in `settle_seconds`,
  and only when the service was working before. In the full E2 matrix 17 of the 147 attempts left a new failure
  (`results/repair_matrix.csv`).
- `cleanup_seconds` and `rollback_*`: see "Columns" above. 17 attempts of the E2 matrix left a new failure and carry a
  `cleanup_seconds` above 0; `rollback_seconds` is 0 in every row. The agent's clean-up step is an estimate built from these
  seconds, not an executed operation (DEVIATIONS 28).
- Two sessions running the campaign at the same time have not been tried.
- In a fresh session the first `systemctl restart named` of a *healthy* resolver leaves the original process
  running next to the new one (seen once, not investigated further).
