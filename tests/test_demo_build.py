"""Tests of demo/build.py: the demo page is built only from recorded results, is deterministic and is one self-contained file."""

from __future__ import annotations                                       # type hints may name classes defined further down
import csv                                                               # the recorded incident tables
import json                                                              # the embedded data block and the invented result files
import re                                                                # search the page for outside references
from pathlib import Path                                                 # file-system paths
import pytest                                                            # test runner
from demo import build                                                   # module under test

REPO = Path(__file__).resolve().parent.parent                            # repository root
RESULTS = REPO / "results"                                               # the recorded results
HAS_RAW = (RESULTS / "raw" / "steps" / "replay").is_dir()                # step traces are not in git: a fresh clone has none
needs_raw = pytest.mark.skipif(not HAS_RAW, reason="results/raw/steps is not in git; run the experiments to get the step traces")  # skip cleanly
TERMS = ["cost_tests_s", "cost_repairs_s", "cost_damage_s", "cost_agent_s", "cost_escalation_s", "cost_outage_s"]  # the six cost terms
FAULT = "dns_service_down"                                               # the fault of the invented incidents
INST = ["dns_service_down__pc_1__x__1000", "dns_service_down__pc_2__x__1001"]  # two invented scoring instances
UNIFORM = [1.0 / 9.0] * 9                                                # the prior belief
SURE = [0.92] + [0.01] * 8                                               # a belief above every threshold


def step(iid, arm, n, kind, name="", label="", belief=UNIFORM, eig=0.0, cost=0.0, runner="", rb=0.0, rr=0.0, t=0.0):  # one step line
    """One line of raw/steps/replay/<arm>.jsonl with the StepRecord fields."""
    return {"incident_id": iid, "arm": arm, "step": n, "kind": kind, "name": name, "label": label, "belief": belief,  # which step
            "eig_bits": eig, "cost_s": cost, "runner_up": runner, "ratio_best": rb, "ratio_runner_up": rr, "elapsed_s": t}  # what it paid


def incident(arm, tau, inst, seed, breaks=False):                        # arm, threshold, instance, seed -> (CSV row, step lines)
    """One invented incident: ticket, one test, one repair, its check, and an estimated clean-up charge when breaks is set."""
    iid = f"replay-{arm}-{tau}-{inst}-{seed}"                            # the runner's incident id
    steps = [step(iid, arm, 0, "ticket", label="dns_fail", t=0.1),       # the complaint
             step(iid, arm, 1, "test", "named_status", "down", UNIFORM, 1.5, 1.25, "dig_name", 1.2, 0.8, 1.4),  # one test
             step(iid, arm, 2, "repair", "repair_" + FAULT, "", SURE, cost=10.0, t=11.4),  # the repair
             step(iid, arm, 3, "verify", "repair_" + FAULT, "pass", SURE, cost=2.5, t=13.9)]  # its check
    damage = 0.0                                                         # no clean-up by default
    if breaks:                                                           # the repair broke something else
        damage = 4.0                                                     # the estimated charge
        steps.append(step(iid, arm, 4, "rollback", "repair_" + FAULT, "cleanup_estimated", SURE, cost=damage, t=17.9))  # never an executed action
    t_restore = steps[-1]["elapsed_s"]                                   # the clock at the end
    row = {"incident_id": iid, "arm": arm, "tau": tau, "mode": "replay", "cost_model": "v1.1-R2", "seed": seed, "fault_id": FAULT,  # identity
           "instance_id": inst, "ticket_pc": "pc_1", "cost_tests_s": 1.25, "cost_repairs_s": 12.5, "cost_damage_s": damage,  # first cost terms
           "cost_agent_s": 0.0001, "cost_escalation_s": 0.0, "cost_outage_s": 2 * t_restore, "tokens_in": 0, "tokens_out": 0,  # other terms
           "restored": True, "escalated": False, "n_tests": 1, "n_repairs": 1, "n_wrong_repairs": 0, "first_repair_correct": True,  # outcome
           "first_repair_confidence": 0.92, "new_failures": int(breaks), "t_restore_s": t_restore, "repair_confidences": "[[0.92, true]]",  # outcome
           "first_repair_fault": FAULT, "escalation_reason": "", "n_users": 2, "provider_tag": "none", "n_failed_repairs": 0,  # outcome
           "repair_log": json.dumps([[FAULT, 0.92, True, True]])}        # every repair in full
    row["cost_total_s"] = sum(row[t] for t in TERMS)                     # the six terms add up to the total
    return row, steps                                                    # for the CSV and the step file


