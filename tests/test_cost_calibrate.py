"""Calibration from the repair matrix (cost/calibrate.py): T_settle, c_wrong, c_dmg and the verification-failure counts."""

import json                                                 # the calibration is JSON
import numpy as np                                          # percentile reference
import pytest                                               # approx, tmp_path
from contracts import MUST_FAULTS                           # the nine faults
from cost import calibrate                                  # module under test
from cost.bank_io import read_matrix                        # typed reader
from agent_synth import CONSTANTS, build_world              # a synthetic bank and matrix

A, B, C = MUST_FAULTS[0], MUST_FAULTS[1], MUST_FAULTS[2]    # three faults used below


def row(fault, repair, correct, seconds=2.0, settle=5.0, up=True, new=(), verify=1.5, cleanup=0.0, iid=None) -> dict:  # fault, repair, correctness and timings -> one typed matrix row
    """One typed repair-matrix row (the shape cost.bank_io.read_matrix returns)."""
    return {"instance_id": iid or f"{fault}__i", "fault_id": fault, "repair": "repair_" + repair, "correct": correct, "rep": 0,  # identity
            "seconds": seconds, "changed": True, "settle_seconds": settle, "service_up": up, "new_failures": tuple(new),  # outcome
            "verify_seconds": verify, "rollback_seconds": 0.0, "rollback_ok": True, "cleanup_seconds": cleanup, "ts": 0.0}  # timing


def sample_rows() -> list[dict]:                                                                        # no arguments -> eight rows for repair A
    """Repair A: five correct applications (one slow), one wrong failure, one wrong success, one wrong failure that broke something."""
    rows = [row(A, A, True, settle=s) for s in (4.0, 5.0, 6.0, 7.0, 20.0)]                              # correct repairs: time to stable service
    rows.append(row(B, A, False, seconds=2.0, settle=60.0, up=False, verify=1.5, iid="B__i"))           # wrong, fails verification
    rows.append(row(C, A, False, seconds=2.0, settle=5.0, up=True, iid="C__i"))                         # wrong but restores service anyway
    rows.append(row(C, A, False, seconds=3.0, settle=60.0, up=False, new=("ospf:r1",), cleanup=30.0, iid="C__j"))  # wrong, broke something
    return rows                                                                                         # 8 rows


def test_settle_time_is_the_95th_percentile_of_time_to_stable_service():              # T_settle is the 95th percentile of time to stable service
    cal = calibrate.calibrate(sample_rows(), {})                                      # no user counts needed for this number
    up_times = [4.0, 5.0, 6.0, 7.0, 20.0, 5.0]                                        # rows where service came up (the wrong-but-works row counts too)
    assert cal["t_settle_s"][A] == pytest.approx(float(np.percentile(up_times, 95)))  # 95th percentile
    assert cal["t_settle_s"][B] is None                                               # repair B has no rows: no evidence


def test_verification_counts_use_the_settling_wait():       # verification counts use the settling wait
    cal = calibrate.calibrate(sample_rows(), {})            # T_settle(A) is about 16.75, so the 20 s row fails verification
    assert cal["verify_fail_counts"][A][A] == [1, 5]        # one of five correct repairs failed at T_settle
    assert cal["verify_fail_counts"][B][A] == [1, 1]        # repair A on fault B failed
    assert cal["verify_fail_counts"][C][A] == [1, 2]        # on fault C: one worked, one failed
    assert cal["verify_fail_counts"][A][B] == [0, 0]        # never measured


