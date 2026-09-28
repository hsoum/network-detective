"""Live smoke test (needs a healthy NIKA session): run all 15 tools and expect every label to be ok.

Run with:  uv run pytest -m live tests/test_tools_live.py --session <id>   (or set ND_SESSION)
"""
import pytest                                                        # marks and parametrisation

from tools import catalog                                            # the 15 tools and their expected traffic
from tools.run import run_tool                                       # function under test

pytestmark = pytest.mark.live                                        # skipped by default: plain `pytest` never touches the lab


@pytest.mark.parametrize("pc", ["pc_1_1_1_1", "pc_2_1_1_1"])         # the ticket PC can be either user
def test_every_tool_says_ok_on_a_healthy_network(lab, pc):           # DESIGN section 4: abnormal = label != ok, so healthy must give ok everywhere
    sick = [name for name, healthy in lab.probe().items() if not healthy]  # probe items that are broken right now
    assert not sick, f"session is not healthy before the test: {sick}"  # never measure a sick network and call it a tool failure
    bad, results = {}, {}                                             # labels that are not ok, and all results
    for tool in catalog.TOOL_NAMES:                                  # one run of each tool, in catalogue order
        r = run_tool(lab, tool, pc)                                   # run one tool for this ticket PC
        results[tool] = r                                             # keep it for the bookkeeping checks
        if r.label != "ok":                                          # collect every surprise instead of stopping at the first
            bad[tool] = (r.label, r.output)                           # keep the label and the raw output for the failure message
    assert not bad, f"tools that are not ok on a healthy network: {bad}"  # every tool must say ok
    for tool, r in results.items():                                  # bookkeeping fields are sane
        spec = catalog.BY_NAME[tool]                                  # the catalogue row
        assert r.tool == tool and r.host == ",".join(catalog.vantage_hosts(tool, pc))  # tool name and vantage hosts are recorded
        assert r.seconds > 0 and r.lines >= 2 and r.tokens >= 2      # at least a header and one line of output
        assert r.output.startswith("== ") and r.label in catalog.LABELS[tool]  # output starts with its host header and the label is in the tool's set
        assert r.abnormal is False and r.hops == spec.hops            # a healthy label is not abnormal and the hops come from the catalogue
        assert (r.bytes_sent > 0) == spec.sends_traffic, f"{tool}: bytes_sent={r.bytes_sent}"  # traffic tools send, inspections do not
