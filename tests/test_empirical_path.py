"""Invented inputs for engineering branches only. No human approval or scientific evidence."""
from copy import deepcopy
import json

import pytest

from epistat import core, empirical as emp, convergence, selection, source_chain, contracts


def candidate():
    value = dict(kind="validation", independence_verified=True, already_answered=False,
                 all_results_equivalent=False)
    for k in ("decision", "alternative", "prediction", "counterprediction", "derivation",
              "if_supported", "if_opposite", "if_near_zero", "if_uncertain", "precision_basis",
              "prior_dispute", "independence_basis", "added_information"):
        value[k] = "Synthetic " + k
    c = dict(id="one", decision="shortlist", contribution=value, evidence_ids=["ref"],
             closest_evidence_ids=["ref"], prior_art_collisions=[dict(collision_severity="partial")])
    doc = dict(id="ref", metadata_status="VERIFIED", lane="peer_reviewed", reading_scope="fulltext",
               source_location="test paper table", doi="10.1234/fixture-old", sha256="a" * 64)
    cycle = dict(candidates=[c], overlap_audit=dict(status="completed"), independent_review=dict(status="completed", reviewer="fixture"),
                 evidence=[doc], exploration=dict(can_change_choice=False, basis="alternatives exhausted"))
    judgment = dict(decision="accept", strongest_objection="uncertain parameters", value_basis="resolves disagreement",
                    source_location="test table", design_limits="design boundaries", unresolved=[])
    record = dict(context="independent", reviewer="fixture", judgments={"one": judgment})
    return c, cycle, record


def decide(cycle, record, pool=None):
    record["snapshot"] = selection.snapshot(cycle)
    return selection.route(cycle, record, pool or dict(candidates=[]))


def test_gate_distinguishes_validation():
    c, cycle, r = candidate()
    assert decide(cycle, r)["next_step"] == "compare"
    assert decide(cycle, r)["scientific_approval"] == "none"
    for k, expected in (("already_answered", "withdraw_claim"), ("all_results_equivalent", "stop_redundant"),
                        ("independence_verified", "verify_independence")):
        c["contribution"][k] = not c["contribution"][k]
        assert decide(cycle, r)["actions"]["one"] == expected
        c["contribution"][k] = not c["contribution"][k]
    c["prior_art_collisions"][0]["collision_severity"] = "direct_overlap"
    assert not decide(cycle, r)["eligible"]


def test_disagreement_and_resumption():
    c, cycle, r = candidate()
    r["judgments"]["one"]["unresolved"] = ["common source"]
    assert not decide(cycle, r)["eligible"]
    r["judgments"]["one"].update(unresolved=[], reopen_basis="new documentation",
                                  reopen_evidence_id="new", reopen_condition="confirmed independent")
    c["decision"] = "hold"
    pool = deepcopy(cycle)
    c["decision"] = "shortlist"
    c["title"] = "Relabel"
    assert decide(cycle, r, pool)["actions"]["one"] == "hold"
    cycle["evidence"].append(dict(cycle["evidence"][0], id="new"))
    c["evidence_ids"].append("new")
    assert not decide(cycle, r, pool)["eligible"]
    cycle["evidence"][1]["sha256"] = "b" * 64
    assert not decide(cycle, r, pool)["eligible"]
    cycle["evidence"][1]["doi"] = "10.1234/fixture-new"
    assert decide(cycle, r, pool)["eligible"] == ["one"]
    cycle["exploration"] = dict(next_evidence="follow up", change_if_found="choose another")
    assert decide(cycle, r)["next_step"] == "check_decisive_evidence"
    c["title"] = "Changed after review"
    assert not selection.route(cycle, r, pool)["eligible"]
    cycle["evidence"][0]["reading_scope"] = "metadata_only"
    cycle["exploration"].update(budget_exhausted=True, used=7, limit=7, can_change_choice=False, basis="complete search")
    assert decide(cycle, r)["next_step"] == "report_no_selection"


