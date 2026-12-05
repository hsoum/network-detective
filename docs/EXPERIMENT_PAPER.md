# AI Network Detective — the experiment, explained for the team

**Internal study paper. Not the hand-in report.** Dr. Dutta's rule is that the report text must be
written by us, in our own words. This paper exists so that all four of us understand what was done
and why, and can answer questions at the defense. Read it, check it against the code and the
numbers, then write the report yourselves from `report/FACTS.md`. Do not paste from here.

State of the data: frozen 2026-11-12 and corrected 2026-12-05 (DEVIATIONS 27 to 30: user count of intermittent faults, so every cost rose by about 3 s; clustered analysis added), live session `20261112-003622-68537a`, NIKA commit `6b4f58a`.
Every number below comes from a file under `results/`; section 12 says how to regenerate each one.
Arms C and D on local and vendor models are in section 9; they are exploratory.

How to read it: each section starts in plain words, then gives the technical term, then the
numbers. Section 13 is a glossary. Section 14 lists questions a jury may ask.

---

## 1. Summary in ten lines

1. A user calls: "the website does not load". Nine different faults can cause that call.
2. An agent has 15 diagnostic tests and 9 repairs. Each test costs time. A wrong repair costs more time and may break something else.
3. We asked: which way of choosing the next test, and of deciding when to repair, restores service at the lowest total cost in seconds?
4. We built the faults on an emulated campus network (NIKA), measured every test under every fault (E1) and every repair on every fault, wrong ones included (E2).
5. We then replayed those measurements to compare six agents on exactly the same 520 incidents (E4), and checked the replay against 54 real incidents (E5).
6. On this recorded bench the agent that picks the test with the most information per second (arm E) has the lowest mean cost: 85.6 s per incident, against 97.4 s for a fixed order (A) and 205.4 s for a decision tree (B).
7. E uses 65% fewer tests than A (1.83 against 5.24) and makes fewer wrong repairs (2.4 per 100 against 5.1).
8. Making the agent overconfident on purpose (E×2, E×3) raises wrong repairs to 8.9 and 12.0 per 100. Its mean cost is 4 to 5 s higher, a gap that does not hold when the instance is the unit (section 8.2b).
9. Two of our five predictions held (H0, H2), two did not (H1, H3), one could not be run as registered (H4). We report all of them.
10. Replay ranks the agents correctly but under-states absolute cost: for 23 of the 27 arm-and-fault pairs live incidents cost 1.1 to 4.3 times more (section 8.6).

---

## 2. The research question

### 2.1 From the subject to our question

The subject question, from Dr. Dutta: *can an agent restore network service with fewer diagnostic
actions while avoiding repairs made on insufficient evidence?*

Two things are in tension. More tests give more certainty but take time while users wait. Fewer
tests are faster but the repair may be wrong. So the agent needs two rules:

- **which test next** — the *test-selection policy*;
- **when to stop testing and repair** — the *stopping rule*, here a threshold τ on the agent's confidence.

Our question: when an agent picks its next test by information gain per second of cost and repairs
once its belief in a cause reaches τ, does the *calibration* of that belief decide whether "repair
only when sure" keeps repairs safe, and at what cost?

*Calibration* in plain words: when the agent says "I am 90% sure", is it right 90% of the time?

### 2.2 Why hypotheses were written before the data

In research methodology this is called *pre-registration*. If you look at results first and then
choose what to test, you will always find something that "works". So on 2026-10-14, before any
scored incident existed, `docs/DESIGN.md` fixed the hypotheses and the exact rule that decides each
one. Anything changed later is written in `docs/DEVIATIONS.md` with its date and reason (32 entries).

| ID | Prediction in plain words | Rule that decides it (fixed in advance) |
|---|---|---|
| H0 | Choosing tests by information per cost is cheaper than a fixed order and than a decision tree. | The 95% interval of the paired cost difference (E − A) and (E − B) lies below 0 at τ = 0.9. |
| H1 | A calibrated belief keeps wrong repairs within the promise 1 − τ; an overconfident one does not. | E's wrong-repair rate ≤ 1 − τ at all four τ, **and** E×3's lower Wilson bound > 1 − τ at τ ≥ 0.9. |
| H2 | No free lunch: at the same wrong-repair rate, the calibrated agent costs no more. | Interpolate the overconfident arm's cost at E's wrong-repair rate; the difference interval includes 0 or favours E. |
| H3 | The gap between promised and real safety grows with calibration error. | Spearman correlation between ECE and (real − promised wrong rate) is > 0 with an interval excluding 0. |
| H4 | A model that returns typed probabilities (Jev) is better calibrated than a language model that writes its probabilities in text. | Needs API access to Jev. |

A prediction that fails is a result, not a failure of the project. We report it as found.

---

## 3. The testbed

### 3.1 The network

NIKA scenario `campus_lan`, small size, emulated with Kathará on Docker (20 containers) on one
laptop. Two user PCs (`pc_1_1_1_1`, `pc_2_1_1_1`), each behind a distribution router. Three core
routers in an OSPF ring. A server network holding a DNS server (BIND, 10.200.0.2) and a load
balancer (nginx, 10.200.0.7) in front of three web backends. The service is the page
`http://web99.local/`.

Why emulation and not simulation: the commands are the real ones (`dig`, `ping`, `vtysh`, `tc`),
their output is real text, and their run time is real. That matters because our cost unit is time.

### 3.2 The nine faults

| Fault | What is broken | Where | Severity |
|---|---|---|---|
| `dns_service_down` | the DNS process is killed | DNS server | — |
| `host_incorrect_dns` | the PC points to a wrong resolver | ticket PC | — |
| `dns_lookup_latency` | delay on the DNS server's interface | DNS server | 500, 1000, 2000 ms |
| `netem_random_loss` | packets dropped on a link | a path link | 10, 20, 30% |
| `link_packet_corruption` | packets corrupted on a link | a path link | 10, 20, 30% |
| `ospf_neighbor_missing` | a router stops speaking OSPF | a path router | — |
| `host_incorrect_gateway` | the PC's default route is wrong | ticket PC | — |
| `link_capacity_bottleneck` | a link is capped | a path link | 200, 400, 800 kbit/s |
| `incast_traffic_network_limitation` | delay + rate cap at the load balancer | load balancer | 100, 300 ms |

