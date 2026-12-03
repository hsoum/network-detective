"""Likelihood tables, built from a tiny synthetic bank written inside each test (no lab needed)."""
import json                                                          # read back tables_v1.json
import math                                                          # approximate comparisons
from pathlib import Path                                             # temporary bank folders

import pytest                                                        # fixtures and exception checks

from tools import likelihood, store                                  # modules under test
from tools.catalog import LABELS, TOOL_NAMES                         # label sets and the frozen tool order
from contracts import MUST_FAULTS                                    # the 9 hypotheses

A, B, C = "dns_service_down", "host_incorrect_dns", "dns_lookup_latency"  # three faults used in the synthetic bank


def instance(fault: str, n: int, split: str = "tuning", visible: bool = True, ticket: str = "dns_fail") -> dict:  # one line of instances.jsonl
    return {"instance_id": f"{fault}__pc_1_1_1_1__host-__{n}", "fault_id": fault, "split": split, "seed": n,  # identity
            "ticket_pc": "pc_1_1_1_1", "host": "dns_server", "intf": "", "params": {}, "n_users": 2,       # where it went
            "visible": visible, "ticket_label": ticket if visible else "ok", "ticket_output": "", "ticket_seconds": 1.0,  # what the user saw
            "injected_at": 0.0, "persisted": True, "reset_ok": True}  # bookkeeping


def runs(inst: dict, label_of, k: int = 2, seconds: float = 1.0, lines: int = 3) -> list[dict]:  # K repetitions of all 15 tools on one instance
    return [{"instance_id": inst["instance_id"], "fault_id": inst["fault_id"], "split": inst["split"], "tool": t, "rep": rep,  # identity
             "label": label_of(t), "seconds": seconds, "lines": lines, "tokens": 10 * lines, "bytes_sent": 100, "hops": 4,   # measurement
             "output": "", "ts": 0.0} for rep in range(k) for t in TOOL_NAMES]  # end of the row dict; K repetitions of all 15 tools


def write_bank(tmp_path: Path, items: list[tuple[dict, list[dict]]]) -> Path:  # write instances and runs the way bank.py does
    for inst, rows in items:                                         # one gzip member per instance
        store.append_runs(tmp_path, rows)                             # runs first, like bank.py
        store.append_instance(tmp_path, inst)                         # then the line that marks the instance complete
    return tmp_path                                                   # the bank folder


def dig_label(label: str):                                           # tool -> label function: dig_name gets `label`, every other tool says ok
    return lambda tool: label if tool == "dig_name" else "ok"         # dig_name gets the label, every other tool says ok


@pytest.fixture                                                       # pytest builds the bank for each test that asks for it
def bank(tmp_path):                                                  # 3 faults x 3 tuning instances; dig_name tells them apart
    items = []                                                        # (instance, runs) pairs
    for fault, label in ((A, "refused"), (B, "timeout"), (C, "slow")):  # three faults, each with its own dig_name label
        for n in range(3):                                            # three tuning instances of each
            inst = instance(fault, n, ticket="dns_slow" if fault == C else "dns_fail")  # latency instances are reported as slow lookups, the others as failed lookups
            items.append((inst, runs(inst, dig_label(label))))        # the instance and its runs
    return write_bank(tmp_path, items)                                # the folder holding instances.jsonl and runs.jsonl.gz


def test_columns_sum_to_one(bank):                                   # every P(. | fault) is a distribution
    t = likelihood.build_tables(str(bank))                            # tables from the tuning split
    for tool in TOOL_NAMES:                                          # all 15 tables
        p = t["tools"][tool]["p"]                                     # the table of one tool
        assert len(p) == len(LABELS[tool]) and len(p[0]) == len(MUST_FAULTS)  # labels x faults
        for j in range(len(MUST_FAULTS)):                             # one column per fault
            assert math.isclose(sum(row[j] for row in p), 1.0, abs_tol=1e-9)  # the column is a probability distribution
    tp = t["ticket"]["p"]                                            # the ticket table too
    for j in range(len(MUST_FAULTS)):                                 # same for the ticket table
        assert math.isclose(sum(row[j] for row in tp), 1.0, abs_tol=1e-9)  # each ticket column sums to one