@pytest.mark.parametrize("size,gate", [(6, "abandon"), (25, "narrow"), (49, "narrow")])
def test_source_advice_distinguishes_default_from_planned_size(tmp_path, size, gate):
    proposal = dict(public_health_question="Check stock", target_population="bins on shift",
                    estimand="recorded quantities", exposure_field="row", outcome_field="qty",
                    alternative_explanations=["label error"], stop_conditions=["unreadable"])
    core.json_write(tmp_path / "vars.json", {"row": "aisle", "qty": "quantity"})
    src = dict(data="bins.csv", dictionary="vars.json", mapping={}, permitted=True,
               license="synthetic exercise", version="one shift", coverage="all bins", measurement="scanner")
    table = "row,qty\n" + "".join(f"{i % 2},{i}\n" for i in range(size))
    (tmp_path / "bins.csv").write_text(table)

    def advise(*sources, **options):
        return selection.compare_sources(tmp_path, dict(proposal={**proposal, **options}, sources=sources))

    result = advise(src)
    assert result["next_step"] == "review_precision"
    assert result["sources"][0]["decision"] == gate
    assert result["scientific_approval"] == "none"
    assert advise(src, min_intersection_n=50)["next_step"] == "seek_other_sources"
    assert advise(src, use_p_value_screen=True)["next_step"] == "seek_other_sources"
    assert advise(src, covariate_fields=["unavailable"])["next_step"] == "seek_other_sources"
    assert advise(dict(src, permitted=False))["next_step"] == "seek_other_sources"
    assert advise(dict(src, license=""))["next_step"] == "seek_other_sources"
    (tmp_path / "more.csv").write_text("row,qty\n" + "".join(f"{i % 2},{i}\n" for i in range(50)))
    more = dict(src, data="more.csv")
    assert advise(more, src) == advise(src, more)
    assert advise(more, src)["next_step"] == "compare_fit"
    (tmp_path / "bins.csv").write_text("row,qty\n0,\n1,\n")
    assert advise(src)["next_step"] == "seek_other_sources"


def test_compare_sources_uses_observations(tmp_path):
    proposal = dict(public_health_question="Test observation", target_population="synthetic adults",
                    estimand="descriptive comparison", exposure_field="x", outcome_field="y",
                    alternative_explanations=["confounding"], stop_conditions=["missing timing"],
                    min_intersection_n=3, min_outcome_events=1)
    sources = []
    for key, header in (("complete", "x,y"), ("absent", "x,z")):
        data = tmp_path / (key + ".csv")
        data.write_text(header + "\n" + "0,0\n1,1\n0,1\n1,0\n" * 20)
        dictionary = tmp_path / (key + ".json")
        core.json_write(dictionary, dict(variables={v:"test" for v in header.split(",")}))
        sources.append(dict(data=data.name, dictionary=dictionary.name, mapping={}, alias=key, permitted=True,
                            license="test license", version="test version", coverage="test site", measurement="test unit"))
    spec = dict(proposal=proposal, sources=sources)
    rows = selection.compare_sources(tmp_path, spec)
    assert sum(x["decision"] == "proceed" for x in rows["sources"]) == 1, rows
    sources[0]["alias"], sources[1]["alias"] = sources[1]["alias"], sources[0]["alias"]
    sources.reverse()
    assert selection.compare_sources(tmp_path, spec) == rows
    sources[-1]["permitted"] = False
    assert selection.compare_sources(tmp_path, spec)["next_step"] == "seek_other_sources"
    sources[-1]["mapping"]["estimand"] = "different"
    with pytest.raises(ValueError):
        selection.compare_sources(tmp_path, spec)


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "STUDIES", tmp_path)
    study = core.new_general_study("fixture")
    (study / "analysis").mkdir()
    raw = study / "data/raw/test.csv"
    data = study / "data/processed/table.csv"
    raw.write_text("x\n2\n4\n6\n")
    data.write_bytes(raw.read_bytes())
    (study / "analysis/clean.py").write_text("# synthetic fixture only")
    (study / "data/dictionary.txt").write_text("x: synthetic input")
    receipt = contracts.RawDownloadReceipt("https://example.org/test.csv", core.now(), core.digest(raw),
                 "CSV", "data/raw/test.csv", raw.stat().st_size, "data/dictionary.txt", read_only_enforced=True)
    core.json_write(study / "data/receipt.json", receipt.to_dict())
    raw.chmod(0o444)
    source_chain.register(study, "sample", "data/processed/table.csv", receipts=["data/receipt.json"],
                          transforms=["analysis/clean.py"])
    for name, formula in [("a", "mean(d$x)"), ("b", "sum(d$x)/length(d$x)")]:
        (study / f"analysis/{name}.R").write_text(
            "args <- commandArgs(TRUE)\nd <- read.csv(args[1])\nif (sum(!is.na(d$x))<2) stop(\"Insufficient observations\")\nm <- "+formula+
            "\ns <- sd(d$x)/sqrt(nrow(d))\njsonlite::write_json(list(n=nrow(d),n_total=nrow(d),"
            "estimate=m,se=s,lower=m-2*s,upper=m+2*s),args[2],auto_unbox=TRUE)\n")
    fields = {f:"test unit" for f in emp.FIELDS}
    plan = dict(study="fixture", kind="empirical", profile="formal", data_origin="public_observed",
                case="sample", family="general", cycle="fixture", candidate="a", data="data/processed/table.csv",
                code="analysis/a.R", reference_code="analysis/b.R", fields=fields,
                **{k:"synthetic test " + k for k in emp.REQUIRED})
    core.json_write(study / emp.PLAN, plan)
    cycle = study / "protocol/idea_cycles/fixture/cycle_final.json"
    core.json_write(cycle, dict(candidates=[dict(id="a", estimand=plan["estimand"])]))
    # Isolate two independently tested boundaries. No real-world release can use these stubs.
    monkeypatch.setattr(selection, "assess", lambda *a: dict(next_step="compare", eligible=["a"],
                        cycle_sha256=core.digest(cycle)))
    monkeypatch.setattr(emp, "_env", lambda: dict(test_env=True))
    yield study
    raw.chmod(0o644)


