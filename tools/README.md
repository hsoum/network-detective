# tools/ — Amani

The 15 diagnostic tools of the project, the campaign that measures them on every fault (E1), the
likelihood tables built from that campaign, and arm A. Everything here is what DESIGN.md §4, §6.2–6.4
and §8 (E1) freeze; this file freezes the details DESIGN.md leaves open (exact commands, labels, thresholds).

**Status (2026-10-14):** all seven modules and their tests are done; the tools, the E1 campaign and the tables were run live on one
session (mini campaign and smoke test below). **Update 2026-12-05:** the full E1 was run live on 2026-11-12 (60 instances, 4,500 runs, log
`results/bank/campaign.log`; `results/README.md` and `docs/DATA.md` describe the files). The gateway fault no longer heals itself: the PC's
`dhclient` is frozen during the fault (DEVIATIONS 11). A command that did not run is refused instead of labelled (DEVIATIONS 29) and the
campaign counts the ticket PC among the affected users (DEVIATIONS 27). The sections below are the record of the 2026-10-14 session.

| File | What it does |
|---|---|
| `catalog.py` | The 15 tools: vantage point, exact command, label set, traffic and hop counts. `TOOL_NAMES`, `LABELS`, `vantage_hosts()`, `command_for()` |
| `parsers.py` | `parse(tool, output, ticket_pc)` turns the raw text into one label of the tool's set. Pure functions, no lab access |
| `run.py` | `run_tool(lab, tool, ticket_pc)` runs a tool through `lab.exec` and returns a measured `ToolResult` |
| `bank.py` | The E1 campaign (`python -m tools.bank`): inject, ticket, K runs of all 15 tools, check, reset, write the bank |
| `store.py` | The two bank files (`instances.jsonl`, `runs.jsonl.gz`): append-safe writers and tolerant readers |
| `likelihood.py` | `build_tables()` and `python -m tools.likelihood`: P(label \| fault), median costs, smoothing chosen by cross-validation |
| `arm_a.py` | `fixed_order(cost_s)`: arm A's fixed test order, cheapest expected cost first |

## The frozen tool table (v1.0)

Vantage: `pc` = the ticket PC · `path` = every router of `lab.path_routers(pc)` (distribution router, its
core, the server-side core, the server router), run one after the other · `svc` = `dns_server` then
`load_balancer` · `dns_server` = that host only. Every command that touches the network carries its own
timeout (`+time=3 +tries=1`, `-W 1`, `-w 1`, `--max-time 15`, `-c 20`), so a broken network cannot hang a tool.
`<PC gateway>` is the gateway of the design for the ticket PC (10.1.1.1 for `pc_1_1_1_1`, 10.2.1.1 for `pc_2_1_1_1`).

| # | Tool | Vantage | Exact command | Labels (ok first) | What it separates |
|---|---|---|---|---|---|
| 1 | `dig_name` | pc | `dig +tries=1 +time=3 web99.local` | ok, slow, timeout, refused, unreachable, other | resolver dead (refused) / unreachable (timeout) / slow, as the PC's resolv.conf sees it |
| 2 | `dig_server` | pc | `dig +tries=1 +time=3 @10.200.0.2 web99.local` | ok, slow, timeout, refused, unreachable, other | client configuration (dig_name fails, dig_server ok) versus the server itself |
| 3 | `resolv_conf` | pc | `cat /etc/resolv.conf` | ok, wrong_server, empty | a resolver address that is not the design's DNS server |
| 4 | `curl_web` | pc | `ip -4 -br addr show dev eth0 \| grep -q '\.' && echo inet_ok; curl -s -o /dev/null -w 'code=%{http_code} dns=%{time_namelookup} conn=%{time_connect} total=%{time_total}\n' --max-time 15 http://web99.local/` | ok, no_address, dns_fail, connect_fail, dns_slow, slow | slow lookup, slow connect, slow transfer, or no page at all |
| 5 | `ping_web` | pc | `ping -c 20 -i 0.1 -W 1 10.200.0.7` | ok, loss, high_rtt, unreachable | loss, high round-trip time (304 ms under incast), no route |
| 6 | `ping_gateway` | pc | `ping -c 3 -W 1 <PC gateway>` | ok, fail | gateway alive while the PC's default route points elsewhere, or PC without address |
| 7 | `route_default` | pc | `ip route show default; ip -4 -br addr show dev eth0` | ok, wrong_gateway, no_default, no_address | default route not via the design's gateway; lost DHCP lease |
| 8 | `traceroute_web` | pc | `traceroute -n -w 1 -q 1 -m 8 10.200.0.7` | ok, stops_early, unreachable | where the path stops |
| 9 | `mtr_web` | pc | `mtr -n -r -c 20 -i 0.2 10.200.0.7` | ok, loss, unreachable | from which hop loss starts |
| 10 | `nstat_pc` | pc | `nstat -n; ping -c 20 -i 0.1 -W 1 10.200.0.7 2>&1 \| tail -2; nstat -z IpInHdrErrors IcmpInErrors IcmpInCsumErrors TcpInCsumErrors UdpInCsumErrors TcpRetransSegs` | ok, csum_errors, loss_clean, unreachable | corruption (checksum errors arrive) versus plain loss (nothing arrives) |
| 11 | `ospf_neighbors_path` | path | `vtysh -c 'show ip ospf neighbor'` | ok, missing | an adjacency missing against the design |
| 12 | `routes_path` | path | `vtysh -c 'show ip route ospf'` | ok, missing | routes to the user or server subnets missing |
| 13 | `link_counters_path` | path | `ip -s link` | ok, errors | interface errors and drops (expected silent on veth links: a realistic low-value check) |
| 14 | `tc_services` | svc | `tc -s qdisc show dev eth0` | ok, dns_delay, lb_shaping | delay or shaping on the DNS server or the load balancer |
| 15 | `named_status` | dns_server | `pgrep -a named` | ok, down | resolver process dead |

`ok` is always the first label and always means "nothing abnormal": `abnormal = (label != "ok")`. A traceroute that reaches the
target is therefore `ok`, not `complete`.

## How a label is decided

Every rule reads only the text of the output and the design constants of `lab.py` (nothing is learned from the bank).

