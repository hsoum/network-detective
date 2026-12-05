# Report questionnaire

For Hichem, Sid Ahmed, Yuba and Amani. The report (`report/sections/*.tex`) is assembled from the answers below.
Deadline of the report: 10 December 2026, 23:59, on DVL. Answers needed by **Monday 7 December, 20:00**, so that two days remain to assemble and reread.

## Rule: no AI, at any step

The lecturer does not accept AI-generated text in the report. So, for every answer in this file:

- You write it yourself, in your own words. Rough English is fine; short sentences are fine.
- No chatbot, no assistant, no AI rewriting, no AI translation, no AI grammar correction. A normal spell-checker and a dictionary are allowed.
- You may read the repository, `report/FACTS.md`, the course slides and the cited papers. Numbers are copied from `report/FACTS.md`, never from memory.
- If you do not know an answer, write "I do not know" and what you would need to read. Do not fill the gap with a tool.
- Each of us must be able to explain every sentence they wrote at the defense on 11 December.

## How to fill it in

1. Copy this file to `report/answers/<your-first-name>.md` and write in the copy.
2. Fill in the declaration just below.
3. Answer **every** question of the sections where you are lead, at about the length given.
4. For the other sections, answer at least the question marked **(everyone)** in two or three sentences: all four of us answer questions on the whole report.
5. Commit your file on your own branch and open a pull request, as usual.

The split of leads below is a proposal; swap between yourselves if you prefer, but tell the group.

| Section | Lead (proposal) | Target length | Where the facts are |
|---|---|---|---|
| 1. Problem description | Sid Ahmed | about 450 words | FACTS §1 |
| 2. Key contributions | Amani | about 350 words | FACTS §2 |
| 3. Existing similar works | Sid Ahmed | about 600 words | FACTS §3, `refs.bib`, the papers themselves |
| 4. Methodology | Hichem | about 1,100 words | FACTS §4, `docs/DESIGN.md` |
| 5. Code repository | Hichem | about 250 words | FACTS §5, top `README.md` |
| 6. Key results | Yuba | about 1,100 words | FACTS §6.1 to §6.9 |
| 7. Discussion and comparison with existing works | Amani | about 850 words | FACTS §3 and §7 |
| 8. Conclusions | all four | about 300 words | FACTS §6.3 and §7 |

## Declaration

Name: ..........................................

I wrote every answer in this file myself, without any AI tool for writing, rewording, translating or correcting.

Date and signature (type your name): ..........................................

## Section 1. Problem description

Lead (proposal): Sid Ahmed. Target: about 450 words in the report. Facts: FACTS §1.

**Q1.1** **(everyone)** What goes wrong in a network, who notices, and what does an operator have to decide?

Answer:


**Q1.2** Why is "which test next, and when to repair" a cost question and not only an accuracy question?

Answer:


**Q1.3** What does a wrong repair cost, compared with one more test?

Answer:


**Q1.4** Which network, which nine faults, and what counts as "the user's service is back"?

Answer:


**Q1.5** What is the one question the project answers? (one sentence, your own)

Answer:


## Section 2. Key contributions

Lead (proposal): Amani. Target: about 350 words in the report. Facts: FACTS §2.

**Q2.1** **(everyone)** What did we build? (fault injection, tool bank, cost model, arms, repair and verification, replay)

Answer:


**Q2.2** What did we measure, and on how many instances, incidents and live runs?

Answer:


**Q2.3** What is new compared with the works of section 3: what do they not measure that we do?

Answer:


**Q2.4** What can a reader reuse? (the bank, the cost model, the replay, the demo page)

Answer:


**Q2.5** Keep to three or four contributions; each one should point to a later section.

Answer:


## Section 3. Existing similar works

Lead (proposal): Sid Ahmed. Target: about 600 words in the report. Facts: FACTS §3, `refs.bib`, the papers themselves.

**Q3.1** **(everyone)** For each work (NIKA, AIOpsLab, RCACopilot, Rish et al. 2005): what problem, what method, what is measured?

Answer:


**Q3.2** Check every number against the paper itself before citing it (FACTS §3 says so).

Answer:


**Q3.3** What do these works stop at? (detection, localisation, root cause) Where does ours continue? (repair, verification, cost)

Answer:


**Q3.4** Which idea do we take from adaptive probing, and what do we add to it?

Answer:


**Q3.5** Is there a work that measures the cost of a wrong repair? If you found none, say that you found none.

Answer:


## Section 4. Methodology

Lead (proposal): Hichem. Target: about 1,100 words in the report. Facts: FACTS §4, `docs/DESIGN.md`.

**Q4.1** **(everyone)** The testbed: which scenario, how faults are injected, how the ticket is produced.

Answer:


**Q4.2** The belief: what is updated after each test, and from which recorded data the probabilities come.

Answer:


**Q4.3** The choice of the next test: information gained against seconds spent. Write the rule as a word equation, every term named.

Answer:


**Q4.4** The repair rule: the threshold, and why a schedule was also tried.

Answer:


**Q4.5** The cost: six terms in seconds. Say which constants are measured and which are assumed.

Answer:


**Q4.6** The arms: what A, B, E and the tempered versions of E each do differently.

Answer:


**Q4.7** The experiments in order: bank, repair matrix, calibration, replay, live check, sensitivity.

Answer:


**Q4.8** Tuning against scoring: how leakage is prevented.

Answer:


**Q4.9** What was frozen before the runs, and where changes are recorded (`docs/DEVIATIONS.md`, 32 entries).

Answer:


## Section 5. Code repository

Lead (proposal): Hichem. Target: about 250 words in the report. Facts: FACTS §5, top `README.md`.

**Q5.1** **(everyone)** The link, and that it is accessible to the reader (check the visibility before submitting).

Answer:


**Q5.2** What each folder holds, in one line each.

Answer:


**Q5.3** The three commands a reader runs first (tests, replay, analysis) and how long they take.

Answer:


**Q5.4** How to open the demo page.

Answer:


## Section 6. Key results

Lead (proposal): Yuba. Target: about 1,100 words in the report. Facts: FACTS §6.1 to §6.9.

**Q6.1** **(everyone)** Cost per arm at threshold 0.9: which arm is cheapest on this bench, and by how much against A and B?

Answer:


**Q6.2** How many tests and how many wrong repairs per arm?

Answer:


**Q6.3** The four hypotheses that were tested: verdict and the number behind each. H4 was not run: say why.

Answer:


**Q6.4** Calibration: is the belief of E as reliable as it claims?

Answer:


**Q6.5** Live against replay: what agrees, what does not?

Answer:


**Q6.6** Sensitivity: which assumptions change the ranking, which do not?

Answer:


**Q6.7** Instance-level reading (§6.8) and the replay limit (§6.9): which results hold at that level, and which do not?

Answer:


**Q6.8** Model arms: one short paragraph, labelled exploratory.

Answer:


## Section 7. Discussion and comparison with existing works

Lead (proposal): Amani. Target: about 850 words in the report. Facts: FACTS §3 and §7.

**Q7.1** **(everyone)** Which claim is solid on this bench? Which claim is only a direction?

Answer:


**Q7.2** E against B: the two arms take the same decisions on 19 of 26 instances. What does that say about where the gain comes from?

Answer:


**Q7.3** Why does the live network cost more than the replay?

Answer:


**Q7.4** How do our numbers relate to those of section 3, given that they do not measure the same thing?

Answer:


**Q7.5** Limits, in your own words: one recorded bench, small live check, assumed constants, replay after a failed repair, meaning of `restored`.

Answer:


**Q7.6** What surprised you? (H1 and H3 not supported)

Answer:


## Section 8. Conclusions

Lead (proposal): all four. Target: about 300 words in the report. Facts: FACTS §6.3 and §7.

**Q8.1** **(everyone)** The answer to the question of section 1, in two or three sentences.

Answer:


**Q8.2** What you would run next with one more week, and why that first.

Answer:


**Q8.3** One sentence on what the project does not show.

Answer:


## Last question, for everyone

**Q9.1** Which part of the project did you work on yourself, and which part do you understand least? (This decides who presents what on 11 December.)

Answer:

