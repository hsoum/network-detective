# report/

Final project report (limit 5,000 words, due 10 December 2026 on DVL).

- `main.tex` — preamble, title and the eight required sections, each in `sections/`.
- `sections/*.tex` — one file per section; the text is written by the team.
- `QUESTIONNAIRE.md` (and `.pdf`) — the questions each member answers by hand, without any AI tool; filled copies go in `answers/<first-name>.md`.
- `OUTLINE.md` — the same questions per section, with word budgets and the pre-submission checklist.
- `refs.bib` — references (BibTeX keys, e.g. `\citep{rish2005}`).
- `FACTS.md` — fact sheet: every number the report may need, with its source file. Numbers only, nothing to paste as prose. Frozen 2026-11-12, corrected 2026-12-05.
- `make_tables.py` — builds `tables/*.tex` (page-width tables) from `results/analysis/tables/*.csv`; it only reads. Run it again after every `python -m analysis`.
- Figures and tables are read from `../results/analysis/`, written by `python -m analysis`.

Build:

```shell
uv run python report/make_tables.py               # tables/*.tex from the analysis CSV files (run from the repository root)
cd report                                         # the report folder
pdflatex main && bibtex main && pdflatex main && pdflatex main   # two extra passes resolve citations and references
```