| Tool | Label | Rule on the raw text |
|---|---|---|
| `dig_name`, `dig_server` | `ok` | `status: NOERROR`, the answer is `web99.local A 10.200.0.7`, `Query time` < 300 ms |
| | `slow` | same answer, `Query time` ≥ 300 ms (`lab.SLOW_DNS_S`; healthy 0–22 ms, latency fault ≥ 500 ms) |
| | `refused` | `connection refused` (nothing listens on UDP 53: the process is dead) or `status: REFUSED` |
| | `unreachable` | `network unreachable` / `host unreachable`: the PC cannot even send the query |
| | `timeout` | `timed out` / `no servers could be reached` and none of the above |
| | `other` | anything else: SERVFAIL, NXDOMAIN, an address other than 10.200.0.7, empty output |
| `resolv_conf` | `ok` / `wrong_server` / `empty` | every `nameserver` line is 10.200.0.2 / some line names another address / no `nameserver` line |
| `curl_web` | `no_address` | the `inet_ok` marker is missing: eth0 has no IPv4 address |
| | `dns_fail` | `code=000` and `dns=0` (the name never resolved) |
| | `connect_fail` | `code=000` with `dns>0` (resolved, no connection), or any HTTP code other than 200 |
| | `dns_slow` | code 200 and `dns` ≥ 0.3 s (`lab.SLOW_DNS_S`) |
| | `slow` | code 200, fast lookup, `total` ≥ 2.0 s (`lab.SLOW_PAGE_S`; healthy 0.84–0.93 s) |
| | `ok` | code 200, both fast. Same labels and thresholds as `lab.classify_user_check` |
| `ping_web` | `unreachable` | no reply at all, or no summary line |
| | `loss` | at least one of the 20 replies is missing |
| | `high_rtt` | all replies, average RTT ≥ 50 ms (healthy 3–6 ms, incast 304 ms) |
| | `ok` | all 20 replies, average RTT < 50 ms |
| `ping_gateway` | `ok` / `fail` | all 3 replies came back / anything else (including no address) |
| `route_default` | `no_address` | `ip -br addr` prints no IPv4 address on eth0 (nothing at all when the lease is gone) |
| | `no_default` | address, but no `default via` line |
| | `wrong_gateway` | the first default route is not via this PC's gateway in the design |
| | `ok` | default route via the design's gateway |
| `traceroute_web` | `ok` | the target 10.200.0.7 answered at some hop (a lost probe on the way, shown as `*`, does not matter) |
| | `stops_early` | some router answered but the target never did (also `!N` replies) |
| | `unreachable` | no router answered, or traceroute could not send |
| `mtr_web` | `unreachable` | the last row of the report is not the target (rows of `???`, a router answering "unreachable", or no report) |
| | `loss` | the target is the last row and some hop lost at least one probe |
| | `ok` | the target is the last row and every hop answered all 20 probes |
| `nstat_pc` | `csum_errors` | one of IpInHdrErrors, IcmpInErrors, IcmpInCsumErrors, TcpInCsumErrors, UdpInCsumErrors rose during the burst |
| | `unreachable` | no checksum error and not one reply (or no ping summary) |
| | `loss_clean` | no checksum error, but at least one reply is missing |
| | `ok` | no checksum error, 20 of 20 replies |
| `ospf_neighbors_path` | `missing` | some path router has fewer `Full/` neighbours than `lab.OSPF_FULL_NEIGHBOURS` says |
| | `ok` | every path router has all its adjacencies |
| `routes_path` | `missing` | some path router lacks one of 10.1.1.0/24, 10.2.1.0/24, 10.200.0.0/24 among its OSPF routes (an empty output counts as lacking) |
| | `ok` | all three subnets on every path router |
| `link_counters_path` | `errors` | on a non-loopback interface: any error, RX missed, TX carrier or collision, or ≥ 10 dropped frames (a healthy `server_access_router` eth0 shows 1 dropped frame since boot) |
| | `ok` | otherwise, empty output included |
| `tc_services` | `dns_delay` | `dns_server` eth0 carries a qdisc other than fq_codel, pfifo_fast, noqueue, mq, fq, pfifo (netem, tbf, ...) |
| | `lb_shaping` | the same on `load_balancer` eth0 (and `dns_server` is clean) |
| | `ok` | both hosts carry the container default, empty output included |
| `named_status` | `ok` / `down` | `pgrep -a named` printed a process line / printed nothing |

An empty output (a command killed by its time budget prints nothing) never raises: it gets the tool's failure label
(`other`, `empty`, `no_address`, `unreachable`, `fail`, `missing`, `down`), except `link_counters_path` and `tc_services`, whose
label sets cannot express a failed command and say `ok` (no evidence of a problem).

## What the tools said under each fault (live snapshots)

One snapshot = one run of the 15 tools in one lab state, parsed with the labels above; only abnormal labels are listed, with the
number of snapshots that showed them. Severities and link locations are pooled (see the end of this file for what was captured).
`ping_web`, `mtr_web`, `nstat_pc` and `curl_web` under loss or corruption depend on chance, which is why E1 repeats every tool 5 times.

| Fault | snapshots | abnormal labels seen (count of snapshots) |
|---|---|---|
| `dns_service_down` | 1 | `dig_name` refused 1; `dig_server` refused 1; `curl_web` dns_fail 1; `named_status` down 1 |
| `host_incorrect_dns` | 1 | `dig_name` timeout 1; `resolv_conf` wrong_server 1; `curl_web` dns_fail 1 |
| `dns_lookup_latency` | 3 | `dig_name` slow 3; `dig_server` slow 3; `curl_web` dns_slow 3; `tc_services` dns_delay 3 |
| `netem_random_loss` | 4 | `curl_web` slow 2/dns_slow 1; `ping_web` loss 2; `mtr_web` loss 4; `nstat_pc` loss_clean 3 |
| `link_packet_corruption` | 6 | `curl_web` slow 3/dns_fail 1; `ping_web` loss 6; `mtr_web` loss 6; `nstat_pc` csum_errors 5/loss_clean 1 |
| `ospf_neighbor_missing` | 4 | `dig_name` timeout 2/unreachable 2; `dig_server` timeout 2/unreachable 2; `curl_web` dns_fail 2/no_address 2; `ping_web` unreachable 4; `ping_gateway` fail 2; `route_default` no_address 2; `traceroute_web` stops_early 2/unreachable 2; `mtr_web` unreachable 4; `nstat_pc` unreachable 4; `ospf_neighbors_path` missing 4; `routes_path` missing 4 |
| `host_incorrect_gateway` | 2 | `dig_name` timeout 2; `dig_server` timeout 2; `curl_web` dns_fail 2; `ping_web` unreachable 2; `route_default` wrong_gateway 2; `traceroute_web` unreachable 2; `mtr_web` loss 1/unreachable 1; `nstat_pc` unreachable 1 |
| `link_capacity_bottleneck` | 1 | `curl_web` slow 1 |
| `incast_traffic_network_limitation` | 2 | `curl_web` slow 2; `ping_web` high_rtt 2; `tc_services` lb_shaping 2 |

