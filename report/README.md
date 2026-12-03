# report/

Final project report (limit 5,000 words, due 10 December 2026 on DVL).

- `main.tex` — preamble, title and the eight required sections, each in `sections/`.
- `sections/*.tex` — one file per section; the text is written by the team.
- `refs.bib` — references (BibTeX keys, e.g. `\citep{rish2005}`).
- Figures and tables are read from `../results/analysis/`, written by `python -m analysis`.

Build:

```shell
cd report                                         # the report folder
pdflatex main && bibtex main && pdflatex main && pdflatex main   # two extra passes resolve citations and references
```