**Why severities vary.** Our prototype showed that when every test gives a clean answer, a cheap
fixed order is already near the best and a smart agent has nothing to win. Mild faults produce
ambiguous symptoms, which is where the choice of test matters. The floors (10% loss, not 5%) come
from measurement: at 8% loss the page loaded normally, so no user would have called.

### 3.3 Three fixes to the testbed, and why each was needed

Found during the identifiability check (E0, `docs/RECON.md`), before any measurement:

- **The network healed one fault by itself.** The PCs renew a DHCP lease every 30 s, and the renewal rewrote the resolver file. A wrong resolver was gone within 30 s. We disabled that rewrite. Without this, the fault would vanish while the agent was diagnosing it.
- **Link faults blacked out the PC.** NIKA's cable proxy on a distribution uplink killed the DHCP relay, so the PC lost its address: a "10% corruption" became 100% loss. Link faults are therefore placed only on core–core and core–server links.
- **The command path was too slow.** `nika exec` adds about 1.2 s per call; `docker exec` adds about 0.15 s. A constant added to every test changes which test has the best information-per-second ratio, so the agent uses the fast path.

Lesson worth stating at the defense: a testbed must be validated before it is used. If a fault does
not persist, or is not visible, any result built on it is wrong.

### 3.4 What an incident is

One incident = (fault, location, severity, ticket PC, seed). After injection, the *user check* runs
on the ticket PC: does `dig` answer and does the page load within 3 s? The first abnormal check is
the **ticket**, what the user would report. If all five checks pass, the fault is *invisible* and is
excluded, and counted: 2 of 54 instances, both packet corruption at 10%.

---

## 4. What the agent can do

### 4.1 Fifteen tests

Each test is one fixed command at one fixed place, and a parser turns the raw text into a short
**label** (for `dig`: ok, slow, timeout, refused, servfail, wrong_answer). Labels are what the
agent reasons on. Examples: `dig_name` and `dig_server` (is DNS broken, and is it the client or the
server?), `resolv_conf`, `curl_web`, `ping_web`, `ping_gateway`, `route_default`, `traceroute_web`,
`mtr_web`, `nstat_pc` (corruption shows checksum errors, loss shows nothing), OSPF neighbours and
routes on the path routers, link counters, `tc_services`, `named_status`. Full list: DESIGN §4.

One test, `link_counters_path`, is expected to say nothing useful on virtual links. It is kept on
purpose: a real toolbox contains low-value checks, and a good agent should learn to skip them.

### 4.2 Nine repairs, verification, new failures

One repair per fault type. Every repair moves the network back toward its intended design (restore
a file, remove an anomaly, restart a service). Consequences:

- **No rollback.** Undoing a repair that restores intended state would re-create a bad state. The risk of a wrong repair is its side effects (a needless restart), and we measure them. The clean-up step in the incident record is an estimated charge taken from the repair matrix, not an executed operation (deviation 28).
- **"Restored" is narrow.** It means the ticket user's check passed after one of the agent's own repairs. The rest of the network may still carry a new failure; live, only the reset between incidents cleans it up.
- **Verify** = the user check after a settling wait. The wait is the 95th percentile of measured time-to-stable-service for that repair.
- **New failure** = something healthy before the repair and broken after it (health probe on both PCs, OSPF adjacencies, DNS and web processes).
- Loss, corruption and bottleneck share one physical repair (replace the faulty cable). So confusing them still restores service. We did not assume this; the repair matrix measured it (17 cases).

### 4.3 When the agent gives up

It **escalates** to a human when no test would bring at least 0.01 bit of information, after 20
tests, or after 3 failed repairs. Escalation is charged 900 s of human time.

---

## 5. The cost model: everything in seconds

### 5.1 Why one unit

To compare "one more test" with "risk a wrong repair" you need a common unit. Dr. Dutta's answer
(decision D1): seconds. Nothing is added up before it is in seconds.

### 5.2 The incident cost

In words:

> incident cost = cost of every test + cost of every repair + clean-up of any new failure
> + the agent's own running cost + human time if escalated + users affected × time to restore

$$C_{\mathrm{inc}} = \sum_k c(t_k) + \sum_j \big[c_{\mathrm{rep}}(r_j) + \mathbf 1[\text{new failure}_j]\,c_{\mathrm{dmg}}(r_j)\big] + c_{\mathrm{agent}} + \mathbf 1[\text{escalated}]\cdot 900 + \omega\,N_{\mathrm{users}}\,T_{\mathrm{restore}}$$

The last term is the *outage term*: while the agent works, users wait. With ω = 1, one second of a
waiting user weighs as much as one second of operator time. For arm E at τ = 0.9 the 85.6 s split
as: tests 4.4, repairs 33.2, outage 48.0. **Most of the cost is waiting and repairing, not testing.**
That explains why saving tests only saves about 12 s against arm A.

### 5.3 The cost of one test

> test cost = expected run time + reading effort + priced traffic

- **Run time** is measured, per tool and per fault. A `dig` that times out is slow, so the expected cost of `dig` rises when the agent believes in a DNS fault. The cost of a test depends on what the agent currently believes.
- **Reading effort (R2)**: someone has to read the output. $R = 1.2 + 0.08 \times \text{lines} + 0.08 \times \log_2(\text{number of labels})$ seconds. The three constants come from published laboratory studies (Kieras 2001; Cockburn et al. 2007), not from timing ourselves. Four people who built the tools are not a reference sample.
- **Traffic**: bytes sent × hops crossed, priced on a nominal 1 Gbit/s link. A test above 1% of that capacity is forbidden.

A second reading model, **R3**, treats the reader as a language model: seconds per token from a
dated token price and the operator rate. Dr. Dutta asked us to test both (D2).

