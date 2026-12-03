"""tools/README.md freezes the tool table: it must say exactly what tools/catalog.py runs."""
import re                                                            # split table rows
from pathlib import Path                                             # locate the README

from tools import catalog                                            # the code the README describes

README = Path(__file__).resolve().parents[1] / "tools" / "README.md"  # the file under test


def readme_rows() -> dict[str, tuple[str, str, str]]:               # tool -> (vantage, command, labels) as written in the README table
    rows = {}                                                         # tool -> (vantage, command, labels)
    for line in README.read_text(encoding="utf-8").splitlines():      # walk the README line by line
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line)]    # split on pipes that are not escaped
        if len(cells) >= 8 and cells[1].isdigit():                   # a table row starts with the tool number
            name = cells[2].strip("`")                                # tool name without its backticks
            rows[name] = (cells[3], cells[4].strip("`").replace("\\|", "|"), cells[5])  # the command is shown in backticks with escaped pipes
    return rows                                                       # one entry per table row


def test_readme_table_lists_the_fifteen_tools_in_order():            # same names, same order as the DESIGN table
    assert list(readme_rows()) == list(catalog.TOOL_NAMES)            # the README lists the catalogue, in its order


def test_readme_table_matches_the_catalogue():                       # vantage, exact command and labels
    for tool, (vantage, command, labels) in readme_rows().items():    # every README row
        spec = catalog.BY_NAME[tool]                                  # the catalogue row it must match
        assert vantage == spec.vantage, tool                          # same vantage
        assert command == catalog.command_for(tool, "pc_1_1_1_1").replace("10.1.1.1", "<PC gateway>"), tool  # the gateway differs per PC
        assert tuple(x.strip() for x in labels.split(",")) == spec.labels, tool  # same labels in the same order