def test_faults_are_separated(bank):                                 # the label that each fault produces is its likeliest one
    t = likelihood.build_tables(str(bank))                            # tables from the tuning split
    labels = t["tools"]["dig_name"]["labels"]                         # row labels of the dig_name table
    p = t["tools"]["dig_name"]["p"]                                   # its probabilities, rows = labels, columns = faults
    col = {f: [row[MUST_FAULTS.index(f)] for row in p] for f in (A, B, C)}  # the column of each seeded fault
    assert labels[col[A].index(max(col[A]))] == "refused"             # dns_service_down: refused is likeliest
    assert labels[col[B].index(max(col[B]))] == "timeout"             # host_incorrect_dns: timeout is likeliest
    assert labels[col[C].index(max(col[C]))] == "slow"                # dns_lookup_latency: slow is likeliest
    unseen = MUST_FAULTS.index("ospf_neighbor_missing")              # a fault with no data: uniform column
    assert all(math.isclose(row[unseen], 1 / len(labels)) for row in p)  # every label equally likely when there is no data


def test_exact_smoothed_value(bank):                                 # (count + alpha) / (N + alpha * labels)
    t = likelihood.build_tables(str(bank), alpha=0.5)                 # alpha forced to 0.5
    labels = t["tools"]["dig_name"]["labels"]                         # row labels of the dig_name table
    p = t["tools"]["dig_name"]["p"]                                   # its probabilities
    j, c = MUST_FAULTS.index(A), len(labels)                         # 3 instances x 2 reps = 6 refused runs
    assert math.isclose(p[labels.index("refused")][j], (6 + 0.5) / (6 + 0.5 * c))  # 6 refused runs out of 6: (6 + alpha) / (6 + alpha * labels)
    assert math.isclose(p[labels.index("ok")][j], 0.5 / (6 + 0.5 * c))  # no ok runs: alpha / (6 + alpha * labels)
    assert t["alpha"] == 0.5                                         # a given alpha is used as is


def test_ticket_table(bank):                                         # P(ticket label | fault) comes from instances.jsonl
    t = likelihood.build_tables(str(bank))                            # tables from the tuning split
    labels = t["ticket"]["labels"]                                    # row labels of the ticket table
    assert "ok" not in labels                                        # a ticket is by definition abnormal
    col = [row[MUST_FAULTS.index(C)] for row in t["ticket"]["p"]]     # the column of the latency fault
    assert labels[col.index(max(col))] == "dns_slow"                 # latency instances were reported as slow lookups


def test_invisible_and_other_splits_are_excluded(bank):              # DESIGN 3.5 and 7.1: only visible tuning instances count
    before = likelihood.build_tables(str(bank), alpha=0.5)            # tables without the extra instances
    ghost = instance(A, 7, visible=False)                            # invisible tuning instance whose runs all say ok
    scoring = instance(A, 1007, split="scoring")                     # scoring instance: must never touch the tuning tables
    healthy = instance("healthy", 1, split="healthy", visible=False)  # healthy instance: not a hypothesis
    for inst in (ghost, scoring, healthy):                           # add all three to the bank
        write_bank(bank, [(inst, runs(inst, lambda tool: "ok"))])     # add the extra instance to the bank
    after = likelihood.build_tables(str(bank), alpha=0.5)             # tables with the extra instances present
    assert after["tools"] == before["tools"] and after["ticket"] == before["ticket"]  # nothing changed
    assert after["invisible_excluded"][A] == 1                       # the invisible one is counted
    assert after["n_instances"][A] == 3                              # and only the visible three are used


def test_not_persisted_instances_are_kept_but_counted(bank):         # a fault that healed during the measurement stays in the tables, with a warning count
    healed = instance(A, 8)                                           # a visible instance whose fault healed
    healed["persisted"] = False                                       # bank.py records that the fault did not persist
    write_bank(bank, [(healed, runs(healed, lambda tool: "ok"))])     # its runs look healthy
    t = likelihood.build_tables(str(bank), alpha=0.5)                 # tables including it
    assert t["not_persisted"][A] == 1 and t["n_instances"][A] == 4   # counted, and still used
    j, labels = MUST_FAULTS.index(A), t["tools"]["dig_name"]["labels"]  # column of the fault and row labels
    assert t["tools"]["dig_name"]["p"][labels.index("ok")][j] > 0.2  # its healthy-looking runs moved the table