def fixture_decision(study, ident):
    path = study / emp.ROOT / ident / "review.json"
    record = core.json_read(path)
    record.update(decision="approved", reviewer="synthetic fixture only", reviewed_at=core.now(),
                  checks=dict.fromkeys(emp.CHECKS, True), rationale="engineering branch only")
    core.json_write(path, record)


def test_inspection_and_pending(sample):
    assert not emp.dispatch(sample, "inspect", None)["formal_permission"]
    assert not (sample / emp.ROOT).exists()
    ident = emp.request_review(sample)
    assert ident == emp.request_review(sample)
    with pytest.raises(ValueError, match="approval"):
        emp.dispatch(sample, "run", ident)
    assert not (sample / "workflow/dry").exists()
    fixture_decision(sample, ident)
    new = emp.request_review(sample, new=True)
    assert new != ident
    with pytest.raises(ValueError, match="Superseded"):
        emp.dispatch(sample, "run", ident)
    with pytest.raises(ValueError):
        emp.dispatch(sample, "run", "../test")
    with pytest.raises(ValueError):
        emp.dispatch(sample, "run", "simulation")
    with pytest.raises(ValueError):
        selection.artifact(sample, "../fixture/config/study_meta.json")


@pytest.mark.parametrize("name", ["analysis/a.R", "analysis/clean.py", "data/dictionary.txt", "data/processed/table.csv"])
def test_change_stops_execution(sample, name):
    ident = emp.request_review(sample)
    fixture_decision(sample, ident)
    (sample / name).write_text("changed")
    with pytest.raises(ValueError):
        emp.dispatch(sample, "run", ident)
    assert not (sample / "workflow/dry").exists()


