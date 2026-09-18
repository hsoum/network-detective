# Design and method freeze — AI Network Detective

**Version 1.1, frozen 2026-10-14** (v1.1: reading effort uses published reference constants only;
the in-house reading-time study is withdrawn — deviation 14). This file fixes the question, the hypotheses, the cost model,
the agents, the experiments and the analysis *before* any scored data exists. Every later change
goes into `docs/DEVIATIONS.md` with its date and reason; this file is then versioned, not edited
silently. Sections marked **(identifiability check)** are completed from the live reconnaissance
in `docs/RECON.md` and frozen with it.

---

## 1. Question and hypotheses

**Subject question (Dr. Dutta).** Can an agent restore network service with fewer diagnostic
actions while avoiding repairs made on insufficient evidence?

**Our question.** When an agent picks its next test by information gain per second of cost and
repairs once its belief in a cause reaches a threshold τ, does the *calibration* of that belief
decide whether "repair only when sure" keeps repairs safe, and at what cost?

| ID | Hypothesis (plain words) | Decision rule, fixed now |
|---|---|---|
| H0 | Choosing tests by information gain per cost restores service more cheaply than a fixed cheapest-first order and an offline decision tree, at the same threshold. | Supported if the paired 95% bootstrap interval of mean incident cost (E − A) and (E − B) lies below 0 at τ = 0.9; refuted if it lies above 0; otherwise inconclusive. |
| H1 | A calibrated belief keeps the share of wrong repairs within the promise 1 − τ; a miscalibrated one does not. | For each τ ∈ {0.7, 0.8, 0.9, 0.95}: an arm *keeps the promise* if its realised wrong-repair rate (per repair) is ≤ 1 − τ; it *breaks the promise* if the lower bound of its 95% Wilson interval is > 1 − τ. H1 is supported if E keeps the promise at all four τ and the overconfident arm E×3 breaks it at τ ≥ 0.9. |
| H2 | No free lunch: at an equal wrong-repair rate, the calibrated arm costs no more. | On the cost–safety frontier (wrong-repair rate on x, mean cost on y, one point per τ), interpolate the overconfident arms at E's wrong-repair rates; supported if the interpolated cost difference interval includes 0 or favours E. |
| H3 | The gap between promised and realised safety grows with calibration error. | Spearman ρ between ECE and (realised − promised wrong-repair rate) across all belief arms × τ; supported if ρ > 0 with a bootstrap interval excluding 0. |
| H4 | Jev's typed probabilities are better calibrated than a language model's verbalised ones, and that buys safety at equal cost. | Pre-registered on the work-plan deck (slide 10): at τ = 0.9 the Jev arm's first-repair success ≥ 87%, and its frontier ties or beats the LLM arm at ≥ 3 of 4 thresholds. **Runs only once API keys exist** (see §11). |

A missed prediction is reported as a finding. Analyses not listed here are labelled *exploratory*.

## 2. Frozen decisions D1–D8

Answers given by Dr. Dutta on 2026-10-06 (recorded in the vault meeting note), and what they mean here.

| | Answer | Implementation |
|---|---|---|
| D1 Common unit | Seconds; convert tokens into seconds | Every cost is in seconds of person time (§6). Tokens → money at a dated price → seconds at an operator rate ρ_h. |
| D2 Reading effort | Test R2 and R3 | Both computed for every tool from published reference constants; the main runs use R2, R3 is a full rerun, and the report compares what each changes (§6.3, §9.3). |
| D3 User impact | Both price and cap | Bytes × hops priced in link-seconds, and tests above a traffic cap are removed (§6.4). |
| D4 Network design | Start with simple scenarios | `campus_lan -s s` only (2 user PCs, 20 containers). Topology-dependent costs (devices touched) enter only through measured time. |
| D5 Weights | Fitted to measured time | Every term is a measured time: running time is measured on our testbed; R2's constants are the times measured in the laboratory studies it comes from (Kieras 2001; Cockburn et al. 2007); R3's seconds per token follow from a dated token price and the operator rate, as for the agent's own cost (D7). An average of our own team's reading times is not used: four authors who know the faults are not a reference (§6.3). |
| D6 Outage term | Include it | Users affected × time to restore, ω = 1 (§6.5). |
| D7 Agent cost | Tokens | Token counts logged per call; converted as in D1. |
| D8 Repair rule | Define τ from the experiments' failures | τ(r) derived from the measured cost of a wrong repair (§6.6); compared with fixed τ. |