### 5.4 What is measured and what is assumed

| Measured on our testbed | Taken from published studies | Assumed, then swept |
|---|---|---|
| run time of every test and repair, settling waits (0 to 29.5 s), cost of a wrong repair (31.7 to 73.9 s), probability of a new failure (0 to 0.30), verification time (1.15 s) | reading constants a, b_vs, b_hh | escalation time 900 s, operator rate 50 USD/h, outage weight ω = 1, link capacity 1 Gbit/s |

Being clear about this column by column is the honest answer to "where do your numbers come from?".
The assumed ones are the reason section 8.5 exists.

### 5.5 The repair threshold

Plain rule: repair when you are sure enough. "Sure enough" is τ. We ran fixed τ = 0.7, 0.8, 0.9,
0.95, and a *cost-dependent schedule*: the more a wrong repair costs, the surer the agent must be,

$$\tau(r) = \mathrm{clip}\Big(1 - \frac{\text{median test cost}}{\text{mean cost of a wrong repair } r},\ 0.70,\ 0.99\Big).$$

---

## 6. How the agent reasons

### 6.1 Belief

The agent keeps a **belief**: one probability per fault, summing to 1. It starts uniform (1/9 each).
The ticket is the first observation.

After each test it updates with **Bayes' rule**:

> new belief in a fault ∝ old belief in it × probability of seeing this label if that fault were the cause

$$b_k(f) \propto b_{k-1}(f)\cdot P(\text{label}\mid f)$$

The table $P(\text{label}\mid f)$ is the **likelihood table**. We did not invent it; it is estimated
from E1 (section 7.1).

*Illustration with invented round numbers.* Suppose only three faults remain, each at 1/3: DNS down,
wrong resolver, loss. The agent runs `dig_server` (ask the DNS server directly) and gets "timeout".
Say the tables give P(timeout | DNS down) = 0.9, P(timeout | wrong resolver) = 0.05,
P(timeout | loss) = 0.2. Multiply: 0.30, 0.017, 0.067. Divide by the sum 0.383: belief becomes
0.78, 0.04, 0.17. One test moved "DNS down" from 33% to 78%. Not yet 90%, so with τ = 0.9 the agent
tests again.

A failed verification is also evidence: if the repair for fault r did not restore service, belief
in r drops, using the measured rate at which that repair fails on each fault.

### 6.2 Doubt, and what a test is worth

Doubt is measured with **Shannon entropy** $H(b) = -\sum_f b_f \log_2 b_f$, in bits. Nine equally
likely faults = 3.17 bits. One certain fault = 0 bits.

The **expected information gain** (EIG) of a test is how much doubt it removes on average, over the
labels it might return:

$$\mathrm{EIG}(t) = H(b) - \sum_o P(o\mid b)\,H(b^{(o)})$$

A test whose answer you can already predict is worth 0 bits, however sophisticated it is.

### 6.3 The selection rule

Arm E picks the test with the largest **EIG ÷ cost**: bits per second. A cheap test that halves the
doubt beats an expensive one that removes slightly more.

### 6.4 The arms

Only two things change between arms: where the belief comes from, and how the next test is chosen.

| Arm | Belief | Next test | Why it is in the study |
|---|---|---|---|
| A | exact Bayes | fixed order, cheapest first | baseline: a checklist |
| B | class frequencies in the leaf of a decision tree trained offline | the tree's next node | baseline: a runbook learned from past incidents |
| E | exact Bayes | EIG ÷ cost | the reference agent |
| E×0.5 | exact belief flattened (raised to power 0.5, renormalised) | EIG ÷ cost | underconfident on purpose |
| E×2, E×3 | exact belief sharpened (power 2, 3) | EIG ÷ cost | overconfident on purpose |
| C | a language model writes its top-3 causes with probabilities | EIG ÷ cost | control for D |
| D | a model returns one typed probability per option | EIG ÷ cost | intended contribution |

**The logic of the E×k arms** is the core of the experimental design. To show that calibration
*causes* a change in safety, change calibration and nothing else. E×3 has the same tests, the same
tables, the same incidents as E. Only the confidence it acts on is inflated: a true 70% becomes
93% or more. Any difference in outcome between E and E×3 is therefore due to miscalibration. In
methodology terms this is a *controlled manipulation of one independent variable*.

A and E share the same belief; they differ only in test choice. So E − A isolates the value of
choosing tests well.

---

## 7. The experiments, and the logic of each

| ID | What | Why it exists |
|---|---|---|
| E0 | each fault injected once, by hand | check that faults inject, persist, are visible, are cleared |
| E1 | observation bank | measure what every test shows under every fault |
| E2 | repair matrix | measure what every repair does on every fault, wrong ones included |
| E3 | withdrawn | an in-house reading-time study is not a reference (deviation 14) |
| E4 | replay | compare the arms on identical incidents |
| E5 | live validation | check that replay predicts reality |
| E6 | sensitivity | check that the conclusion does not hang on one constant |

### 7.1 E1 — the observation bank

Every tool run 5 times on each of 60 instances: 9 faults × 6 instances (3 for tuning, 3 for
scoring) + 6 healthy networks. Each run stores the raw output, the wall-clock time, the output
lines and tokens, and the bytes sent.

From the **tuning** half we count how often each tool gives each label under each fault. That is
the likelihood table. Counts are *smoothed* (a small α added to every cell) so that a label never
seen in 15 runs is not treated as impossible. α = 0.1 was chosen among four values by
leave-one-instance-out validation: hide one instance, predict it from the others, keep the α with
the best score (log-loss 0.101).

**Tuning and scoring never mix.** Tuning seeds are 0–999, scoring seeds 1000 and above, and
`experiments/check_leakage.py` refuses to start a run if a tuning instance appears in scoring. Same
idea as train/test split in machine learning: an agent tested on the data its tables were built
from would look better than it is.

Why 5 runs: tests are noisy (a ping at 10% loss sometimes loses 0 packets of 20). Repeats capture
that the same fault does not always show the same label.