def test_wrong_repair_cost_counts_failures_only_and_adds_the_outage():         # the wrong-repair cost counts failures only and adds the outage
    users = {"B__i": 2, "C__i": 1, "C__j": 1}                                  # users affected per instance
    cal = calibrate.calibrate(sample_rows(), users, omega=1.0)                 # omega = 1
    t = cal["t_settle_s"][A]                                                   # the wait used before verification
    cost_b = (2.0 + t + 1.5 + 0.0) * (1 + 1.0 * 2)                             # time, wait, check; plus the outage of 2 users during it
    cost_cj = (3.0 + t + 1.5 + 30.0) * (1 + 1.0 * 1)                           # same, with the clean-up of the new failure
    # the wrong-but-works row (C__i) wastes nothing, but it still counts in the mean
    assert cal["c_wrong_s"][A] == pytest.approx((cost_b + 0.0 + cost_cj) / 3)  # mean over the three wrong applications
    assert cal["c_wrong_s"][B] is None                                         # no wrong applications of repair B


def test_omega_scales_the_outage_part_of_the_wrong_repair_cost():                # omega scales the outage part of the cost
    users = {"B__i": 2, "C__i": 1, "C__j": 1}                                    # users affected
    zero = calibrate.calibrate(sample_rows(), users, omega=0.0)["c_wrong_s"][A]  # no outage weight
    one = calibrate.calibrate(sample_rows(), users, omega=1.0)["c_wrong_s"][A]   # full weight
    assert one > zero > 0.0                                                      # the outage adds to the cost


def test_cleanup_and_new_failure_share():                                 # clean-up time and the share of wrong repairs that broke something
    cal = calibrate.calibrate(sample_rows(), {})                          # rows as above
    assert cal["c_dmg_s"][A] == 30.0                                      # mean clean-up over applications that broke something
    assert cal["p_new_failure"][A] == pytest.approx(1 / 3)                # one of the three wrong applications broke something
    assert cal["c_dmg_s"][B] is None and cal["p_new_failure"][B] is None  # no data


def test_verify_seconds_median_and_notes():                 # median verification time, and the notes in the file
    cal = calibrate.calibrate(sample_rows(), {})            # rows as above
    assert cal["verify_seconds_median"] == 1.5              # every row has 1.5 s
    assert any("rollback" in n for n in cal["notes"])       # the rollback decision is written into the file


def test_calibration_is_json_serialisable():                # the calibration is JSON-serialisable
    json.dumps(calibrate.calibrate(sample_rows(), {}))      # no numpy types leak into the file


def test_repair_target_strips_the_prefix():                                          # repair_target strips the prefix
    assert calibrate.repair_target("repair_dns_service_down") == "dns_service_down"  # normal case
    assert calibrate.repair_target("other") == "other"                               # unknown names stay as they are


def test_main_writes_the_calibration_from_a_matrix_and_a_bank(tmp_path):                                # main writes the calibration from a matrix and a bank
    world = build_world(tmp_path / "w")                                                                 # synthetic bank and matrix
    out = tmp_path / "calibration_v1.json"                                                              # file to write
    calibrate.main(["--matrix", str(world["matrix"]), "--bank", str(world["bank"]), "--constants", str(CONSTANTS), "--out", str(out)])  # run the CLI
    cal = json.load(open(out, encoding="utf-8"))                                                        # read it back
    assert cal["n_rows"] == len(world["matrix_rows"])                                                   # every row used
    assert set(cal["t_settle_s"]) == set(MUST_FAULTS)                                                   # one T_settle per repair
    assert all(cal["t_settle_s"][f] is not None and cal["c_wrong_s"][f] is not None for f in MUST_FAULTS)  # nothing missing
    assert cal["source"]["matrix"] == str(world["matrix"])                                              # provenance recorded
    assert cal["verify_fail_counts"][A][A][1] == 15                                                     # 3 tuning instances x 5 correct repetitions


def test_read_matrix_rejects_a_file_without_the_documented_columns(tmp_path):  # a matrix without the documented columns is rejected
    bad = tmp_path / "bad.csv"                                                 # a matrix missing columns
    bad.write_text("instance_id,fault_id\nx,y\n", encoding="utf-8")            # too few columns
    with pytest.raises(ValueError, match="lacks columns"):                     # name them
        read_matrix(bad)                                                       # refused