@pytest.mark.integration
def test_real_paired_execution_and_export(sample, monkeypatch, capsys):
    ident = emp.request_review(sample)
    fixture_decision(sample, ident)
    state = emp.dispatch(sample, "run", ident)
    assert len(state["cases"]) == 2
    assert emp.dispatch(sample, "run", ident) == state
    with pytest.raises(ValueError, match="independently"):
        emp.dispatch(sample, "export", ident)

    def respond(request):
        return {"review": dict(context="independent", reviewer="fixture", snapshot=request["snapshot"],
                               decision="accept", checks={k: dict(passed=True, evidence="test fixture only")
                                                          for k in convergence.CHECKS})}

    monkeypatch.setattr(emp.finish, "_session", respond)
    import sys
    from epistat import cli
    monkeypatch.setattr(sys, "argv", ["epistat", "empirical", "finish", "fixture", "--review", ident])
    cli.main()
    assert json.loads(capsys.readouterr().out)["status"] == "ready_for_user"
    result = emp.dispatch(sample, "export", ident)
    assert emp.dispatch(sample, "verify", ident) == result
    path = sample / result["path"]
    obj = json.loads(path.read_text(encoding="utf8"))
    assert obj["values"]["estimate"] == 4 and len(obj["paired_runs"]) == 2
    obj["values"]["estimate"] = 5
    core.json_write(path, obj)
    with pytest.raises(ValueError, match="Changed export"):
        emp.dispatch(sample, "verify", ident)



def test_duplicate_claims_and_pending_checks():
    c, cycle, r = candidate()
    twin = deepcopy(c)
    twin.update(id="twin", title="same question with a new label")
    cycle["candidates"].append(twin)
    assert set(decide(cycle, r)["actions"].values()) == {"reconcile_duplicates"}
    twin["decision"] = "duplicate"
    assert decide(cycle, r)["eligible"] == ["one"]
    cycle["overlap_audit"]["status"] = "pending"
    assert not decide(cycle, r)["eligible"]


@pytest.mark.parametrize("item", [dict(n=1.4), dict(n_total=0), dict(se=-1), dict(upper=0), dict(extra=5)])
def test_invalid_export_fields(item):
    row = dict(n=2, n_total=3, se=1, lower=0, upper=5, estimate=3)
    with pytest.raises(ValueError):
        emp._check_numbers(dict(fields=dict.fromkeys(row)), {**row, **item})


def test_recovery_to_empty_directory(tmp_path):
    from importlib.util import module_from_spec, spec_from_file_location
    import zipfile
    spec = spec_from_file_location("recovery", core.ROOT / "scripts/verify_recovery.py")
    tool = module_from_spec(spec)
    spec.loader.exec_module(tool)
    source = tmp_path / "staged"
    source.mkdir()
    f = source / "one.csv"
    f.write_bytes(b"test")
    archive = tmp_path / "readback.zip"
    with zipfile.ZipFile(archive, "x") as target:
        target.write(f, f.name)
    args = dict(expected_id="file", expected_sha256=core.digest(archive))
    manifest = dict(file_id="file", sha256=core.digest(archive), files=tool.inventory(source))
    assert tool.check(archive, manifest, **args)["verified_members"] == 1
    with pytest.raises(ValueError, match="Wrong cloud"):
        tool.check(archive, manifest, **dict(args, expected_id="other"))
    for key in ("../bad", "CON", "sample:a", "a/../b", "dir./test"):
        with pytest.raises(ValueError):
            tool._name(key)
    manifest["files"]["one.csv"]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="Restored"):
        tool.check(archive, manifest, **args)
    assert f.read_bytes() == b"test"


def test_unverified_evidence_and_false_exhaustion_do_not_release():
    c, cycle, r = candidate()
    c["decision"] = "hold"
    prior = deepcopy(cycle)
    c["decision"] = "shortlist"
    r["judgments"]["one"].update(reopen_basis="reviewed methods", reopen_condition="independence of sources",
                                   reopen_evidence_id="new")
    c["evidence_ids"].append("new")
    cycle["evidence"].append(dict(id="new", lane="internal_study", reading_scope="metadata_only",
                                  metadata_status="UNKNOWN", sha256="b" * 64))
    assert not decide(cycle, r, prior)["eligible"]
    cycle["exploration"] = dict(budget_exhausted=True, can_change_choice=True)
    assert decide(cycle, r)["next_step"] == "report_unresolved_budget"