### 7.2 E2 — the repair matrix

Every repair applied to every fault: 9 × 9. Correct pairs 5 times, wrong pairs once, and a second
time when the first run changed something. 117 jobs, 147 measured attempts: 45 correct, 102 wrong.

What it gives: how long each repair takes to settle; what a wrong repair costs (31.7 to 73.9 s);
how often a repair breaks something else (17 of 147 attempts); and that 17 wrong repairs still
restored service (the shared cable repair).

Why it matters: the prototype *assumed* a wrong repair fails 30% of the time. An assumed penalty
makes the conclusion depend on the assumption. Here the penalty is measured. This is decision D8:
"define τ from the experiments' failures".

### 7.3 E4 — the main comparison, by replay

A live incident takes 1 to 3 minutes. Six arms × five thresholds × 520 incidents live would take
weeks. So the comparison is **trace-driven**: when an agent runs tool *t* during a scoring incident,
it receives one of the 5 recorded outputs of *t* on that fault instance, with its measured run time.
Repairs are answered from E2.

- 26 visible scoring instances × 20 replays = **520 incidents per arm per threshold**; 15,600 in total.
- **Paired design**: every arm faces the same 520 incidents with the same seeds. Differences between arms are then not due to one arm drawing easier incidents. This is why we analyse *paired differences*.
- The agent code is identical live and in replay. It talks to an `Environment` object; only the object behind it changes (`LiveEnv` or `ReplayEnv`).

Replay makes one assumption: a tool's output depends on the fault, not on which tests were run
before. E5 tests that.

### 7.4 E5 — live validation

Arms A, B, E run end to end on the real emulated network: 9 faults × 2 × 3 arms = 54 incidents at
τ = 0.9, on fresh instances never seen in the bank. In methodology terms, E4 has high *internal
validity* (controlled, paired, large) and E5 checks *external validity* (does it hold outside the
replay?).

### 7.5 E6 — sensitivity

Several constants are assumed (section 5.4). If the ranking of arms flipped when escalation time
goes from 900 to 300 s, the result would be an artefact of our choice. E6 reruns the comparison
while changing constants. Seven analyses, results in section 8.5.

---

## 8. Results

### 8.1 Main table (replay, τ = 0.9, 520 incidents per arm)

| Arm | Mean cost, s [95% CI] | Tests | Wrong per 100 repairs | First repair correct | Escalated | Restored |
|---|---|---|---|---|---|---|
| A | 97.4 [89.6, 105.2] | 5.24 | 5.1 | 94.6% | 0% | 100% |
| B | 205.4 [163.3, 249.2] | 1.68 | 6.3 | 93.7% | 6.5% | 93.5% |
| E | 85.6 [78.9, 92.3] | 1.83 | 2.4 | 97.5% | 0% | 100% |
| E×0.5 | 91.3 [84.2, 98.2] | 3.13 | 2.2 | 97.7% | 0% | 100% |
| E×2 | 89.9 [82.8, 96.9] | 1.67 | 8.9 | 90.2% | 0% | 100% |
| E×3 | 90.5 [83.2, 97.8] | 1.50 | 12.0 | 90.2% | 0% | 100% |

Source: `results/analysis/tables/arm_summary.csv`. The intervals resample the 520 replays; the 520 replays come from 26 recorded instances, so section 8.2b gives the intervals that resample instances.

![Cost by arm](../results/analysis/figures/cost_by_arm.png)

How to read it:

- **E against A.** Same belief, different test choice. E needs 1.83 tests where A needs 5.24 (65% fewer; Rish et al. 2005 report 60–75% fewer probes for adaptive probing). E is also safer, because the tests it picks separate the faults better.
- **B is cheap on tests and expensive overall.** It asks few questions (1.68) but its tree cannot ask again when the answer is ambiguous. It then escalates in 6.5% of incidents, 900 s each: bottleneck 28%, corruption 22%, OSPF 13%. On the other six faults B and E cost the same to within 0.1 s.
- **Underconfident (E×0.5)** is as safe as E but runs 3.13 tests: it keeps testing when it already knows. Cost +5.7 s.
- **Overconfident (E×2, E×3)** runs fewer tests and repairs too early. Wrong repairs rise from 2.4 to 8.9 and 12.0 per 100. Cost +4.3 and +4.9 s.

Wrong repairs are counted **per 100 repairs**, not per 100 incidents. An agent that escalates
without repairing makes no wrong repair; per-incident counting would reward it for giving up.

### 8.2 Planned comparisons (paired, 520 pairs)

| Comparison | Mean difference, s [95% CI] | Adjusted p |
|---|---|---|
| E − A | −11.8 [−13.7, −10.1] | 5 × 10⁻⁶³ |
| E − B | −119.8 [−160.0, −81.4] | not quoted (see below) |
| E − E×3 | −4.9 [−7.2, −2.8] | 4 × 10⁻⁹ |
| E − E×0.5 | −5.7 [−6.4, −5.1] | 1 × 10⁻⁸⁵ |

Source: `results/analysis/tables/planned_comparisons.csv`.

The statistics, in plain words:

- **Bootstrap interval.** Redraw 520 incidents with replacement from our 520, recompute the mean difference, repeat 10,000 times, keep the middle 95%. No assumption that costs follow a bell curve, which they do not (a 900 s escalation is a huge outlier).
- **Wilcoxon signed-rank test.** Asks whether one arm is cheaper *in most pairs*, using ranks, not sizes. When most pairs are ties it is unstable (see E − B below).
- **Holm correction.** We run several tests; the more you run, the more likely one passes by chance. Holm makes each p-value stricter to compensate.

**The E − B line is the one to understand.** The mean difference is large (−119.8 s) and its
interval excludes 0, but its rank test is not worth quoting. In most incidents B and E take the same
decisions and differ only by the measured CPU time of the agent, a few microseconds, so the rank test
decides most pairs on noise. The p-value for E − B was 0.917 on 2026-11-12 and 0.65 on 2026-12-05 with
the same mean difference and the same interval: it is not reproducible, so we do not quote it
(deviation 30). The registered verdict uses the bootstrap interval, which is stable. The honest sentence
is: "E is cheaper on average because B sometimes fails badly (an escalation costs 900 s), not because E
is a little cheaper every time."