The professor's other remarks are honoured as follows: *"beware of not adding up components of
each"* — no component is summed before it is in seconds; *"use entropy instead of uncertainty"* —
doubt is Shannon entropy in bits throughout.

## 3. Testbed and incidents

### 3.1 Network
NIKA commit `6b4f58a`, scenario `campus_lan -s s` (Kathará on Docker Desktop, WSL2). Users:
`pc_1_1_1_1` (10.1.1.0/24, gateway 10.1.1.1 on `router_dist_1_1`) and `pc_2_1_1_1` (10.2.1.0/24,
gateway 10.2.1.1 on `router_dist_2_1`). Service: `web99.local` = `load_balancer` 10.200.0.7 (nginx
in front of three backends), resolved by `dns_server` 10.200.0.2 (BIND). OSPF core ring
`router_core_1/2/3`; `server_access_router` serves 10.200.0.0/24. Healthy path from `pc_1`:
10.1.1.1 → 172.16.0.6 → 172.16.0.3 → 172.16.0.11 → 10.200.0.7 (traceroute, 2026-10-14).

### 3.2 Testbed hardening (deviation from stock NIKA, recorded in DEVIATIONS.md)
Facts in `docs/RECON.md`, measured 2026-10-14.
- **DHCP must not undo faults.** The PCs renew a 30 s lease and `dhclient` rewrites
  `/etc/resolv.conf` on every renewal: NIKA's `host_incorrect_dns` was healed by the network itself
  within 30 s. At session setup an enter-hook disables `make_resolv_conf` on both PCs
  (`lab.Lab.harden`); a planted wrong resolver then survived 65 s with the lease intact.
- **Link faults stay off the distribution uplinks.** NIKA's cable proxy re-creates both endpoint
  interfaces; on a distribution router this silently kills the DHCP relay bound to `eth0`, the PC's
  lease expires and the whole PC goes dark (NIKA's own check measured 100% loss instead of partial
  corruption). Restarting `dhcrelay` restored the lease within 5 s. Link faults are therefore placed
  only on core-to-core and core-to-server links (§3.4), and every reset restarts `dhcrelay` on both
  distribution routers as a safeguard.
- **Command transport.** Tests run through `docker exec` on the lab containers (0.13–0.17 s per call,
  measured), not `nika exec` (1.16–1.30 s, mostly Python start-up). A constant overhead added to
  every test changes which test the ratio rule picks (Proposition 1 of the interim report), so the
  agent's access path must be the fast one. Fault injection still goes through `nika failure inject`.

### 3.3 Faults (the 9 Must faults)