## Cost of each tool on a healthy network

| Tool | runs | seconds | lines | tokens | bytes sent | routers crossed |
|---|---|---|---|---|---|---|
| `dig_name` | 4 | 0.18 | 25 | 302 | 94 | 4 |
| `dig_server` | 4 | 0.18 | 26 | 313 | 94 | 4 |
| `resolv_conf` | 4 | 0.15 | 2 | 22 | 0 | 0 |
| `curl_web` | 4 | 1.04 | 3 | 36 | 9597 | 4 |
| `ping_web` | 4 | 2.07 | 26 | 617 | 2131 | 4 |
| `ping_gateway` | 4 | 2.16 | 9 | 175 | 294 | 0 |
| `route_default` | 4 | 0.11 | 3 | 41 | 0 | 0 |
| `traceroute_web` | 4 | 0.12 | 7 | 131 | 592 | 4 |
| `mtr_web` | 4 | 9.10 | 8 | 299 | 7899 | 4 |
| `nstat_pc` | 4 | 2.04 | 10 | 145 | 1960 | 4 |
| `ospf_neighbors_path` | 4 | 0.55 | 24 | 562 | 0 | 0 |
| `routes_path` | 4 | 0.66 | 74 | 2027 | 0 | 0 |
| `link_counters_path` | 4 | 0.56 | 136 | 3051 | 0 | 0 |
| `tc_services` | 4 | 0.28 | 12 | 245 | 0 | 0 |
| `named_status` | 4 | 0.14 | 2 | 16 | 0 | 0 |