**8.2b. The same comparisons with the instance as the unit (added after the registered analysis).**

The 520 replays of an arm are 26 recorded instances × 20 replays, and the 20 replays of an instance share
the same recorded measurements. They are not 520 independent networks. So we added, next to the registered
analysis and without changing it, a version where the unit is the instance: differences are paired on
the seed inside an instance, averaged per instance, and the bootstrap resamples the 26 instances
(deviation 30). A per-instance difference below 0.05 s is called a tie: two arms that take the same
decisions differ only by measured agent CPU time.

| Comparison | Mean difference, s [95% CI over instances] | Instances favouring E / the other arm / ties | Holm p |
|---|---|---|---|
| E − A | −11.8 [−18.0, −6.6] | 20 / 6 / 0 | 4.0 × 10⁻⁵ |
| E − B | −119.8 [−212.2, −41.6] | 7 / 0 / 19 | 0.036 |
| E − E×3 | −4.9 [−12.4, +0.1] | 4 / 9 / 13 | 0.97 |
| E − E×0.5 | −5.7 [−8.3, −3.8] | 26 / 0 / 0 | 1.2 × 10⁻⁷ |

Source: `results/analysis/tables/clustered_comparisons.csv`. What changes in what we may say:

- E against A and against E×0.5 holds at instance level. A is cheaper than E on 6 of the 26 instances.
- E against B: E and B take the same decisions on 19 of 26 instances. The whole average advantage comes from the 7 instances where B escalates.
- E against E×3: the interval includes 0 and E×3 is cheaper on 9 instances. **"E is cheaper than E×3" does not hold at instance level.** The safety difference between them (2.4 against 12.0 wrong repairs per 100) is the finding, not the cost difference.
- Conclusions describe this recorded bench of 26 instances, not networks in general.

### 8.3 Calibration

![Reliability diagram](../results/analysis/figures/reliability_diagram.png)

| Arm | ECE | Brier |
|---|---|---|
| E | 0.003 | 0.046 |
| E×0.5 | 0.009 | 0.040 |
| A | 0.034 | 0.097 |
| B | 0.063 | 0.127 |
| E×2 | 0.080 | 0.169 |
| E×3 | 0.111 | 0.234 |

**ECE** (expected calibration error): group repair decisions by stated confidence, compare each
group's average confidence with its real success rate, average the gaps. 0 is perfect. E's 0.003
means its "90%" is right about 90% of the time. E×3's 0.111 means it is off by 11 points on average.
The manipulation did what it was built to do.

### 8.4 Verdicts on the hypotheses

| ID | Verdict | Why |
|---|---|---|
| H0 | **supported** | both intervals (E − A, E − B) are below 0 at τ = 0.9 |
| H1 | **not supported** | E keeps the promise at all four τ. E×3 breaks it clearly at τ = 0.95 (12.0%, interval [9.6, 14.9] against a promise of 5%). At τ = 0.9 the promise is 10% and the lower bound is 9.6%, just under. Our rule required a break at 0.9 too, so the rule is not met. |
| H2 | **supported, thinly** | only one of E's points falls inside the range where the comparison is possible (difference −0.07 s [−0.12, −0.03]) |
| H3 | **not supported** | ρ = −0.10 [−0.60, 0.45] over 16 points: no visible trend |
| H4 | **not run as registered** | no access to Jev; a local substitute is described in section 9 |

How to talk about H1: the direction is as predicted (overconfidence breaks the safety promise) but
our pre-registered rule was stricter than the data allow at τ = 0.9. We do not move the goalposts
after seeing the result. For H3: 16 points from four arms is a small sample, the points reuse the same incidents across thresholds and arms
(four independent arms), so the interval is descriptive, and its width says we cannot conclude either way.

![Safety against cost](../results/analysis/figures/safety_vs_cost.png)

### 8.5 Does the conclusion survive? (E6)

| Check | Result |
|---|---|
| each of 14 constants moved low and high, one at a time (29 runs) | E is cheapest in all 29; the order of the other arms changes in 7 |
| escalation time 300 / 1,800 s | E unchanged (it never escalates); B 121 / 332 s |
| outage weight 0 / 0.1 / 10 | E cheapest each time |
| reading by a model (R3) instead of a human (R2) | E 82.1 against 85.6; cheapest in both |
| all reading constants scaled together ×0 to ×8 | E cheapest up to ×4; at ×8 E×2 is 0.6 s cheaper, interval [−1.6, 2.9] (a tie) |
| random error on every test cost (200 draws) | E cheapest in 91% of draws; the full order of six arms survives in 33.5% |
| cost-dependent τ against fixed τ | no gain (85.66 against 85.63 at τ = 0.9) |
| planning in 1–5 effort units instead of measured seconds | same order; every arm costs more (A +33.3 s, E +4.0 s) |
| fragility of each choice | median cost error needed to flip E's chosen test: 23% |

Reading: "E has the lowest mean cost" holds in every check except the reading constants at ×8 (a tie with E×2) and 9% of the random draws. It is a statement about means on this bench, not about every instance (section 8.2b). "The exact order of all six arms" does not hold; the tempered arms are
within a few seconds of each other. Claim the first, not the second. The scaled-reading check was
added after the main results were seen (deviation 20), so it is a robustness check and is labelled
as such. The schedule not helping is a negative result: the wrong-repair costs are close enough to
each other (31.7 to 73.9 s) that the per-repair thresholds end up near 0.9 anyway.

### 8.6 Replay against reality (E5)

| Arm | Live mean (n = 18) | Replay mean (n = 520) | Live tests | Replay tests |
|---|---|---|---|---|
| A | 173.2 | 97.4 | 5.7 | 5.2 |
| B | 279.9 | 205.4 | 1.8 | 1.7 |
| E | 156.8 | 85.6 | 2.3 | 1.8 |