| Fault | Injection | Location sampled from | Severity sampled from |
|---|---|---|---|
| `dns_service_down` | NIKA (`pkill -9 named`) | `dns_server` | — |
| `host_incorrect_dns` | NIKA (`resolv.conf` → 192.0.2.1) | ticket PC | — |
| `dns_lookup_latency` | NIKA (`netem delay` on `dns_server` eth0: delays *all* its traffic) | `dns_server` | `delay_ms` ∈ {500, 1000, 2000} |
| `netem_random_loss` (own) | NIKA's cable proxy + `netem loss`, one direction (toward the PC) | a path link (§3.4) | loss % ∈ {10, 20, 30} |
| `link_packet_corruption` | NIKA (cable proxy + `netem corrupt`, toward the PC) | a path link | corrupt % ∈ {10, 20, 30} |
| `ospf_neighbor_missing` | NIKA (OSPF `network` lines commented, FRR restarted) | a path router | — |
| `host_incorrect_gateway` | NIKA (default route via .254) | ticket PC | — |
| `link_capacity_bottleneck` | NIKA (cable proxy + `tbf`, toward the PC) | a path link | rate ∈ {200, 400, 800} kbit |
| `incast_traffic_network_limitation` | NIKA (netem delay + tbf 256 kbit on the target's egress) | `load_balancer` | `delay_ms` ∈ {100, 300} |

Severity ranges make some incidents ambiguous on purpose: the prototype showed that when every
test is clean, a cheap fixed order is already near-optimal and information gain has nothing to
win (work-plan deck, backup B3). The identifiability check (RECON.md) set the floors: at 8% one-way
loss the web page loaded normally and ping lost 0–5%, so a user would not have called. On
campus_lan, NIKA's "incast" injector starts no flood traffic: it is a delay plus a rate cap on the
target's egress, and is described as such in the report.

Faults behave over time, and the agent sees that: `ospf_neighbor_missing` on a distribution router
first makes lookups time out, then after ≈ 60 s the PC's lease expires and it loses its address.

### 3.4 Location
The *ticket PC* is drawn uniformly from the two PCs. Link faults are placed on one of the two
router-to-router links of that PC's path that do not touch a distribution router (core–core_3 and
core_3–server_access_router), on the endpoint nearer the server, interface facing the PC, so that
downloads are affected (`lab.PATH_LINKS`, last two entries). `ospf_neighbor_missing` is placed on a
path router (the PC's distribution router or its core router). The agent diagnoses the **fault
type**; a repair includes its own localisation step, whose time is measured and charged to it.

### 3.5 Incident
One incident = (fault, location, severity, ticket PC, seed). After injection the user check (§5) runs
on the ticket PC up to 5 times, 2 s apart; the *ticket* is the first abnormal one — what the user would
report. An instance with no abnormal check is *invisible*: no user would call, so it is excluded from
scoring, and the number excluded per fault is reported. Incidents are generated from seeds; the same
seed always gives the same incident. **Tuning seeds 0–999, scoring seeds 1000+**;
`experiments/check_leakage.py` fails the run if any tuning instance appears in scoring.

## 4. Observations

Each tool runs a fixed command at a fixed vantage point (ticket PC, path routers, or a service
host), returns raw text, and a parser maps the text to one **outcome label** from a small fixed set
(e.g. `dig`: ok · slow · timeout · refused · servfail · wrong_answer). `abnormal` = label ≠ ok.
The likelihood table P(label | fault) is *estimated*, so labels need not separate faults perfectly.

**Tool catalogue.** The 26-tool taxonomy reduced to what the 9 Must faults need, checked against
the binaries present in the images (RECON.md §1). Vantage: PC = ticket PC; path = every router of
`lab.path_routers(pc)`; svc = `dns_server` and `load_balancer`.

| Tool | Vantage | Command (core of it) | What it separates (from RECON.md) |
|---|---|---|---|
| `dig_name` | PC | `dig +tries=1 +time=3 web99.local` | resolver dead / unreachable / slow (1,002 ms under latency) |
| `dig_server` | PC | same, `@10.200.0.2` | client configuration vs server |
| `resolv_conf` | PC | `cat /etc/resolv.conf` | wrong resolver on the PC |
| `curl_web` | PC | `curl -w` timings of `http://web99.local/` (263 KB page) | slow lookup, slow connect, slow transfer (8.5 s under a 200 kbit cap) |
| `ping_web` | PC | `ping -c 20 -i 0.1 -W 1 10.200.0.7` | loss, high RTT (304 ms under incast), unreachable |
| `ping_gateway` | PC | `ping -c 3` the *intended* gateway | gateway alive while the route is wrong |
| `route_default` | PC | `ip route show default; ip -4 -br addr show dev eth0` | wrong gateway, lost address (lease expired) |
| `traceroute_web` | PC | `traceroute -n -w 1 -q 1 -m 8 10.200.0.7` | where the path stops |
| `mtr_web` | PC | `mtr -n -r -c 20 -i 0.2 10.200.0.7` | from which hop loss starts |
| `nstat_pc` | PC | `nstat` checksum and retransmission counters around a short ping burst | corruption (checksum errors arrive) vs loss (nothing arrives) |
| `ospf_neighbors_path` | path | `vtysh -c 'show ip ospf neighbor'` | adjacency missing against the design |
| `routes_path` | path | `vtysh -c 'show ip route ospf'` | routes missing |
| `link_counters_path` | path | `ip -s link` | interface errors and drops (expected silent on veth: a realistic low-value check) |
| `tc_services` | svc | `tc -s qdisc show dev eth0` | delay or shaping on the DNS server or load balancer |
| `named_status` | svc (`dns_server`) | `pgrep -a named` | resolver process dead |

The commands, exact label sets and parsers are frozen in `tools/README.md` after the parsers are
tested against the RECON.md outputs.

Every run records: raw output, wall-clock seconds around `docker exec`, output lines, output tokens
(tiktoken `cl100k_base`), bytes the test sent (tx_bytes delta on the vantage host), devices touched.

## 5. Repairs, verification, rollback

- One repair per fault type. Every repair moves the network *toward its intended design* (§10,
  `lab.py`): restore a configuration, remove an anomaly, or restart a service. A repair that finds
  nothing to change is a no-op and costs its measured time.
  - `dns_service_down`: restart `named` (always acts: a restart when `named` was healthy empties its cache).
  - `host_incorrect_dns`: restore the intended `resolv.conf` on the ticket PC.
  - `dns_lookup_latency`: remove a non-default root qdisc on `dns_server` eth0.
  - `netem_random_loss`, `link_packet_corruption`, `link_capacity_bottleneck`: inspect the cables of the
    ticket path in order and replace the first faulty one (remove NIKA's proxy). The three share one
    physical procedure, so a confusion between them still restores service; diagnosis is still
    scored per root cause, and the repair matrix measures the equivalence rather than assuming it.
  - `ospf_neighbor_missing`: on the path routers, restore an OSPF configuration that lost its
    `network` lines and restart FRR; if none did, restart FRR on the path router with fewest
    adjacencies against the design (always acts: a needless restart drops that router's adjacencies).
  - `host_incorrect_gateway`: restore the intended default route on the ticket PC.
  - `incast_traffic_network_limitation`: stop flood senders and remove non-default qdiscs on the
    load balancer.
- **No rollback.** Because a repair only restores intended state, undoing a repair that did not
  fix the problem would re-create a known-bad state. The risk of a wrong repair is its side effects
  (restarts), which the repair matrix (E2) measures instead of the prototype's assumed 30%.
- **Verify** = the user check on the ticket PC after the repair's settling time: `dig` answers
  10.200.0.7 *and* `curl http://web99.local/` returns 200 within 3 s. Settling time T_settle(r) = 95th
  percentile of measured time-to-stable-service for that repair (tuning runs).
- **New failures**: after every repair, the health probe (both PCs' user checks, OSPF full
  adjacencies against the design, `named` and nginx up) is compared with the probe taken just before
  the repair; anything healthy before and broken after counts as a new failure.
- **Reset** (experiment bookkeeping, never seen by the agent): the ground-truth reversal, restart of
  `dhcrelay` on both distribution routers, then the health probe; if it fails, the session is
  closed and a fresh `campus_lan` is started.

## 6. Cost model v1.0 (all terms in seconds)

### 6.1 Incident cost
$$C_{\mathrm{inc}} = \sum_k c(t_k\mid b_{k-1}) + \sum_j \big[c_{\mathrm{rep}}(r_j) + \mathbf 1[\text{new failure}_j]\,c_{\mathrm{dmg}}(r_j)\big] + c_{\mathrm{agent}} + \mathbf 1[\text{escalated}]\,c_{\mathrm{esc}} + \omega\,N_{\mathrm{users}}\,T_{\mathrm{restore}}$$

In words: incident cost = cost of every test + cost of every repair + clean-up of any new failure
+ the agent's own running cost + the human's time if escalated + users affected × time to restore.

### 6.2 Test cost
$$c(t\mid b) = \bar x_{\mathrm{run}}(t\mid b) + R(t) + \lambda_U\,U(t), \qquad \bar x_{\mathrm{run}}(t\mid b) = \sum_f b_f\,\tilde x_{\mathrm{run}}(t\mid f)$$

Test cost = expected running time under the current belief + reading effort + priced traffic.
$\tilde x_{\mathrm{run}}(t\mid f)$ is the median measured wall-clock time of tool t under fault f
(tuning runs): a `dig` that times out is slow, so its expected cost rises with the belief in DNS
faults. Operating effort O(t) of the interim report is not a separate term (D4): touching more
devices is already paid for in measured time.

### 6.3 Reading effort (D2, D5)
- **R2** (seconds) $= a + b_{vs}\,n(t) + b_{hh}\log_2 C(t)$: start-up + scanning time per output line
  + decision time per bit of choice. n(t) = median output lines of t; C(t) = number of labels t can
  return.
- **R3** (seconds) $= t_{\mathrm{tok}}\,L_{\mathrm{tok}}(t)$: seconds per token × median output tokens,
  with $t_{\mathrm{tok}} = p_{\mathrm{ref}} / \rho_h$ — the reference model reader's dated input price
  per token divided by the operator rate, the same conversion as the agent's own cost (D1, D7).
  Reference reader: `claude-sonnet-5-5` at 2.00 USD per million input tokens (price read 2026-10-14),
  so $t_{\mathrm{tok}}$ = 1.44 × 10⁻⁴ s per token.
- **R2 constants are published reference values**, fixed now: a = 1.2 s (one mental operator,
  Kieras 2001; Card, Moran & Newell 1980 measured 1.35 s), b_vs = 0.08 s per line (visual search) and
  b_hh = 0.08 s per bit (Hick–Hyman decision time), both Cockburn, Gutwin & Greenberg 2007.
- **Why no in-house timing.** Our own team's average reading time is not a reference: four people
  who built the tools and know the faults are neither independent nor representative operators, and
  another group could not reproduce the value. The reference values come from controlled laboratory
  measurements that others have cited and reused; their weakness — they were measured on menus,
  keyboards and text, not command output — is the gap G1 of the interim report and is handled by
  sweeping every constant (§9.3), not by a small sample of our own.
- R is a fixed attribute of the tool, identical for every arm. Under R2 the reader is a human
  operator checking the output; under R3 it is a model reading it. The two give very different
  weights to reading (about 3.4 s against 0.04 s for one `dig` output), and comparing the agents'
  behaviour under each is the test of R2 and R3 that D2 asks for.

### 6.4 User impact and cap (D3)
$U(t)$ = bytes the test sends × router hops crossed; $\lambda_U = 8 / C_{\mathrm{nom}}$ seconds per
byte-hop with nominal link capacity $C_{\mathrm{nom}}$ = 1 Gbit/s (a design value for a campus
link: the emulated veth links have no capacity of their own). **Cap**: a test whose average sending
rate exceeds 1% of $C_{\mathrm{nom}}$ (10 Mbit/s, the VScope precedent) is removed from the
candidate set.

### 6.5 Repairs, agent, escalation, outage
- $c_{\mathrm{rep}}(r) = x_{\mathrm{run}}(r) + T_{\mathrm{settle}}(r) + c(\text{verify}) + \lambda_U U(r)$, measured.
- $c_{\mathrm{dmg}}(r)$ = measured time to clear the new failure (rollback + settle + re-verify).
- $c_{\mathrm{agent}} = (n_{\mathrm{in}}p_{\mathrm{in}} + n_{\mathrm{out}}p_{\mathrm{out}})/\rho_h$, with the
  provider's price list dated in the run log and $\rho_h$ = 50 USD per hour of operator time (assumed;
  swept). Bayesian arms cost their measured CPU time.
- $c_{\mathrm{esc}} = T_h$ = 900 s of human handling (assumed; swept); service counts as restored
  $T_h$ after the hand-over.
- Outage: ω = 1 (a user-second weighs as much as an operator-second); $N_{\mathrm{users}}$ = PCs whose
  user check fails right after injection (measured); $T_{\mathrm{restore}}$ = injection → verified service.

### 6.6 Repair threshold (D8)
Myopic rule: repairing now risks a wrong repair with probability 1 − b_r; one more test costs about
$c_{\mathrm{ref}}$. Repair when $(1-b_r)\,\bar c_{\mathrm{wrong}}(r) \le c_{\mathrm{ref}}$, i.e.
$$\tau(r) = \mathrm{clip}\Big(1 - \frac{c_{\mathrm{ref}}}{\bar c_{\mathrm{wrong}}(r)},\ 0.70,\ 0.99\Big)$$
with $\bar c_{\mathrm{wrong}}(r)$ = measured mean cost of applying r when it is wrong (its time,
settle, failed verify, rollback, p̂_new(r) × c_dmg(r), and the outage accrued meanwhile) from the
wrong-repair matrix (§8.2), and $c_{\mathrm{ref}}$ = median test cost. In words: the more a wrong
repair costs, the surer the agent must be. This *cost-dependent schedule* is compared with fixed
τ ∈ {0.7, 0.8, 0.9, 0.95}, the same schedule for every arm.

### 6.7 Constants table

| Symbol | Value | Unit | Source | Sensitivity sweep |
|---|---|---|---|---|
| a, b_vs, b_hh | 1.2, 0.08, 0.08 | s, s/line, s/bit | Kieras 2001; Cockburn et al. 2007 | ×0.5, ×2 |
| t_tok | 2.00 USD/MTok ÷ ρ_h = 1.44 × 10⁻⁴ | s/token | Anthropic price list, 2026-10-14; rule of D7 | price 0.042 (Jev) and 10.00 (Fable) USD/MTok |
| C_nom | 1 | Gbit/s | design value | 0.1, 10 |
| cap | 1 | % of C_nom | VScope | 0.1, 10 |
| ρ_h | 50 | USD/h | assumed | 10, 250 |
| T_h | 900 | s | assumed | 300, 1800 |
| ω | 1 | — | assumed | 0, 0.1, 10 |
| α (likelihood smoothing) | chosen by CV | counts | §7.1 | — |

## 7. Agent and arms

### 7.1 Shared parts
- **Hypotheses**: the 9 Must faults, uniform prior; the ticket is observation 0.
- **Likelihoods** $L_t[o,f]$ from the tuning bank with additive smoothing α, chosen from
  {0.1, 0.25, 0.5, 1} by leave-one-instance-out log-loss on tuning data only.
- **Exact belief**: $b_k \propto b_{k-1} \cdot L_{t_k}[o_k,\cdot]$; failed verification of repair r:
  $b \propto b\cdot P(\text{verify fails}\mid f)$ with $P(\cdot\mid f=r)$ = measured failure rate of the
  correct repair, $P(\cdot\mid f\neq r)$ = measured rate at which r fails on fault f.
- **Information gain** $\mathrm{EIG}(t\mid b) = H(b) - \sum_o P(o\mid b)\,H(b^{(o)})$, bits.
- **Stopping**: repair $r^*=\arg\max b$ when $b_{r^*} \ge \tau(r^*)$; escalate when the best test's EIG <
  0.01 bit, after K_max = 20 tests, or after J_max = 3 failed repairs. Tests may repeat (each run
  is a fresh measurement).

### 7.2 Arms (only the source of belief and the test-choice rule change)

| Arm | Belief | Next test | Role |
|---|---|---|---|
| A | exact Bayes | fixed order, cheapest expected cost first, cycling | deck baseline |
| B | leaf class frequencies of a cost-sensitive tree (ID3, split = gain ÷ cost, depth ≤ 6, ≥ 5 incidents per leaf), trained on 2,000 tuning incidents | the tree's next node | deck baseline |
| C | language model, top-k verbalised probabilities (Tian et al. 2023), lettered options, no "none of the above", rest of the mass spread evenly | EIG ÷ cost | control |
| D | Jev typed choice question: one probability per option | EIG ÷ cost | contribution |
| E | exact Bayes | EIG ÷ cost | reference |
| E×k | exact Bayes, reported as $b^k$ renormalised, k ∈ {0.5, 2, 3} | EIG ÷ cost on the reported belief | calibration manipulation (H1–H3) |

E×k changes calibration and nothing else: the internal posterior stays exact and only the belief
the agent acts on is sharpened (k > 1, overconfident) or flattened (k < 1). This tests the
mechanism on real measurements even before any model API is available.

## 8. Experiments

| ID | What | Size | Output |
|---|---|---|---|
| E0 | Identifiability check: every fault injects, persists, is visible, is cleared | 9 faults × 1 | `docs/RECON.md` |
| E1 | **Observation bank**: every tool, K = 5 runs, on every fault instance and on healthy | 9 faults × 6 instances (3 tuning, 3 scoring) + 6 healthy | `results/bank/*.jsonl.gz` |
| E2 | **Repair matrix**: every repair on every fault (wrong ones included) | 9 × 9 pairs on tuning instances; correct × 5, wrong × 1, plus a second run of any wrong pair whose first run changed something or caused a new failure | `results/repair_matrix.csv` |
| E3 | *Withdrawn* (deviation 14): an in-house reading-time study is not a reference | — | — |
| E4 | **Main comparison (trace-driven)**: all arms on the same scoring incidents, replayed from E1 and E2 | 540 incidents per arm per τ (9 faults × 3 instances × 20) | `results/incidents_replay.csv` |
| E5 | **Live validation**: arms A, B, E end to end on the real network | 9 faults × 2 per arm, τ = 0.9 | `results/incidents_live.csv` |
| E6 | Sensitivity and trade-off analyses (§9.3) | replay | `results/sensitivity/*.csv` |

**Why trace-driven.** A live incident takes 1–3 minutes, so 540 incidents × 6 arms × 4 thresholds
live would take weeks. Each tool's behaviour under each fault is therefore *measured* live (E1, E2),
and agents are compared by replaying those measurements: when an agent runs tool t during scoring
incident i, it receives one of the K recorded outputs of t on i's fault instance, with its measured
runtime. Every arm faces identical incidents (a paired design), and E5 checks that replay predicts
what happens live. Replay assumes that a tool's output depends on the fault instance, not on the
tests run before it; E5 is where that assumption is tested.

## 9. Metrics and analysis plan

### 9.1 Per incident (the `IncidentResult` row, `contracts.py`)
Cost and its components; tests; repairs; wrong repairs; first repair correct; confidence at each
repair; new failures; escalated; restored; time to restore; tokens.

### 9.2 Primary analysis
- Unit of analysis: the incident. Incidents are paired across arms (same seed).
- **Primary measure**: mean $C_{\mathrm{inc}}$ per arm and τ, with 95% percentile bootstrap intervals
  (10,000 resamples of incidents, seed 20261014), paired differences between arms the same way,
  plus Wilcoxon signed-rank tests with Holm correction over the planned comparisons
  (E vs A, E vs B, E vs E×3, E vs E×0.5, and D vs C when available).
- **Safety**: wrong repairs per 100 repairs (not per 100 incidents, which hides escalations).
- **Calibration**: at every repair decision, confidence = belief in the repaired cause, correct =
  it was the true fault. ECE with 10 equal-width bins; multi-class Brier score on the full belief
  vector; reliability diagram.
- Every result is reported per fault as well as overall (an overall mean can hide one fault where an
  arm always fails).

### 9.3 Sensitivity and trade-off (E6)
1. One-at-a-time sweep of every constant in §6.7.
2. R2 versus R3 as the reading effort (full rerun).
3. For every logged decision, the smallest relative change in the best test's cost that would make
   the runner-up win (how fragile each choice is).
4. Random log-normal perturbation of all tool costs (σ = 0.5, 200 draws): how often the ranking of
   arms by mean cost survives.
5. Cost-dependent τ(r) versus fixed τ.
6. Measured costs versus the work plan's 1–5 effort units, to isolate the effect of measuring costs.

## 10. Software architecture

```
contracts.py       records passed between streams (GroundTruth, ToolResult, RepairResult, IncidentResult, StepRecord)
lab.py             session discovery, docker exec with timing, NIKA CLI calls, PC hardening
faults/            inject(), reset(), incident sampler, our netem loss fault (NIKA proxy helper)
tools/             one function per tool, parsers -> labels, bank campaign (E1), likelihood tables, arm A
repair/            repair(), verify(), new-failure probe, rollback, repair matrix (E2), arm B
cost/              constants (frozen JSON), test/repair/incident cost, tau schedule, reading-effort fits
agent/             belief, EIG, policies, arms C/D/E/E×k, environments (LiveEnv, ReplayEnv), incident runner
experiments/       one script per experiment E1–E6, plus the leakage check
analysis/          statistics, tables and figures for the report
results/           committed CSVs and the compressed bank; results/raw/ is ignored by git
docs/              this file, RECON.md, SOP.md (how to run), DATA.md (data dictionary), TEST_REPORT.md, DEVIATIONS.md
tests/             offline unit tests (default) and live smoke tests (pytest -m live)
```

The agent sees the world only through an `Environment` with `run_tool`, `repair`, `verify`,
`rollback`. `LiveEnv` calls the network; `ReplayEnv` serves recorded measurements. The agent code
is the same in both, which is what makes the live validation meaningful.

## 11. Scope, schedule, roles, risks

**MoSCoW.** *Must*: 9 faults, loop with repair and verification, arms A, B, E, E×k, measured costs,
τ from failures, E1–E2, E4–E6, report, defense. *Should*: arms C and D (blocked on API keys).
*Could*: the other 16 root causes, the cost-dependent schedule tuned per fault. *Won't*: compound faults, a second topology, production networks, fine-tuning.

| Gate | Date | Criterion |
|---|---|---|
| Method freeze | 2026-10-14 | this file |
| G1 | 2026-10-30 | loop runs live on all 9 faults; all arms pass the smoke test; thresholds frozen |
| Milestone | 2026-11-09 | end-to-end pipeline + comparison of basic agents, LaTeX report, presentation |
| G2 | 2026-11-22 | results frozen (including C and D if keys arrived by 2026-11-15) |
| Submit | 2026-12-09 | Moodle deadline 2026-12-10; defense 2026-12-11 |

**Roles (RACI, one Accountable per package).** faults/: A = Yuba · tools/: A = Amani ·
repair/: A = Sid Ahmed · cost/, agent/, integration, report: A = Hichem. Each owner reviews their
package, reruns its smoke test from a fresh clone, and defends it.

**Risks.**

| Risk | Trigger | Response | Owner |
|---|---|---|---|
| A fault heals itself or fails to inject | E0 | harden (§3.2) or replace by the nearest NIKA fault, logged | Yuba |
| Replay does not predict live behaviour | E5 disagreement outside intervals | report live results as primary for that fault, discuss | Hichem |
| No API keys by 2026-11-15 | date | report H4 as not run; C and D stay tested on recorded outputs | Hichem |
| Laptop or Docker failure mid-campaign | runner error | every campaign is resumable from its JSONL log | Hichem |
| Tuning data leaks into scoring | leakage check | run refuses to start | Hichem |

## 12. Deviations
See `docs/DEVIATIONS.md`. Nothing above changes without an entry there.