def write_csv(path: Path, rows: list[dict]) -> None:                     # file, rows -> writes a CSV table
    """Write rows as a CSV file with the keys of the first row as header."""
    path.parent.mkdir(parents=True, exist_ok=True)                       # make the folder
    with open(path, "w", newline="", encoding="utf-8") as fh:            # text file
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))            # one column per key
        writer.writeheader()                                             # header row
        writer.writerows(rows)                                           # the data


@pytest.fixture()                                                        # a fresh invented tree for every test
def tree(tmp_path):                                                      # -> dict of the paths build needs
    """A small invented results folder: two instances, arms A and E, two seeds each, one threshold."""
    results = tmp_path / "results"                                       # stands for results/
    rows, by_arm = [], {"A": [], "E": []}                                # CSV rows and step lines per arm
    for i, inst in enumerate(INST):                                      # each instance
        for seed in (100000 + 1000 * i, 100001 + 1000 * i):              # two replays: only the first is embedded
            for arm in ("A", "E"):                                       # each arm
                row, steps = incident(arm, "0.9", inst, seed, breaks=(arm == "A" and i == 0))  # one incident with a clean-up charge
                rows.append(row)                                         # for the table
                by_arm[arm].extend(steps)                                # for the step file
    write_csv(results / "incidents_replay.csv", rows)                    # the replay table
    write_csv(results / "incidents_live.csv", [{**rows[0], "mode": "live", "incident_id": "live-A-0.9-x-200000"}])  # one live row
    for arm, lines in by_arm.items():                                    # one step file per arm
        path = results / "raw" / "steps" / "replay" / f"{arm}.jsonl"     # where the runner writes them
        path.parent.mkdir(parents=True, exist_ok=True)                   # make the folder
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")  # JSON lines
    (results / "bank").mkdir()                                           # the bank folder
    (results / "bank" / "instances.jsonl").write_text("".join(json.dumps({"instance_id": inst, "fault_id": FAULT, "split": "scoring", "seed": 1000 + i,  # one line
        "ticket_pc": "pc_1", "n_users": 2, "visible": True, "ticket_label": "dns_fail", "ticket_output": "no servers could be reached"}) + "\n"  # each
        for i, inst in enumerate(INST)), encoding="utf-8")               # two scoring instances
    summary = {"tau": "0.9", "n_incidents": len(rows), "n_boot": 10, "seed": 1,  # headline fields
               "arm_summary": [{"arm": a, "tau": "0.9", "n": 4, "cost_mean": 30.0 + k, "cost_lo": 29.0, "cost_hi": 33.0, **{t: 1.0 for t in TERMS},  # one row per arm
                                "wrong_per_100_repairs": 1.0 * k, "escalation_rate": 0.0, "restored_rate": 1.0, "tests_mean": 1.0} for k, a in enumerate("AE")],  # two arms
               "planned_comparisons": [{"name": "E vs A", "arm_x": "E", "arm_y": "A", "mean_diff": -1.0, "lo": -2.0, "hi": -0.5, "n_pairs": 4, "p_holm": 0.01}],  # one comparison
               "hypotheses": {"H0": {"verdict": "supported"}, "H1": {"verdict": "not supported"}, "H2": {"verdict": "supported"},  # verdicts
                              "H3": {"verdict": "not supported"}, "H4": {"verdict": "not run: needs a model API key (DESIGN 11)"}},  # H4 was not run
               "replay_vs_live": [{"arm": "A", "fault_id": FAULT, "live_mean": 31.0, "replay_mean": 30.0, "replay_lo": 29.0, "replay_hi": 30.5, "inside": False, "n_live": 1, "n_replay": 4}],  # one row
               "clustered": {"label": "instance-clustered", "n_instances": 2, "tau": "0.9", "planned_comparisons": [],  # the complementary analysis
                             "arm_summary": [{"arm": a, "tau": "0.9", "n": 4, "n_instances": 2, "cost_mean": 30.0, "lo": 20.0, "hi": 40.0} for a in "AE"]}}  # wider intervals
    (results / "analysis" / "tables").mkdir(parents=True)                # analysis output folder
    (results / "analysis" / "summary.json").write_text(json.dumps(summary), encoding="utf-8")  # the summary
    write_csv(results / "analysis" / "tables" / "hypotheses.csv", [{"hypothesis": h, "statement": "s " + h, "rule": "r", "verdict": v["verdict"], "evidence": "e"}  # one row
                                                                     for h, v in summary["hypotheses"].items()])  # per hypothesis
    write_csv(results / "analysis" / "tables" / "per_fault_summary.csv", [{"arm": a, "tau": "0.9", "fault_id": FAULT, "n": 4, "cost_mean": 30.0, "cost_lo": 29.0, "cost_hi": 31.0}  # one row
                                                                           for a in "AE"])  # per arm
    deviations = tmp_path / "DEVIATIONS.md"                              # stands for docs/DEVIATIONS.md
    deviations.write_text("# Deviation log\n\n| # | Date | Change | Against | Reason and evidence |\n|---|---|---|---|---|\n"  # header
                          "| 1 | 2026-10-14 | First change | work plan | Because of `x \\| y` |\n| 2 | 2026-10-15 | Second change | DESIGN | Evidence |\n", encoding="utf-8")  # two entries
    evidence = tmp_path / "evidence.json"                                # stands for demo/evidence.json
    evidence.write_text(json.dumps({"tests_collected": 913, "tests_passed": 913, "command": "uv run pytest tests -q"}), encoding="utf-8")  # the test count
    return {"results": results, "deviations": deviations, "evidence": evidence, "rows": rows}  # everything a test needs