Medians over 4 healthy runs of each tool (2 from the mini campaign, 2 from the first healthy snapshots of the two PCs; `bytes sent` over the 2 campaign runs). One repetition of all 15 tools takes about 19 s of tool time on a healthy network, 19–34 s under most faults, 40–49 s while a wrong gateway makes `ping_web`, `nstat_pc` and both `dig` tools wait for their timeouts, and 3 s once the PC has lost its address (every command fails at once); add about 2 s for the `tx_bytes` readings that price the traffic. `mtr_web` is the slowest test (20 probes 0.2 s apart plus mtr's wait for late replies) and `link_counters_path`, `routes_path` and `ospf_neighbors_path` are the longest to read (136, 74 and 24 lines).

## Run the E1 campaign

```shell
cd ~/network-detective
uv run python -m tools.bank --session <SESSION_ID>                       # all 60 instances, K = 5 (about 4 hours)
uv run python -m tools.bank --session <SESSION_ID> --list                # print the plan with done/todo marks, touch nothing
uv run python -m tools.bank --session <SESSION_ID> --only dns_service_down --k 2 --out /tmp/bank_mini   # a small trial
```

Options: `--k` repetitions per instance (default 5) · `--only FAULT` (repeat the flag or use commas; `healthy` selects the
healthy instances) · `--limit N` at most N instances per selected fault · `--out DIR` (default `results/bank`).

For each instance of `faults.sampler.bank_plan()` the campaign: injects (`faults.inject.inject`; nothing for a healthy
instance), takes the ticket (`faults.inject.ticket`) and `n_users`, runs K repetitions of all 15 tools (the order is shuffled per
repetition with a seed derived from `(instance_id, rep)`, so a repeated campaign reproduces it), checks that the fault is still
visible (`persisted`: up to 5 user checks on the ticket PC after the last tool), resets (`faults.reset.reset`) and, if that
fails, starts a fresh session (`faults.reset.fresh_session`) and carries on with the new session id. At start-up it hardens
the PCs (`lab.harden`; it refuses to run if that fails) and, if the network is not healthy, resets it first.
One progress line per instance goes to the terminal and to `<out>/campaign.log`, which also records every session change.
`n_users` is read with the ticket check, so a visible instance has at least 1 user (DEVIATIONS 27; a fresh E1 campaign no longer needs
`experiments/fix_bank_users.py`, which only corrects the three instances recorded before the change). A measurement that could not run is
retried once after 5 s; a second failure ends the instance (`INSTANCE FAILED` in the log), nothing is written for it and it is redone on
resume (DEVIATIONS 29).

**Files** (formats in docs/DATA.md; nothing is added to them):

- `instances.jsonl` — one line per finished instance. The line is written **last**, so it is the "complete" marker: **resume =
  run the same command again**, instances with a line are skipped. An instance that failed (injection error, lab error) gets no
  line and is measured again at the next run.
- `runs.jsonl.gz` — one line per tool run. Each instance is appended as its **own gzip member**, built in memory and written with
  one call, then fsynced, so the file stays a valid gzip file after any kill between instances (`gzip -t` and `zcat` read it, and
  so do `store.load_runs` and `cost.bank_io.read_runs`). If a kill ever truncates the last member, the readers keep everything before it.
  Rows are never rewritten: if an instance is measured twice, the readers keep the last copy of each `(instance_id, tool, rep)`.
- `campaign.log` — the progress lines and session changes.

A healthy instance is not injected; its `persisted` is `False` (nothing to persist) and its ticket check is the proof that the
network really was healthy (`visible` must be `False`). For an invisible fault the runs are still measured and kept
(`visible: false`); `likelihood.py` leaves them out and counts them.

## Rebuild the tables

```shell
uv run python -m tools.likelihood                       # results/bank  ->  results/tables_v1.json  (tuning split)
uv run python -m tools.likelihood --alpha 0.5           # force the smoothing strength (sensitivity runs)
```

`build_tables(bank_dir, split, alpha)` returns the dict of `interfaces.md` (`p[i][j]` = P(label i | fault j), columns sum to 1)
plus `n_instances`, `invisible_excluded` and `not_persisted` per fault. Rules, all from DESIGN §7.1: only **visible** instances of
the requested split are used (default `tuning`; never pass `scoring` when tuning); P = (count + α) / (N + α · labels);
α ∈ {0.1, 0.25, 0.5, 1} is the one with the smallest leave-one-instance-out log-loss (all runs of one instance held out, tables
rebuilt from the other instances, summed over the 15 tools and the ticket); a fault with no data gets a uniform column; a missing
median falls back to the tool's median over all faults. The ticket table has the five abnormal `lab.UserCheck` labels (a ticket is the
first abnormal check, so `ok` is not a row).

## Changing a tool

The table is frozen with DESIGN §4: a bank measured with one set of commands and labels is only valid for that set. If a tool must
change (a command, a label, a threshold), edit `catalog.py` and `parsers.py`, copy the new table into this file (`tests/test_tools_readme.py`
fails until README and catalogue agree), add a real output of the new behaviour to `tests/test_tools_parsers.py`, add a dated row to
`docs/DEVIATIONS.md`, and run E1 again.

## Arm A

`fixed_order(cost_s)` returns the tools sorted by ascending expected cost, ties in `TOOL_NAMES` order. It accepts any subset of the
catalogue (tools removed by the traffic cap are simply absent) and refuses unknown names.

## Tests

```shell
uv run pytest                                              # offline: parsers on real outputs, tables, arm A, run/bank with a fake lab
uv run pytest -m live tests/test_tools_live.py --session <ID>   # live smoke: all 15 tools on a healthy session, every label must be ok
```