def test_collapsed_measurements_and_empty_dictionary(tmp_path):
    data = tmp_path / "data.csv"
    data.write_text("x,z\n" + "0,1\n1,0\n" * 40)
    core.json_write(tmp_path / "dictionary.json", {"x":"Exposure","z":"different measurement"})
    row = dict(data=data.name, dictionary="dictionary.json", mapping=dict(outcome_field="x"), permitted=True,
               license="test license", version="test version", coverage="test site", measurement="test unit")
    proposal = dict(public_health_question="test", target_population="test", exposure_field="x", outcome_field="y",
                    estimand="comparison", stop_conditions=["timing"], alternative_explanations=["selection"])
    spec = dict(proposal=proposal, sources=[row])
    with pytest.raises(ValueError, match="collapsed"):
        selection.compare_sources(tmp_path, spec)
    row["mapping"]["outcome_field"] = "z"
    core.json_write(tmp_path / "dictionary.json", {})
    assert selection.compare_sources(tmp_path, spec)["sources"][0]["decision"] != "proceed"


@pytest.mark.parametrize("target", ["protocol/empirical_reviews/current.json",
                                    "protocol/empirical_reviews/id/review.json",
                                    "workflow/empirical/run/start.json", "exports/empirical/id/empirical.json"])
def test_managed_outputs_block_generic_writes(sample, target):
    from epistat import isolation, tasks
    with pytest.raises(isolation.WriteBoundary):
        isolation.require_result(sample / target, core.ROOT, owner=sample)
    with pytest.raises(ValueError):
        tasks._target(sample, target)


def accept_pair(root, state):
    for case, result in state["cases"].items():
        assert result["action"] == "review", result
        checks = {k: dict(passed=True, evidence="test fixture only") for k in convergence.CHECKS}
        convergence.advance(root, case, review=dict(context="independent", reviewer="fixture",
                            snapshot=result["snapshot"], checks=checks, decision="accept"))


@pytest.mark.integration
def test_explicit_rereview_preserves_pair_and_budget(sample):
    for index in range(2):
        ident = emp.request_review(sample, new=True)
        fixture_decision(sample, ident)
        state = emp.dispatch(sample, "run", ident)
        accept_pair(sample / state.get("workspace", "."), state)
        emp.dispatch(sample, "export", ident)
    assert state["remaining_before_run"] == 7


@pytest.mark.integration
def test_failed_implementation_then_repaired_rereview(sample):
    program = sample / "analysis/a.R"
    correct = program.read_text()
    program.write_text('stop("synthetic failure")')
    first = emp.request_review(sample)
    fixture_decision(sample, first)
    failed = emp.dispatch(sample, "run", first)
    assert "repair" in {v["action"] for v in failed["cases"].values()}
    assert failed == emp.dispatch(sample, "run", first)
    program.write_text(correct)
    second = emp.request_review(sample, new=True)
    fixture_decision(sample, second)
    fixed = emp.dispatch(sample, "run", second)
    accept_pair(sample / fixed.get("workspace", "."), fixed)
    emp.dispatch(sample, "export", second)
    assert fixed["remaining_before_run"] == 7

    old = sample / failed["workspace"]
    files = [next((old / "workflow/dry_runs/primary").glob("*/sandbox.json")),
             old / "a.R", sample / emp.ROOT / first / "review.json", old / "data.csv"]
    for path in files:
        held = path.with_suffix(".held")
        path.rename(held)
        try:
            with pytest.raises(ValueError):
                emp.dispatch(sample, "verify", second)
        finally:
            held.rename(path)
    emp.dispatch(sample, "verify", second)


@pytest.mark.integration
def test_missing_ledger_cannot_reset_rereview(sample):
    first = emp.request_review(sample)
    fixture_decision(sample, first)
    state = emp.dispatch(sample, "run", first)
    prior = sample / state["workspace"]
    ledger = prior / "workflow/dry/primary/current.json"
    ledger.rename(ledger.with_suffix(".held"))
    with pytest.raises(ValueError):
        emp.dispatch(sample, "run", first)
    second = emp.request_review(sample, new=True)
    fixture_decision(sample, second)
    with pytest.raises(ValueError, match="ledger"):
        emp.dispatch(sample, "run", second)