def page_data(html: str) -> dict:                                        # page text -> the embedded data block
    """Read the JSON block the page carries."""
    found = re.search(r'<script id="nd-data" type="application/json">(.*?)</script>', html, re.S)  # the data block
    assert found, "the page has no embedded data block"                  # it must be there
    return json.loads(found.group(1).replace("<\\/", "</"))              # undo the escaping of closing tags


def runs_of(data: dict) -> list[dict]:                                   # embedded data -> one dict per embedded incident
    """Embedded incidents with their row as a dict."""
    return [{**run, "row": dict(zip(data["row_fields"], run["row"]))} for run in data["runs"]]  # name the row cells


def test_build_is_deterministic(tree, tmp_path):                         # same inputs -> same bytes
    one = build.build(tmp_path / "one.html", tree["results"], tree["deviations"], tree["evidence"])  # first build
    two = build.build(tmp_path / "two.html", tree["results"], tree["deviations"], tree["evidence"])  # second build
    assert Path(one).read_bytes() == Path(two).read_bytes()              # identical files


def test_page_is_self_contained(tree, tmp_path):                         # no outside resource
    html = Path(build.build(tmp_path / "p.html", tree["results"], tree["deviations"], tree["evidence"])).read_text(encoding="utf-8")  # the page
    assert build.outside_references(html) == []                          # nothing is fetched from another machine
    assert "<link" not in html and "@import" not in html                 # no stylesheet link either
    assert not re.search(r"<script[^>]*\bsrc=", html)                    # every script is inline


def test_outside_references_are_found():                                 # the checker itself must catch a reference
    assert build.outside_references('<img src="https://example.org/a.png">') != []  # an image from the network
    assert build.outside_references("body{background:url(http://example.org/b.png)}") != []  # a stylesheet image
    assert build.outside_references('<script src="//cdn.example.org/x.js"></script>') != []  # a protocol-relative script
    assert build.outside_references('<svg xmlns="http://www.w3.org/2000/svg"></svg>') == []  # a namespace is a name, not a download