`tests/test_tools_parsers.py` holds 71 verbatim outputs captured on a live session (a comment on each names the state of the lab).

## What was checked live, and what was not

On a live `campus_lan -s s` session (NIKA 6b4f58a, 2026-10-14) every tool was run through `lab.exec` in 30 snapshots (27 with all 15
tools) covering 23 lab states: healthy (both PCs); each of the 9 Must faults (latency 500/1000/2000 ms; random loss 10% and 30%,
corruption 10% and 30%, bottleneck 200 kbit, all on the `router_core_3 eth0` link; corruption 20% also on the `server_access_router eth7`
link; incast 100 and 300 ms; OSPF switched off on a distribution router and on a core router, 12 s and 70 s after injection; the gateway
fault on both PCs); and four states outside the 9 faults that reach labels the faults do not (NXDOMAIN for another name, an emptied
`resolv.conf`, a deleted default route, nginx stopped). Each state was removed with the repair commands of `docs/RECON.md`,
`lab.restart_relays()` was run after every cable fault, and the health probe was green again before the next one.
Label coverage of the real outputs (the 4 healthy runs per tool of the cost table included):

| Tool | Labels seen in real outputs (count) | Not seen in any real output |
|---|---|---|
| `dig_name` | ok (18), slow (3), timeout (5), refused (14), unreachable (3), other (1) | — |
| `dig_server` | ok (20), slow (3), timeout (4), refused (13), unreachable (3) | other |
| `resolv_conf` | ok (40), wrong_server (1), empty (1) | — |
| `curl_web` | ok (7), no_address (2), dns_fail (21), connect_fail (1), dns_slow (4), slow (8) | — |
| `ping_web` | ok (25), loss (8), high_rtt (2), unreachable (7) | — |
| `ping_gateway` | ok (40), fail (2) | — |
| `route_default` | ok (37), wrong_gateway (2), no_default (1), no_address (2) | — |
| `traceroute_web` | ok (35), stops_early (2), unreachable (5) | — |
| `mtr_web` | ok (25), loss (11), unreachable (6) | — |
| `nstat_pc` | ok (27), csum_errors (5), loss_clean (4), unreachable (6) | — |
| `ospf_neighbors_path` | ok (37), missing (4) | — |
| `routes_path` | ok (37), missing (4) | — |
| `link_counters_path` | ok (41) | errors |
| `tc_services` | ok (36), dns_delay (3), lb_shaping (2) | — |
| `named_status` | ok (28), down (13) | — |

- **Live smoke test** (`tests/test_tools_live.py`): all 15 tools, both ticket PCs, healthy session: every label `ok`, every
  `ToolResult` field plausible (`bytes_sent > 0` exactly for the tools that send packets). 2 passed in 51 s.
- **Mini campaign** (`--only dns_service_down`, then `--only healthy --limit 1`, K = 2, written to a scratch folder): 6 instances of `dns_service_down` (3 tuning and 3 scoring, both PCs) and 1 healthy instance: 7 lines in `instances.jsonl`, 210 runs (7 x 2 x 15) in `runs.jsonl.gz`, every tool present in every instance. The 6 faulty instances were visible (ticket `dns_fail`, 2 users), persisted and reset cleanly; under the fault only `dig_name` and `dig_server` (`refused`), `curl_web` (`dns_fail`) and `named_status` (`down`) left `ok`, in all 12 runs of each; the healthy instance was invisible (ticket `ok`, 0 users) and all 30 of its runs were `ok`. An instance took 56–58 s (healthy: 66 s, because its ticket needs 5 clean user checks), and `python -m tools.likelihood` then built the tables from it (alpha = 0.1).

## UNVERIFIED and known limits

