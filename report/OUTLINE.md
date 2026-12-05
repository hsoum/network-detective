# Report outline

The report text is written by the team, by hand. This file only lists, for each of the eight required
sections, the questions the section has to answer, where the numbers are (`report/FACTS.md`), which figure
or table belongs there, and a word budget. Nothing here is meant to be pasted. Limit: 5,000 words in total
(`texcount -inc -total main.tex` from `report/`). Deadline: 10 December 2026, 23:59, on DVL.

Write each section in `report/sections/N_name.tex`, then build with the commands in `report/README.md`.

| # | Section file | Budget | Facts | Figures and tables |
|---|---|---|---|---|
| 1 | `1_problem.tex` | 450 | FACTS §1 | none |
| 2 | `2_contributions.tex` | 350 | FACTS §2 | none |
| 3 | `3_related.tex` | 600 | FACTS §3, `refs.bib` | none |
| 4 | `4_method.tex` | 1,100 | FACTS §4, `docs/DESIGN.md` | `tables/calibration.tex` (optional) |
| 5 | `5_repository.tex` | 250 | FACTS §5, top `README.md` | none |
| 6 | `6_results.tex` | 1,100 | FACTS §6.1 to §6.9 | `cost_by_arm`, `safety_vs_cost`, `replay_vs_live`; `tables/arms.tex`, `comparisons.tex`, `hypotheses.tex` |
| 7 | `7_discussion.tex` | 850 | FACTS §3, §7 | none |
| 8 | `8_conclusion.tex` | 300 | FACTS §6.3, §7 | none |

## 1. Problem description

- What goes wrong in a network, who notices, and what does an operator have to decide?
- Why is "which test next, and when to repair" a cost question and not only an accuracy question?
- What does a wrong repair cost, compared with one more test?
- Which network, which nine faults, and what counts as "the user's service is back"?
- What is the one question the project answers? (one sentence, your own)

## 2. Key contributions

- What did we build? (fault injection, tool bank, cost model, arms, repair and verification, replay)
- What did we measure, and on how many instances, incidents and live runs?
- What is new compared with the works of section 3: what do they not measure that we do?
- What can a reader reuse? (the bank, the cost model, the replay, the demo page)
- Keep to three or four contributions; each one should point to a later section.

## 3. Existing similar works

- For each work (NIKA, AIOpsLab, RCACopilot, Rish et al. 2005): what problem, what method, what is measured?
- Check every number against the paper itself before citing it (FACTS §3 says so).
- What do these works stop at? (detection, localisation, root cause) Where does ours continue? (repair, verification, cost)
- Which idea do we take from adaptive probing, and what do we add to it?
- Is there a work that measures the cost of a wrong repair? If you found none, say that you found none.

## 4. Methodology

- The testbed: which scenario, how faults are injected, how the ticket is produced.
- The belief: what is updated after each test, and from which recorded data the probabilities come.
- The choice of the next test: information gained against seconds spent. Write the rule as a word equation, every term named.
- The repair rule: the threshold, and why a schedule was also tried.
- The cost: six terms in seconds. Say which constants are measured and which are assumed.
- The arms: what A, B, E and the tempered versions of E each do differently.
- The experiments in order: bank, repair matrix, calibration, replay, live check, sensitivity.
- Tuning against scoring: how leakage is prevented.
- What was frozen before the runs, and where changes are recorded (`docs/DEVIATIONS.md`, 32 entries).

## 5. Code repository

- The link, and that it is accessible to the reader (check the visibility before submitting).
- What each folder holds, in one line each.
- The three commands a reader runs first (tests, replay, analysis) and how long they take.
- How to open the demo page.

## 6. Key results

- Cost per arm at threshold 0.9: which arm is cheapest on this bench, and by how much against A and B?
- How many tests and how many wrong repairs per arm?
- The four hypotheses that were tested: verdict and the number behind each. H4 was not run: say why.
- Calibration: is the belief of E as reliable as it claims?
- Live against replay: what agrees, what does not?
- Sensitivity: which assumptions change the ranking, which do not?
- Instance-level reading (§6.8) and the replay limit (§6.9): which results hold at that level, and which do not?
- Model arms: one short paragraph, labelled exploratory.

## 7. Discussion and comparison with existing works

- Which claim is solid on this bench? Which claim is only a direction?
- E against B: the two arms take the same decisions on 19 of 26 instances. What does that say about where the gain comes from?
- Why does the live network cost more than the replay?
- How do our numbers relate to those of section 3, given that they do not measure the same thing?
- Limits, in your own words: one recorded bench, small live check, assumed constants, replay after a failed repair, meaning of `restored`.
- What surprised you? (H1 and H3 not supported)

## 8. Conclusions

- The answer to the question of section 1, in two or three sentences.
- What you would run next with one more week, and why that first.
- One sentence on what the project does not show.

## Before submitting

- Word count under 5,000.
- Every number in the text appears in `report/FACTS.md` with the same value.
- No p-value quoted for E against B (DEVIATIONS 30).
- The GitHub link opens without logging in, or the lecturer has been invited.
- Every member has read the whole report and can answer on any section.
