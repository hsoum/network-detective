"""Turn docs/EXPERIMENT_PAPER.md into docs/paper/experiment_paper.tex and compile it.

Usage: uv run --with pypandoc-binary python docs/paper/build.py
"""
import re                                                                 # superscript runs
import subprocess                                                         # runs pdflatex
from pathlib import Path                                                  # paths
import pypandoc                                                           # bundled pandoc

HERE = Path(__file__).parent                                              # docs/paper
SRC = HERE.parent / "EXPERIMENT_PAPER.md"                                 # the Markdown paper
SUP = str.maketrans("⁻⁰¹²³⁴⁵⁶⁷⁸⁹", "-0123456789")                          # superscript digits -> plain digits
SYMBOLS = {"×": r"\ensuremath{\times}", "−": r"\ensuremath{-}", "τ": r"\ensuremath{\tau}", "÷": r"\ensuremath{\div}", "α": r"\ensuremath{\alpha}",  # text symbols -> math
           "∝": r"\ensuremath{\propto}", "ω": r"\ensuremath{\omega}", "ρ": r"\ensuremath{\rho}", "≥": r"\ensuremath{\geq}", "≤": r"\ensuremath{\leq}"}  # same


def prepare(text: str) -> str:                                            # Markdown -> Markdown for pandoc
    """Move the title to the title block and point the figures at the vector files."""
    text = re.sub(r"^# (.*)\n", "", text, count=1)                        # the title goes to the title block
    return text.replace("../results/analysis/figures/", "../../results/analysis/figures/").replace(".png)", ".pdf)")  # path from docs/paper


def ascii_maths(tex: str) -> str:                                         # LaTeX -> LaTeX without bare Unicode maths
    """pdflatex has no glyph for these characters, so each becomes a maths command."""
    tex = re.sub(r"10([⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+)", lambda m: r"10\ensuremath{^{" + m.group(1).translate(SUP) + "}}", tex)  # 10⁻⁶³ -> 10^{-63}
    for char, cmd in SYMBOLS.items():                                     # each symbol
        tex = tex.replace(char, cmd)                                      # swap it
    return tex                                                            # ready to compile


def main() -> int:                                                        # exit code
    """Write the .tex file and compile it twice (table of contents)."""
    md = prepare(SRC.read_text(encoding="utf-8"))                         # Markdown for pandoc
    args = ["--standalone", "--toc", "--toc-depth=2", "--number-sections", "--shift-heading-level-by=-1",  # article with numbered sections
            "-V", "documentclass=article", "-V", "papersize=a4", "-V", "geometry:margin=2.3cm", "-V", "fontsize=10pt",  # page
            "-V", "colorlinks=true", "-V", "title=AI Network Detective: the experiment, explained for the team",  # title
            "-V", "subtitle=Internal study paper (not the hand-in report)", "-V", "date=12 November 2026",  # what it is
            "-V", r"header-includes=\usepackage{booktabs}\renewcommand{\arraystretch}{1.25}\setlength{\emergencystretch}{3em}\usepackage{etoolbox}\AtBeginEnvironment{longtable}{\small}\renewcommand{\_}{\textunderscore\allowbreak}"]  # table spacing, fewer overfull lines
    tex = pypandoc.convert_text(md, "latex", format="markdown-auto_identifiers", extra_args=args)  # Markdown -> LaTeX
    tex = ascii_maths(tex)                                                # symbols pdflatex cannot print
    tex = re.sub(r"\\section\{(\d+)\. ", r"\\section{", tex)             # LaTeX numbers the sections itself
    tex = re.sub(r"\\subsection\{\d+\.\d+ ", r"\\subsection{", tex)      # same for subsections
    (HERE / "experiment_paper.tex").write_text(tex, encoding="utf-8")     # the LaTeX source
    for _ in range(2):                                                    # second pass fills the table of contents
        run = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "experiment_paper.tex"], cwd=HERE, capture_output=True, text=True)  # compile
        if run.returncode:                                                # compilation failed
            print(run.stdout[-1500:])                                     # show the end of the log
            return 1                                                      # failure
    print("written:", HERE / "experiment_paper.pdf")                      # confirmation
    return 0                                                              # success


if __name__ == "__main__":                                                # run as a script
    raise SystemExit(main())                                              # exit code