![Replay against live](../results/analysis/figures/replay_vs_live.png)

- Same order live and in replay: E, then A, then B. The sign of E − A agrees for 8 of 9 faults (not OSPF).
- No per-fault live mean lies inside its replay interval (`replay_vs_live.csv`). For 23 of the 27 arm-and-fault pairs live is 1.1 to 4.3 times replay. B on `netem_random_loss` is 10.4 times (live 1,561.9 s against 150.0 s, two live incidents), and B on bottleneck, corruption and OSPF is below 1 (0.2 to 0.4) because replay includes escalations that the two live incidents did not hit.
- Test and repair costs agree (E: tests 5.8 live against 4.4; repairs 34.4 against 33.2).
- The gap is in the outage term: live time to restore is 71.1 s against 37.6 s for E.
- On two traced incidents, the extra live time is the test harness's own user checks and health probes running on the clock (about 8 s before the agent starts and about 15 s around the repair). This was traced on two incidents only, not on all faults.

Conclusion to state: **replay is valid for comparing arms, not for absolute cost.** With 2 live
incidents per fault and arm (54 in all), E5 can confirm an order, not estimate a mean precisely. The new live path that retries a failed measurement once (deviation 29) was checked by 12 more live incidents on 2026-12-05 (deviation 32): none of them met a failed command, so the retry itself is tested against stubs.

---

## 9. Arms C and D on local models

No API keys were available, so H4 as registered (Jev against a vendor language model) could not
run. As a substitute (deviation 21), both arms run on the laptop's GPU, in replay:

- **C**: Qwen2.5-7B-Instruct (4-bit, llama.cpp server, temperature 0). It is asked for its top three causes with probabilities, written as text. The remaining probability is spread evenly.
- **D (log-probability variant)**: same model, but it answers with one letter and we read the probability the model gave to each letter. No text parsing.
- **D (Kev)**: Kev-0.8B, an open model that serves the same typed-choice interface as Jev.

Options are shuffled at every call and mapped back, because such models favour the first option.
Identical questions are answered once and cached. The agent's own cost for these arms is the
measured time of the model calls.

### 9.1 Result for the Qwen model (replay, τ = 0.9, same 520 incidents)

| Arm | Mean cost, s [95% CI] | Tests | Wrong per 100 repairs | First repair correct | Escalated | ECE |
|---|---|---|---|---|---|---|
| E (reference) | 85.6 [78.9, 92.3] | 1.83 | 2.4 | 97.5% | 0% | 0.003 |
| C, written probabilities | 1,361.6 [1,268.9, 1,451.2] | 7.99 | 83.2 | 29.8% | 62.1% | 0.786 |
| D, letter probability | 1,104.3 [1,011.8, 1,196.2] | 1.16 | 79.5 | 30.2% | 49.8% | 0.780 |

Both arms cost more than ten times arm E. The reason is visible per fault:

- On the two faults where "DNS is broken" is the right answer (`dns_service_down`, `dns_lookup_latency`) both arms are right 98–100% of the time.
- On gateway, bottleneck, corruption, loss and OSPF faults the first repair is right **0%** of the time.
- The first repair tried is a DNS repair in about three incidents out of four. The ticket often says "the name does not resolve", and the model stops there. A wrong gateway also makes the name fail to resolve, but the model does not weigh that.
- Its stated confidence is 0.91 to 1.00 on every fault, including those where it is always wrong. That is what an ECE of 0.78 means: "I am sure" and wrong.
- After three failed repairs the agent escalates (900 s). That is where the cost comes from, not from the model's own run time (under 8 s per incident).

What this shows: arm E has the likelihood tables measured in E1; the language model has only its general knowledge and the text of the outputs. With τ = 0.9, a model that says 0.99 on its first guess never gets to use the tests. The threshold rule protects against wrong repairs only if the confidence means something, which is the idea behind H1, seen here in an extreme form.

Two cautions. This is one small open model (7 billion parameters, compressed to 4 bits) with one prompt; a larger model or a different prompt could behave differently. And an early partial trial on 56 pairs showed the letter-probability arm level with E: those 56 incidents were all DNS faults, because the run goes fault by fault. A partial result on an unrepresentative slice is not a result.

### 9.2 Kev

Kev-0.8B is a small open model that returns one probability per option, like Jev. On all 520 incidents, at every threshold, it ran the 20-test limit and handed over to a human. It never repaired anything. Mean cost 2,271.5 s [2,231.5, 2,311.8], the most expensive arm of the study.

The reason: as served, Kev spreads its probability too evenly (in the smoke test its top cause never passed 0.66), so it never reaches even τ = 0.7. That is the opposite failure from Qwen: too cautious instead of too sure. The server flattens the model's raw probabilities by default (a calibration temperature of 2.35); a run with the raw probabilities was not done.

**A side result on H3.** If the two Qwen arms are added to the 16 registered points, the correlation between calibration error and the safety gap becomes clearly positive: ρ = 0.67 [0.27, 0.91] over 24 points. This is not the registered test (H3 stays "not supported" on its 16 points); it says that the relation shows once badly calibrated models are in the picture. The tempered arms alone did not span enough calibration error to show it. Exploratory.

A first model choice (Qwen3.5-4B) was dropped before the run: with thinking off it returned all-zero probabilities in 42% of calls; with thinking on it took 40 s per call without answering.

### 9.3 Vendor models on a sample (Sonnet 5.5, Haiku 5.5)

To see whether the Qwen result is about small models or about language models in general, arm C was also run on `claude-sonnet-5-5`, through the `claude -p` command line, on one replay of each of the 26 scoring instances. Same prompt, same parser.

| Arm, τ = 0.9, same 26 incidents | Mean cost (s) | Tests | Wrong repairs | First repair correct | Escalated |
|---|---|---|---|---|---|
| E (reference) | 88.6 | 1.73 | 1 of 27 repairs | 96.2% | 0 of 26 |
| A (fixed order) | 98.2 | 5.12 | 2 of 27 repairs | 92.3% | 0 of 26 |
| C on Sonnet 5.5 | 936.3 | 9.12 | 0 of 16 repairs | 16 of 16 | 10 of 26 |
| C on Haiku 5.5 | 1,115.4 | 10.19 | 0 of 14 repairs | 14 of 14 | 12 of 26 |
| C on Qwen2.5-7B | 1,444.2 | 8.08 | 43 of 51 repairs | 28% | 65% |
| D-logprob on Qwen2.5-7B | 1,191.7 | 1.46 | 49 of 60 repairs | 27% | 54% |

- Sonnet 5.5 never made a wrong repair: all 16 repairs were right at the first attempt, mean stated confidence 0.92.
- It escalated 10 of 26 incidents, all after the 20-test limit without reaching τ = 0.9: every bottleneck, loss and OSPF incident (3 each) and 1 of 2 corruption incidents.
- On the five other faults it restored service every time; cost 21.9 s (host DNS) to 147.4 s (gateway, 7.3 tests).
- Agent cost: 65.4 s of model time per incident (263 calls, 6.5 s each, no parse failure, no retry).
- Haiku 5.5 (`claude-haiku-5-5`, same 26 incidents, DEVIATIONS 24): no wrong repair either (14 of 14 right, mean confidence 0.91); 12 escalations, all after the 20-test limit: every bottleneck, corruption, loss and OSPF incident and 1 of 3 incast incidents. It solved the gateway fault in 1.0 test (37.1 s) where Sonnet used 7.3 (147.4 s). Model time 68.3 s per incident (291 calls, 6.1 s each, no parse failure). Source: `results/claude_cli_haiku/`.
- Limits: 26 incidents, one replay per instance, no interval; each call carries the command line's own scaffolding tokens; sampling could not be pinned.

**What a lower threshold does.** The two vendor models stalled at τ = 0.9 because they never became 90% sure. Lowering τ lets them act:

| τ | Sonnet 5.5: cost (s) | tests | wrong / repairs | escalated | Haiku 5.5: cost (s) | tests | wrong / repairs | escalated | E: cost (s) |
|---|---|---|---|---|---|---|---|---|---|
| 0.5 | 223.4 | 1.3 | 10 / 36 | 1 | 120.2 | 0.5 | 5 / 31 | 0 | — |
| 0.6 | 326.3 | 4.5 | 5 / 30 | 2 | 121.3 | 0.8 | 4 / 30 | 0 | — |
| 0.7 | 562.2 | 5.5 | 1 / 23 | 5 | 131.9 | 1.4 | 3 / 30 | 0 | 88.2 |
| 0.8 | 715.5 | 7.3 | 1 / 20 | 7 | 159.2 | 2.9 | 3 / 30 | 0 | 88.4 |
| 0.9 | 936.3 | 9.1 | 0 / 16 | 10 | 1,115.4 | 10.2 | 0 / 14 | 12 | 88.6 |

- Same 26 incidents; E has 1 wrong repair in 27 at each of its thresholds. τ = 0.5 and 0.6 are not thresholds of the frozen design (DEVIATIONS 25).
- Haiku restores all 26 incidents at every threshold from 0.5 to 0.8; its wrong repairs are on OSPF (3), loss (1) and corruption (1) at τ = 0.5.
- Sonnet at τ = 0.5: 6 of its 10 wrong repairs are on the three gateway incidents (one escalates after three failed repairs), 3 on OSPF, 1 on bottleneck.
- Wrong repairs against the promise 1 − τ: Haiku 3 of 30 at τ = 0.8 (promise 20%) and 5 of 31 at τ = 0.5 (promise 50%); Sonnet 10 of 36 at τ = 0.5.

Reading: the threshold is a dial between two costs. Too high for a cautious model and it pays in hand-overs; too low and it pays in wrong repairs. Haiku at τ = 0.8 drops from 1,115.4 s to 159.2 s and restores every incident, still about 70 s above arm E. Arm E barely moves with τ (88.2 to 88.6 s) because its belief is sharp either way. The best τ therefore depends on the model's calibration, which is the link between this side experiment and H1. Choosing τ after seeing these 26 incidents would be tuning on the test set; a fair comparison would pick it on tuning incidents.

Reading: the large model fails in the opposite way from the small one. Qwen was sure and wrong. Sonnet is careful and right when it acts, but on loss, bottleneck and OSPF faults it never becomes 90% sure, so it runs all 20 tests and hands over. Its confidence when it repairs (0.92) matches its success (16 of 16), which is what calibration means. It still costs about ten times arm E (936.3 s against 88.6 s on the same 26 incidents), because arm E has the measured likelihood tables and knows which test separates loss from a bottleneck; the model has to guess that from text. With 26 incidents this is an observation, not a measured rate.

The smaller vendor model, Haiku 5.5, behaves the same way as Sonnet: right every time it repairs, and unable to reach 90% on the link and routing faults. So the pattern is not about one model's size. The two vendor models are careful and stuck; the small open model is sure and wrong.

Whatever the final numbers, this is not H4. It is a different model pair, and must be presented as
exploratory. The commands to reproduce these arms are in the top-level `README.md`, section "Reproducing the exploratory model arms"; they need a GPU or a Claude Code subscription.

---

## 10. Limits to state openly