def test_one_replay_per_instance_arm_tau_with_the_first_seed(tree):      # only the first seed is embedded
    data = build.build_data(tree["results"], tree["deviations"], tree["evidence"])  # the data block
    runs = runs_of(data)                                                 # embedded incidents
    assert len(runs) == len(INST) * 2                                    # two instances x two arms x one threshold
    assert sorted({r["seed"] for r in runs}) == [100000, 101000]         # the first seed of each instance


def test_embedded_totals_equal_the_csv_rows(tree):                       # numbers are read, never recomputed
    data = build.build_data(tree["results"], tree["deviations"], tree["evidence"])  # the data block
    recorded = {r["incident_id"]: r for r in tree["rows"]}               # the CSV rows by id
    for run in runs_of(data):                                            # each embedded incident
        row = recorded[run["id"]]                                        # its CSV row
        assert run["row"]["cost_total_s"] == pytest.approx(float(row["cost_total_s"]), abs=1e-12)  # the total
        for term in TERMS:                                               # and each of the six terms
            assert run["row"][term] == pytest.approx(float(row[term]), abs=1e-12)  # unchanged
        assert run["consistent"] is True                                 # its steps add up to the row


def test_steps_that_disagree_with_the_row_are_flagged(tree):             # a stale trace must not pass silently
    path = tree["results"] / "raw" / "steps" / "replay" / "E.jsonl"      # arm E's steps
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]  # parsed
    lines[1]["cost_s"] += 5.0                                            # the first incident's test now costs more than its row says
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")  # written back
    data = build.build_data(tree["results"], tree["deviations"], tree["evidence"])  # the data block
    flags = {run["id"]: run["consistent"] for run in runs_of(data)}      # flag per incident
    assert flags[lines[1]["incident_id"]] is False                       # flagged
    assert sum(1 for ok in flags.values() if not ok) == 1                # and only that one


def test_estimated_clean_up_is_worded_as_a_charge(tree, tmp_path):       # a rollback step was never executed
    data = build.build_data(tree["results"], tree["deviations"], tree["evidence"])  # the data block
    kinds = {data["kinds"][s[0]] for run in data["runs"] for s in run["steps"]}  # step kinds embedded
    assert "rollback" in kinds                                           # the invented clean-up step is there
    html = build.render(data)                                            # the page
    assert "Estimated clean-up charge" in html                           # the wording of the page
    assert "nothing was executed" in html                                # said in plain words


def test_restored_is_worded_as_the_ticket_users_service():                # restored means the user's check passed, not a healthy network
    page = build.TEMPLATE.read_text(encoding="utf-8")                    # the page without data
    assert "User's service restored" in page                             # whose service is back
    assert "✓ Service restored" not in page                              # never the bare claim
    assert '"Service restored " +' not in page                           # nor in the closing sentence


def test_tied_beliefs_are_not_given_a_single_leader():                   # several causes at the same top belief
    page = build.TEMPLATE.read_text(encoding="utf-8")                    # the page without data
    assert "function leaders(" in page                                   # every cause at the top belief is found
    assert "No single cause stands out" in page                          # and the tie is said in words


def test_h4_sentence_follows_the_recorded_verdict():                     # nothing about a verdict is typed by hand
    page = build.TEMPLATE.read_text(encoding="utf-8")                    # the page without data
    assert "summary.json. H4 was not run." not in page                   # the fixed sentence is gone
    assert 'startsWith("not run")' in page                               # said only when the recorded verdict says so


def test_results_are_copied_from_summary_json(tree):                     # verdicts and intervals are the analysis' own
    data = build.build_data(tree["results"], tree["deviations"], tree["evidence"])  # the data block
    summary = json.loads((tree["results"] / "analysis" / "summary.json").read_text(encoding="utf-8"))  # the source
    assert {h: v["verdict"] for h, v in data["results"]["hypotheses"].items()} == {h: v["verdict"] for h, v in summary["hypotheses"].items()}  # verdicts
    assert data["results"]["hypotheses"]["H4"]["verdict"].startswith("not run")  # H4 stays "not run"
    assert data["results"]["arm_summary"] == summary["arm_summary"]      # registered intervals
    assert data["results"]["clustered"]["arm_summary"] == summary["clustered"]["arm_summary"]  # instance-clustered intervals