def test_alpha_small_when_data_are_consistent(bank):                 # held-out instances look like the others: little smoothing wins
    t = likelihood.build_tables(str(bank))                            # alpha chosen by cross-validation
    assert t["alpha"] == 0.1                                          # the smallest smoothing wins
    assert set(t["alpha_cv"]) == {0.1, 0.25, 0.5, 1.0}               # every candidate was scored
    assert t["alpha_cv"][0.1] < t["alpha_cv"][1.0]                    # and it really scored better than the largest


def test_alpha_large_when_held_out_labels_are_new(tmp_path):         # every instance shows labels the others never show: heavy smoothing wins
    items = []                                                        # (instance, runs) pairs
    for n, ticket in enumerate(("dns_fail", "dns_slow", "slow")):    # three instances of one fault, each unlike the other two
        inst = instance(A, n, ticket=ticket)                          # instance n has its own ticket label
        items.append((inst, runs(inst, lambda tool, n=n: LABELS[tool][n % len(LABELS[tool])])))  # instance n always shows the n-th label of every tool
    t = likelihood.build_tables(str(write_bank(tmp_path, items)))     # tables from the tuning split
    assert t["alpha"] == 1.0                                          # the largest smoothing wins
    assert t["alpha_cv"][1.0] < t["alpha_cv"][0.1]                    # and it really scored better than the smallest


def test_medians_and_hops(tmp_path):                                 # costs per (tool, fault) and per tool
    inst1, inst2 = instance(A, 1), instance(A, 2)                     # two instances of one fault
    items = [(inst1, runs(inst1, dig_label("refused"), seconds=1.0, lines=3)), (inst2, runs(inst2, dig_label("refused"), seconds=3.0, lines=5))]  # same labels, different run times and output sizes
    t = likelihood.build_tables(str(write_bank(tmp_path, items)))     # tables from the tuning split
    assert t["runtime_median_s"]["dig_name"][A] == 2.0               # median of two 1.0 s and two 3.0 s runs
    assert t["runtime_median_s"]["dig_name"][B] == 2.0               # no runs for B: falls back to the tool's overall median
    assert t["lines_median"]["dig_name"] == 4.0 and t["tokens_median"]["dig_name"] == 40.0  # median lines and tokens over the four runs of dig_name
    assert t["bytes_median"]["dig_name"] == 100.0                     # every run sent 100 bytes
    assert t["hops"]["ping_gateway"] == 0 and t["hops"]["ping_web"] == 4  # fixed by the design
    assert t["n_runs"]["dig_name"][A] == 4 and t["n_runs"]["dig_name"][B] == 0  # 2 instances x K=2


def test_unknown_label_is_an_error(tmp_path):                        # parser and catalogue must agree
    inst = instance(A, 1)                                             # one instance whose runs carry a label the catalogue does not know
    bad = write_bank(tmp_path, [(inst, runs(inst, dig_label("bogus")))])  # write it into a bank
    with pytest.raises(ValueError):                                   # the builder must refuse it
        likelihood.build_tables(str(bad))                             # unknown label bogus


def test_empty_bank_is_an_error(tmp_path):                           # nothing to estimate from
    with pytest.raises(ValueError):                                   # an empty bank has nothing to estimate from
        likelihood.build_tables(str(tmp_path))                        # no runs at all


def test_cli_writes_tables(bank, tmp_path):                          # `python -m tools.likelihood` writes the JSON file
    out = tmp_path / "out" / "tables_v1.json"                         # output file in a folder that does not exist yet
    assert likelihood.main(["--bank", str(bank), "--out", str(out)]) == 0  # the command-line entry point succeeds
    data = json.loads(out.read_text())                                # read the JSON back
    assert data["faults"] == list(MUST_FAULTS)                        # same fault order as contracts.MUST_FAULTS
    assert set(data["alpha_cv"]) == {"0.1", "0.25", "0.5", "1.0"}    # JSON object keys are strings
    assert set(data["tools"]) == set(TOOL_NAMES)                      # all 15 tools have a table