1. **Reading constants** come from studies of menus and text, not command output. Swept, not solved.
2. **Escalation time, operator rate and outage weight are assumptions.** E's cost does not depend on the first two.
3. **Replay under-states absolute cost** (section 8.6).
4. **26 scoring instances carry all 520 replays.** The registered intervals describe replay-to-replay variation on those instances, not a fresh sample of networks. The instance-clustered intervals (section 8.2b) are wider, and for E against E×3 they include 0. Conclusions describe this recorded bench. One small topology, single faults only.
5. **Two faint corruption instances were invisible** and are excluded.
6. **Three link faults share one repair**, which makes some wrong diagnoses harmless.
7. **H1 and H3 not supported; H2 rests on one point.**
8. **No head-to-head with published agents.** NIKA, AIOpsLab and RCACopilot report detection and root-cause accuracy; we report cost and wrong repairs after a repair is applied. Different measures on different incidents.
9. **Live validation is small** (54 incidents) and the new path for a command that did not run (retry once, then end the incident) was not triggered in the 12 live incidents of 2026-12-05, where no command failed (deviations 29 and 32).
10. **"Restored" is not "the whole network is healthy"**: a repair can leave a new failure that only the next reset removes (deviation 28).
11. **The user count of an intermittent fault is a lower bound** (deviation 27: three instances corrected to 1 user).
12. **"Incast" on this scenario is a delay plus a rate cap**, not a real many-to-one burst. We keep NIKA's name and say what it is.

---

## 11. Deviations from the plan

32 entries in `docs/DEVIATIONS.md`. The ones a jury is most likely to ask about:

| # | Change | Reason |
|---|---|---|
| 1–5 | testbed fixes, severity floors, incast description | found in the identifiability check (section 3.3) |
| 6 | no rollback | every repair restores intended state |
| 7 | replay instead of 500 live incidents per arm | time; keeps every measurement real and pairs the arms |
| 8 | tempered arms E×k added | lets H1–H3 be tested without any model API |
| 9 | wrong repairs per repair, not per incident | per incident hides escalations |
| 14 | published reading constants; in-house study withdrawn | our own team is not a reference sample |
| 20 | extra reading-scale analysis | added after results; labelled as such |
| 21 | C and D on local models | no API keys |
| 27 | user count of intermittent faults corrected | the outage term was 0 for three visible instances; every cost rose by about 3 s, no verdict changed |
| 28 | clean-up step is an estimate; meaning of "restored" | nothing is undone by the agent |
| 29 | a command that did not run is not an observation | a docker failure must not read as a healthy network |
| 30 | clustered analysis; the E − B rank-test p-value is not quoted | the replays are 26 instances, not 520 networks |
| 31 | replay limit on failed repairs measured: 2.6% of replays exposed; E − A unaffected, the size of E − B not established without them | after a failed repair, replay still serves initial-state observations |

Keeping this log is itself part of the method: the reader can see what was planned, what changed,
and that no change was made to rescue a result.

---

## 12. Reproducing the numbers

| Step | Command | Output |
|---|---|---|
| live chain (about ten hours, laptop awake) | `experiments/start_night_run.sh` | bank, tables, repair matrix, calibration, live incidents |
| replay | `uv run python -m experiments.e4_replay --taus 0.7,0.8,0.9,0.95,schedule` | `results/incidents_replay.csv` |
| sensitivity | `uv run python -m experiments.e6_sensitivity` | `results/sensitivity/` |
| statistics and figures | `uv run python -m analysis --results results --out results/analysis` (the committed output also has `--extra` arms, see README) | tables and figures |
| unit tests | `uv run pytest tests -q` | 1,159 passed, 3 skipped, 1 expected failure (17 deselected live tests) |

Code map: `faults/` (inject, reset), `tools/` (tests, parsers, bank, likelihood), `repair/` (repairs,
verify, matrix, arm B), `cost/` (constants, costs, τ), `agent/` (belief, EIG, arms, runner),
`experiments/`, `analysis/`. Package owners in DESIGN §11: faults — Yuba; tools — Amani; repair —
Sid Ahmed; cost, agent, integration — Hichem. Each owner should rerun their package's tests and be
able to explain it.

---

## 13. Glossary

| Term | Plain meaning |
|---|---|
| arm | one version of the agent being compared |
| belief | the agent's probability for each possible fault |
| likelihood | probability of an observation if a given fault were the cause |
| Bayes' rule | new belief ∝ old belief × likelihood |
| entropy | amount of doubt, in bits |
| EIG | doubt a test is expected to remove |
| τ (tau) | confidence needed before repairing |
| calibration | stated confidence matches real success rate |
| ECE | average gap between stated confidence and real success rate |
| Brier score | squared error of the whole belief vector; lower is better |
| tempering | raising the belief to a power to sharpen or flatten it |
| paired design | every arm faces the same incidents |
| bootstrap | resampling the data to get an interval without assuming a distribution |
| Wilson interval | interval for a proportion that behaves well near 0 and 1 |
| Holm correction | makes p-values stricter when several tests are run |
| Spearman ρ | correlation of ranks: do two quantities rise together? |
| escalation | the agent hands over to a human |
| trace-driven / replay | agents are fed recorded measurements instead of the live network |
| pre-registration | fixing hypotheses and decision rules before seeing data |
| tuning / scoring split | data used to build the tables is never used to score the agents |

---

## 14. Questions to prepare

Try to answer each aloud without looking. The section that holds the answer is in brackets.

1. Why is cost in seconds, and what are the terms of the incident cost? [5.1, 5.2]
2. Which of your numbers are measured and which are assumed? [5.4]
3. Why does arm E beat arm A when both have the same belief? [6.4, 8.1]
4. Arm B runs the fewest tests after E×2 and E×3. Why is it the most expensive? [8.1]
5. E − B has a large mean difference, yet we do not quote its p-value. Explain. [8.2, 8.2b]
6. What exactly does E×3 change, and why is that a clean experiment? [6.4]
7. Why replay instead of running everything live? What does replay assume? [7.3]
8. Live costs are almost twice replay costs. Does that invalidate your result? [8.6]
9. H1 was not supported. What happened, and why not change the rule? [8.4]
10. How do you know tuning data did not leak into scoring? [7.1]
11. What would change your conclusion? What did you sweep? [8.5]
12. Why did you not time yourselves reading the outputs? [5.3]
13. Why count wrong repairs per repair? [8.1]
14. What is the difference between this work and NIKA or AIOpsLab? [10]
15. If you had two more months, what would you do? (ideas: a second topology, compound faults, more live incidents, decomposing the live overhead for every fault, H4 with the real models)