def test_deviations_and_evidence_are_read(tree):                         # the Evidence tab's sources
    data = build.build_data(tree["results"], tree["deviations"], tree["evidence"])  # the data block
    assert [d["n"] for d in data["deviations"]] == ["1", "2"]            # both entries
    assert data["deviations"][0]["reason"] == "Because of `x | y`"       # an escaped bar inside a cell is kept
    assert data["evidence"]["tests_collected"] == 913                    # from evidence.json
    assert data["counts"]["replay_incidents"] == len(tree["rows"])       # counted from the CSV
    assert data["counts"]["scoring_instances"] == len(INST)              # counted from the bank


def test_missing_evidence_file_is_not_an_error(tree):                    # the count is optional
    data = build.build_data(tree["results"], tree["deviations"], tree["results"] / "nothing.json")  # no such file
    assert data["evidence"] == {}                                        # the page then says the count was not recorded


def test_build_without_step_traces_refuses_to_write(tree, tmp_path):     # a fresh clone must not overwrite the page with an empty one
    for path in (tree["results"] / "raw" / "steps" / "replay").glob("*.jsonl"):  # every step file
        path.unlink()                                                    # gone, as in a fresh clone
    with pytest.raises(FileNotFoundError):                               # the build says what is missing
        build.build(tmp_path / "p.html", tree["results"], tree["deviations"], tree["evidence"])  # refuses
    assert not (tmp_path / "p.html").exists()                            # nothing was written


def test_real_deviation_log_is_parsed_in_full():                         # docs/DEVIATIONS.md is in git
    text = (REPO / "docs" / "DEVIATIONS.md").read_text(encoding="utf-8")  # the real log
    numbered = [line for line in text.splitlines() if re.match(r"\|\s*\d+\s*\|", line)]  # its numbered rows
    assert len(build.parse_deviations(REPO / "docs" / "DEVIATIONS.md")) == len(numbered) > 0  # none is lost


def test_committed_page_is_self_contained():                             # what a fresh clone opens
    page = REPO / "demo" / "index.html"                                  # the committed page
    if not page.exists():                                                # not built yet
        pytest.skip("demo/index.html has not been built")                # nothing to check
    assert build.outside_references(page.read_text(encoding="utf-8")) == []  # opens without a network


@needs_raw                                                               # real traces only
def test_real_embedded_incidents_match_their_csv_rows():                 # the real page's numbers are the recorded ones
    data = build.build_data(RESULTS, REPO / "docs" / "DEVIATIONS.md", REPO / "demo" / "evidence.json")  # the real data block
    csv.field_size_limit(10 ** 9)                                        # repair logs can be long
    with open(RESULTS / "incidents_replay.csv", newline="", encoding="utf-8") as fh:  # the registered arms' table
        recorded = {r["incident_id"]: r for r in csv.DictReader(fh)}     # rows by id
    main = [r for r in runs_of(data) if r["source"] == "main"]           # incidents of the registered arms
    assert len(main) == len({(r["instance_id"], r["arm"], r["tau"]) for r in recorded.values()})  # one per (instance, arm, tau)
    for run in main:                                                     # each one
        row = recorded[run["id"]]                                        # its CSV row
        assert run["row"]["cost_total_s"] == pytest.approx(float(row["cost_total_s"]), abs=1e-9)  # the total
        assert sum(run["row"][t] for t in TERMS) == pytest.approx(float(row["cost_total_s"]), abs=1e-6)  # the six terms add up to it
        assert run["consistent"] is True                                 # and the steps add up to the terms
    tagged = [r for r in runs_of(data) if r["source"] != "main"]         # model arms
    assert all(data["arms"][r["arm"]]["exploratory"] and data["arms"][r["arm"]]["model"] for r in tagged)  # tagged exploratory with the model name
