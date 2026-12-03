"""Live smoke test of the faults package: inject a fault, see it, undo it. Run: uv run pytest -m live --session <id>."""
import pytest                                                        # markers and parametrisation
from faults.sampler import make_instance                             # the incident to inject
from faults.inject import inject, ticket, artifact_present, n_users  # the injection side
from faults.reset import reset                                       # the reversal side

pytestmark = pytest.mark.live                                        # skipped by default; needs a running NIKA session (tests/conftest.py)


@pytest.mark.parametrize("fault_id", ["host_incorrect_gateway", "dns_service_down"])  # two quick faults; the selftest covers all nine
def test_inject_see_reset(lab, fault_id):                            # one full round trip on the live session
    spec = make_instance(fault_id, 0)                                # the incident of seed 0
    gt = inject(lab, spec)                                           # break the lab and wait until effective
    try:                                                             # whatever happens, put the lab back
        assert gt.fault_id == fault_id and gt.session_id == lab.session_id  # the truth names the fault and the session
        frozen = {"dhclient": "stopped"} if fault_id == "host_incorrect_gateway" else {}  # only this fault stops the DHCP client
        assert gt.instance_id == spec.instance_id and gt.params == {**spec.params, **frozen}  # and the incident as drawn
        assert artifact_present(lab, spec)                           # the thing we changed is there
        seen = ticket(lab, spec.ticket_pc)                           # what the user reports
        assert seen is not None and not seen.ok                      # these two faults are always visible
        assert n_users(lab) >= 1                                     # at least the ticket PC is hurt
    finally:                                                         # undo
        healthy = reset(lab, gt)                                     # ground-truth reversal, relays, health probe
    assert healthy                                                   # the probe passed
    assert all(lab.probe().values())                                 # and still does
    assert not artifact_present(lab, spec)                           # the fault is gone


def test_reset_without_ground_truth_on_a_healthy_lab(lab):           # the full sweep must be harmless
    assert reset(lab, None)                                          # nothing to undo, health probe passes