1. **`host_incorrect_gateway` heals itself** (2026-10-14; resolved since: `dhclient` is frozen after injection, DEVIATIONS 11). Measured twice on a hardened session (the DHCP hook of `lab.harden` only protects
   `resolv.conf`). The PC holds a 60 s DHCP lease. NIKA's injection replaces the address and the default route by static ones, and
   neither the renewal (T1, 30 s) nor the rebind (T2, 52 s) then gives a new lease; when the old lease expires, `dhclient` removes
   the address and the routes, asks again, and the default route is back via the design's gateway 3–4 s later. The fault therefore
   lasts for the *remaining lifetime of the lease in force at injection*, anywhere from 0 to 60 s: 55 s in the run that logged
   the lease file (expiry 14:56:17, new lease 14:56:21) and about 42 s in the first run. A repetition of the 15 tools lasts
   20–45 s, so in an E1 instance of this fault only the first repetition or two see the fault. `persisted` will be `False`
   and `campaign.log` will warn; `build_tables` reports `not_persisted` per fault but keeps those instances. This is a testbed
   problem for `faults/`, not for `tools/`. A fix has to stop `dhclient` on the ticket PC while the fault lasts (for example
   `pkill -STOP dhclient` after the injection and `pkill -CONT dhclient` in the reset); that was not tried here.
2. **Never produced by any real fault: `link_counters_path` → `errors`.** In 27 live snapshots the counters of the path
   routers never rose above one dropped frame, with or without a fault on a link (the cables are faulty inside the proxy
   container, not on the routers), so this tool is silent for all 9 Must faults, as DESIGN §4 predicted. Its rule is tested on
   a real output with one counter edited (named in the test).
3. **Reached only by real outputs outside the 9 Must faults** (still real outputs of the real commands): `dig_*` → `other`
   (NXDOMAIN for another name), `resolv_conf` → `empty` (file emptied by hand), `route_default` → `no_default` (default route
   deleted by hand), `curl_web` → `connect_fail` (nginx stopped by hand). Restored afterwards; the probe was healthy.
4. **Chance decides some labels.** A 20-packet burst under 10% one-way loss shows no loss in 12% of the bursts; one run of
   `mtr_web` or `nstat_pc` can say `ok` under a mild fault. That is the point of K = 5 and of the smoothed tables. Measured on
   `link_packet_corruption` 20% (8 bursts): checksum errors seen in 8 of 8 with the default 56-byte payload and in 8 of 8 with 1000
   bytes, so the default payload is kept; at 10% the detection rate is lower and only E1 will say how much.
5. **`bytes_sent` is the whole tx_bytes delta of the PC's eth0** during the test, so it also contains the PC's own background
   traffic (DHCP renewals about every 30 s). `hops` is the number of routers the traffic crosses by design (DESIGN §6.4, "router
   hops crossed"): 4 to the web front and to the DNS server, 0 for the gateway. If the team decides to count the target host as a
   hop (5 for the web), change `HOPS_WEB` and `HOPS_DNS` in `catalog.py` and nothing else.
6. **Timings are wall-clock on a laptop shared with other labs.** Several NIKA sessions were running while these runs were taken;
   medians over many runs (E1) will be less noisy than the figures above.
7. **E1 status.** On 2026-10-14 the campaign was exercised live on `dns_service_down` (6 instances) and 1 healthy instance with
   K = 2, and offline with fakes for every branch (resume, failed injection, failed reset and fresh session, invisible fault,
   fault that heals, unhardened testbed). The full E1 (60 instances: 27 tuning, 27 scoring, 6 healthy; K = 5) ran on 2026-11-12 with 0
   failed resets, so the `fresh_session` branch was still never exercised against a real lab.
8. **Empty output.** Since DEVIATIONS 29 a command that did not run (docker exec timeout, exit 125, 126 or 127, a docker or shell error line,
   nothing printed, an unreadable tx_bytes counter, missing lines) raises `tools.run.MeasurementError` and no label is produced. Four tools
   whose silence is a real answer keep it: `resolv_conf`, `route_default` and `routes_path` at exit 0, `named_status` at exit 1. The
   parsers themselves still map empty text to the tool's failure label (`tc_services` and `link_counters_path` to `ok`); `run_tool` no
   longer passes them output that came from a failed command. A live check of 12 incidents on 2026-12-05 (four faults, arms A, B and E, `results/live_check_20261205/`) ran with the changed code: 12 restored, no measurement failure, `n_users` at least 1 on every row. No command failed during it, so the retry itself was not triggered on the live network; that branch is tested against stubs (DEVIATIONS 32).

