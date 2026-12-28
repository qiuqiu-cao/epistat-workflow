"""Offline synthetic cases. A successful route never confers human approval."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import sys

import pytest

from epistat import cli, competition, core, documents, empirical, isolation, selection
from test_architecture_guards import RG
from test_empirical_path import candidate
import test_research_ideas as fixtures


def _write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")
    return core.digest(path)


def _case(tmp_path, *, fixed=False):
    api = fixtures.module("research_ideas")
    project, cycle = fixtures.bundle_v2.__wrapped__(tmp_path, api)
    study = project / "studies/example"
    template = project / "templates/idea_cycle.json"
    registry = project / "config/research_skills.json"
    shutil.copyfile(Path(__file__).resolve().parents[1] / "templates/idea_cycle.json", template)
    refs = core.json_read(registry)
    refs["stages"]["idea"]["local_references"][1]["sha256"] = core.digest(template)
    _write(registry, refs)
    (project / "scripts").mkdir()
    shutil.copyfile(api.__file__, project / "scripts/research_ideas.py")
    path = api.prepare(project, "example", "pool", cycle["as_of"],
                       fixed_question="A specific user question" if fixed else None)
    folder = path.parent
    draft = core.json_read(path)
    cfg = draft["competition"]
    cfg["coordinator"] = "organizer"
    for n, (lens, job) in enumerate(competition.requests(study, "pool")["requests"].items()):
        findings = [dict(question="Synthetic problem " + str(n), decision="Possible action",
                         mechanism="different causes", source="synthetic locator", check="verify dates")]
        sha = _write(folder / "origins" / (lens + ".json"),
                     dict(actor=lens, request_sha256=job["request_sha256"], findings=findings))
        cfg["origins"][lens] = dict(sha256=sha, candidate_ids=["C" + str(n + 1)])
    c, _, r = candidate()
    cycle.update(competition=cfg, method_binding=draft["method_binding"],
                 exploration=dict(used=3, limit=5, unit="distinct decisions", budget_exhausted=False,
                                  can_change_choice=False, basis="no remaining discriminating information", leads=[]),
                 choice=dict(selected="C1", alternative="C2", status_quo="compare existing practice",
                             if_removed="verify second choice", basis="distinct information beyond alternative",
                             outside=dict(different_mechanism="service delay", search_ids=["S1"],
                                          finding="prior decision study", reason="already answered",
                                          status="no_better_option"), reconsider={}))
    cycle["evidence"][0]["reading_scope"] = "fulltext"
    cycle["candidates"][1].update(decision="hold", reopen_condition="new calendar",
                                  mechanism="independent timing of service access")
    cycle["candidates"][2]["mechanism"] = "differential transport coverage"
    cycle["pairwise_comparisons"][0].update(reverse_winner_or_tie="C1", reverse_reason="same after reversing")
    for row in cycle["candidates"]:
        row.update(contribution=deepcopy(c["contribution"]), locator="fixture source p.2",
                   intent=dict(kind="validation", decision=c["contribution"]["decision"],
                               endpoint="frozen endpoint", sample_basis="second population"))
    prior = deepcopy(cycle)
    prior.update(execution_status="planned", baseline_binding=None, choice=draft["choice"],
                 pairwise_comparisons=[], iterations=[])
    for row in prior["candidates"]:
        row["decision"] = "investigate"
    cycle["baseline_binding"] = dict(path="protocol/idea_cycles/pool/initial_pool.json",
                                    sha256=_write(folder / "initial_pool.json", prior))
    blind = competition.blind_pool(study, "pool")
    first = dict(request_sha256=blind["request_sha256"], reviewer="reader", outside_option="competing service",
                 judgments={k: dict(objection="weak effect", decisive_check="verify dates")
                            for k in cycle["initial_candidate_ids"]})
    cycle["first_read_sha256"] = _write(folder / "first_read.json", first)
    extra = study / "alternative.json"
    digest = _write(extra, dict(synthetic="alternative"))
    cycle["evidence"].append(dict(cycle["evidence"][0], id="E2", title="other synthetic paper",
                                   url="https://example.org/other", snapshot_path=extra.name, sha256=digest))
    _outside(cycle, extra.name, digest)
    ref = r["judgments"]["one"]
    review = dict(context="independent", reviewer="reader", stop=dict(
        decision="stop", selected="C1", alternative="C2", review_of_scope="original boundaries",
        outside_option="competing service", basis="checked comparisons", if_removed="wait for calendar",
        reconsider=[], user_question=cfg.get("question")), judgments={
            "C1": deepcopy(ref), "C2": dict(ref, decision="hold"), "C3": dict(ref, decision="reject")})
    return study, cycle, prior, review


def _outside(cy, path, digest):
    cy["searches"] = [cy["searches"][0], dict(cy["searches"][0], id="S2", purpose="outside",
        query="alternative care access", result_evidence_ids=["E2"], raw_path=path, sha256=digest,
        first_read_sha256=cy["first_read_sha256"])]
    cy["choice"]["outside"]["search_ids"] = ["S2"]


def _recheck(case):
    study, cy, _, _ = case
    raw = study / "recheck.json"
    dig = _write(raw, dict(synthetic="narrowed question"))
    cy["searches"].append(dict(cy["searches"][0], id="S3", purpose="recheck", query="scope after narrowing",
        result_evidence_ids=[], raw_path=raw.name, sha256=dig, first_read_sha256=cy["first_read_sha256"],
        rechecks={"C1": competition.scope_digest(cy["candidates"][0])}))
    cy["iterations"].append(dict(round=2, knowledge_gap="scope", change="new search",
                                 candidate_ids=["C1"], search_ids=["S3"]))


def _publish(case):
    study, cycle, prior, review = case
    folder = study / "protocol/idea_cycles/pool"
    review["snapshot"] = selection.snapshot(cycle)
    cycle["independent_review"] = dict(status="completed", reviewer=review["reviewer"],
                                       artifact_path="review/decision.json",
                                       sha256=_write(study / "review/decision.json", review))
    _write(folder / "cycle_final.json", cycle)
    return study


def _route(case):
    study, cycle, prior, review = case
    review["snapshot"] = selection.snapshot(cycle)
    cycle["independent_review"] = dict(status="completed", reviewer=review["reviewer"])
    return selection.route(cycle, review, prior)


@pytest.fixture
def case(tmp_path):
    return _case(tmp_path)


def test_current_cycle_full_path_and_tamper(case, monkeypatch):
    study = _publish(case)
    monkeypatch.setattr(core, "ROOT", study.parents[1])
    result = selection.assess(study, "pool")
    assert result["eligible"] == ["C1"] and result["competition_status"] == "reviewed"
    assert result["scientific_approval"] == "none"
    folder = study / "protocol/idea_cycles/pool"
    with (folder / "origins/evidence.json").open("ab") as f:
        f.write(b" ")
    with pytest.raises(ValueError):
        selection.assess(study, "pool")


def test_neutral_requests_and_pool_cli(case, monkeypatch, capsys):
    study, cycle, _, _ = case
    monkeypatch.setattr(cli, "_resolve_study", lambda name: (study, {}))
    for option in ("--explore", "--blind-pool"):
        monkeypatch.setattr(sys, "argv", ["epistat", "selection", "example", option, "pool"])
        cli.main()
        raw = capsys.readouterr().out
        assert all(label not in raw for label in ("shortlist", "decision_reason", "C1 has tighter", "organizer"))
        packet = json.loads(raw)
        if option == "--explore":
            assert set(packet["requests"]) == set(competition.LENSES)
            assert "C1" not in raw
        else:
            assert [x["id"] for x in packet["candidates"]] == cycle["initial_candidate_ids"]
    with pytest.raises(ValueError):
        competition.requests(study, "../escape")


@pytest.mark.parametrize(("damage", "expected"), [
    ("missing_contrast", "compare_strongest_alternative"),
    ("review_opposes_hold", "resolve_disagreement"),
    ("review_reopens", "independent_stop_review"),
    ("different_preference", "resolve_disagreement"),
    ("different_rival", "resolve_disagreement"),
    ("missed_prior", "review_all_candidates"),
    ("external_missing", "challenge_outside_pool"),
    ("external_not_added", "integrate_challenger"),
    ("reverse", "reconcile_order_effect"),
    ("outscored", "reconsider_preference"),
    ("shrink", "reopen_competition"),
    ("review_shrink", "reopen_competition"),
    ("open_lead", "check_decisive_evidence"),
    ("stale_lead", "reconcile_frontier"),
    ("spent", "report_unresolved_budget"),
])
def test_challenges_that_prevent_premature_choice(case, damage, expected):
    _, cy, _, r = case
    choice = cy["choice"]
    lead = dict(test="inspect policy date", change_if_found="different eligibility", status="open")
    if damage == "missing_contrast":
        cy["pairwise_comparisons"].clear()
    elif damage == "review_opposes_hold":
        r["judgments"]["C2"]["decision"] = "accept"
    elif damage == "review_reopens":
        r["stop"]["decision"] = "continue"
    elif damage == "different_preference":
        r["stop"]["selected"] = "C2"
    elif damage == "different_rival":
        r["stop"]["alternative"] = "C3"
    elif damage == "missed_prior":
        del r["judgments"]["C3"]
    elif damage == "external_missing":
        choice["outside"].clear()
    elif damage == "external_not_added":
        choice["outside"].update(status="added", candidate_id="C2")
    elif damage == "reverse":
        cy["pairwise_comparisons"][0]["reverse_winner_or_tie"] = "C2"
    elif damage == "outscored":
        cy["pairwise_comparisons"][0].update(winner_or_tie="C2", reverse_winner_or_tie="C2")
    elif damage == "shrink":
        cy["candidates"][0]["intent"]["endpoint"] = "indirect outcome"
    elif damage == "review_shrink":
        r["stop"]["reconsider"] = ["C1"]
    elif damage == "stale_lead":
        cy["exploration"].update(next_evidence=lead["test"], change_if_found=lead["change_if_found"])
    else:
        cy["exploration"]["leads"].append(lead)
        if damage == "spent":
            cy["exploration"].update(used=5, budget_exhausted=True)
    out = _route(case)
    assert out["eligible"] == [] and out["next_step"] == expected
    assert out["scientific_approval"] == "none"


def test_reconsider_after_contribution_change(case):
    _, cy, _, r = case
    item = cy["candidates"][0]
    item["intent"]["kind"] = item["contribution"]["kind"] = "extension"
    assert _route(case)["next_step"] == "reopen_competition"
    cy["choice"]["reconsider"]["C1"] = dict(change="no independent sample", tradeoff="new estimand",
                                          alternative="existing practice", search_ids=["S3"])
    _recheck(case)
    assert not _route(case)["eligible"]
    r["judgments"]["C1"]["after_change"] = "narrow application remains useful"
    assert _route(case)["eligible"] == ["C1"]


def test_empty_selection_needs_independent_closure(case):
    _, cy, _, r = case
    cy["candidates"][0]["decision"] = "reject"
    r["judgments"]["C1"]["decision"] = "reject"
    cy["choice"].update(selected=None, alternative=None)
    assert _route(case)["next_step"] == "resolve_disagreement"
    r["stop"].update(selected=None, alternative=None)
    assert _route(case)["next_step"] == "report_no_selection"


def test_single_question_with_no_viable_alternative(case):
    _, cy, _, r = case
    for row in cy["candidates"][1:]:
        row.update(decision="duplicate", duplicate_of="C1")
        r["judgments"][row["id"]].update(decision="duplicate")
    r["stop"]["alternative"] = cy["choice"]["alternative"] = None
    cy["pairwise_comparisons"].clear()
    assert _route(case)["eligible"] == ["C1"]
    del cy["choice"]["status_quo"]
    assert not _route(case)["eligible"]


def test_fixed_question_still_needs_independent_review(tmp_path):
    case = _case(tmp_path, fixed=True)
    study, cy, prior, r = case
    assert competition.requests(study, "pool")["requests"] == {}
    cy["choice"].pop("outside")
    assert _route(case)["eligible"] == ["C1"]
    del r["stop"]["user_question"]
    assert not _route(case)["eligible"]
    cy["competition"]["question"] = prior["competition"]["question"] = "edited"
    with pytest.raises(ValueError):
        competition.inspect_pool(study, "pool", prior)


def test_initial_hold_vs_pending(case):
    study, _, prior, _ = case
    row = prior["candidates"][0]
    row.update(decision="hold", reopen_condition="additional independent record")
    assert competition.inspect_pool(study, "pool", prior)
    del row["evidence_ids"]
    with pytest.raises(ValueError, match="unsupported hold"):
        competition.inspect_pool(study, "pool", prior)
    row.update(decision="investigate")
    assert competition.inspect_pool(study, "pool", prior)
    row.update(decision="shortlist")
    with pytest.raises(ValueError, match="preselect"):
        competition.inspect_pool(study, "pool", prior)


@pytest.mark.parametrize("damage", ["actor", "first_read", "missing", "strip", "budget", "edit"])
def test_binding_failures(case, damage):
    study, cy, prior, review = case
    folder = study / "protocol/idea_cycles/pool"
    if damage == "actor":
        cy["competition"]["coordinator"] = prior["competition"]["coordinator"] = " EVIDENCE "
    elif damage == "first_read":
        review["reviewer"] = "organizer"
    elif damage == "missing":
        path = folder / "first_read.json"
        first = core.json_read(path)
        del first["judgments"]["C2"]
        cy["first_read_sha256"] = _write(path, first)
    elif damage == "strip":
        del cy["competition"]
    elif damage == "budget":
        cy["exploration"]["unit"] = "other unit"
    else:
        prior["evidence"][0]["url"] = "https://example.org/other"
    cy["baseline_binding"]["sha256"] = _write(folder / "initial_pool.json", prior)
    _publish(case)
    verdict = fixtures.module("research_ideas").validate_cycle(study.parents[1], "example", cy)
    assert not verdict["ok"]


def test_legacy_replay_cannot_open_new_approval(case, monkeypatch):
    study, _, _, _ = case
    monkeypatch.setattr(empirical, "_protocol", lambda st: dict(cycle="pool", candidate="C1"))
    monkeypatch.setattr(selection, "assess", lambda *a: dict(competition_status="historical_only",
                                                            next_step="compare", eligible=["C1"]))
    _write(study / empirical.PLAN, {})
    with pytest.raises(ValueError, match="Historical cycle"):
        empirical.request_review(study)
    assert not (study / empirical.ACTIVE).exists()


def test_ver001_only_canonical_bound_cycle(case):
    study = _publish(case)
    root = study.parents[1]
    parent = study / "protocol/idea_cycles/pool"
    source = parent / "cycle_final.json"
    assert not RG.check_ver001(root, set())
    shutil.copyfile(source, study / "protocol/cycle_final.json")
    shutil.copyfile(source, parent / "cycle_final_backup.json")
    assert len(RG.check_ver001(root, set())) == 2
    _write(parent / "initial_pool.json", {})
    assert len(RG.check_ver001(root, set())) == 3


@pytest.mark.skipif(os.name != "nt", reason="Windows exclusive rename contract")
def test_windows_import_in_active_command(tmp_path):
    study = tmp_path / "studies/example"
    study.mkdir(parents=True)
    with isolation.research_command(tmp_path):
        isolation.bind_study(study)
        path = study / "literature/original.pdf"
        documents._immutable(path, b"synthetic")
        documents._immutable(path, b"synthetic")
        with pytest.raises(ValueError, match="changed"):
            documents._immutable(path, b"different")
        assert path.read_bytes() == b"synthetic" and path.stat().st_nlink == 1
        assert not list(path.parent.glob(".tmp-*"))


def test_disagreement_keeps_both_original_judgments(case):
    _, cycle, _, review = case
    pair = cycle["pairwise_comparisons"][0]
    pair["reverse_winner_or_tie"] = "C2"
    review["stop"]["order_review"] = {competition.fingerprint(pair): dict(
        winner_or_tie="C1", reason="new eligibility information", source_location="test table")}
    assert _route(case)["eligible"] == ["C1"]
    pair["reverse_reason"] = "new objections"
    assert _route(case)["next_step"] == "reconcile_order_effect"


def _admit_challenger(case, monkeypatch):
    study, cy, _, r = case
    entrant = deepcopy(cy["candidates"][0])
    entrant.update(id="later", title="Independent late question", mechanism="timing misalignment")
    cy["candidates"].append(entrant)
    cy["exploration"]["used"] += 1
    entrant["evidence_ids"].append("E2")
    entry = dict(candidate_id="later", reason="separate question", search_ids=["S2"], evidence_ids=["E2"])
    cy["iterations"].append(dict(round=2, knowledge_gap="other practice", change="late evidence",
                                 candidate_ids=["later"], search_ids=["S2"], additions=[entry]))
    cy["choice"].update(selected="later", alternative="C1")
    cy["choice"]["outside"].update(status="added", candidate_id="later")
    cy["pairwise_comparisons"].append(dict(cy["pairwise_comparisons"][0], candidate_b="later",
        winner_or_tie="later", reverse_winner_or_tie="later"))
    r["stop"].update(selected="later", alternative="C1")
    r["judgments"]["later"] = deepcopy(r["judgments"]["C1"])
    # Bind the updated overlap coverage, including the new question.
    report = study / "overlap.json"
    obj = core.json_read(report)
    obj["candidate_reports"].append(dict(candidate_id="later", triage_alerts=[]))
    cy["overlap_audit"]["sha256"] = _write(report, obj)
    monkeypatch.setattr(core, "ROOT", study.parents[1])
    _publish(case)
    check = fixtures.module("research_ideas").validate_cycle(study.parents[1], "example", cy)
    assert check["ok"], check["errors"]
    return study


def test_late_challenger_displaces_favorite(case, monkeypatch):
    study = _admit_challenger(case, monkeypatch)
    assert selection.assess(study, "pool")["eligible"] == ["later"]


@pytest.mark.parametrize("damage", ["empty", "wrong_result", "two_records"])
def test_outside_addition_uses_actual_results(case, monkeypatch, damage):
    study = _admit_challenger(case, monkeypatch)
    cy = case[1]
    step = cy["iterations"][-1]
    step["search_ids"].append("S1")
    entry = step["additions"][0]
    if damage == "empty":
        cy["searches"][1]["result_evidence_ids"] = []
    elif damage == "two_records":
        step["additions"].append(dict(entry, evidence_ids=["E1"]))
    entry.update(search_ids=["S1"] if damage == "two_records" else ["S1", "S2"], evidence_ids=["E1"])
    _publish(case)
    result = selection.assess(study, "pool")
    assert result["next_step"] == "integrate_challenger" and result["eligible"] == []


@pytest.mark.parametrize("phase", ["outside", "recheck", "at_change"])
def test_search_dates_cannot_contradict_the_recorded_sequence(case, monkeypatch, phase):
    study, cy, prior, r = case
    monkeypatch.setattr(core, "ROOT", study.parents[1])
    if phase == "at_change":
        prior["searches"][0]["date"] = cy["searches"][0]["date"] = "2026-11-17"
        cy["iterations"][0]["search_ids"].append("S2")
        _refresh_first(case)
    if phase != "outside":
        cy["candidates"][0]["intent"]["endpoint"] = "new outcome"
        cy["choice"]["reconsider"]["C1"] = dict(change="new outcome", alternative="usual care",
                                                tradeoff="prognosis", search_ids=["S3"])
        r["judgments"]["C1"]["after_change"] = "usable in narrow context"
        _recheck(case)
    cy["searches"][-1]["date"] = "2026-11-22"
    # Dates are execution dates. An identical day works. A date before the asserted dependency does not.
    assert selection.assess(_publish(case), "pool")["eligible"] == ["C1"]
    cy["searches"][-1]["date"] = "2026-11-21"
    result = selection.assess(_publish(case), "pool")
    assert result["eligible"] == []
    assert result["next_step"] == ("challenge_outside_pool" if phase == "outside" else "reopen_competition")


def test_precision_change_and_supplement_have_different_meanings(case, monkeypatch):
    study, cy, prior, _ = case
    monkeypatch.setattr(core, "ROOT", study.parents[1])
    row = cy["candidates"][0]
    before = competition.scope_digest(row)
    row["contribution"]["precision_basis"] = "precision below action threshold"
    assert selection.assess(_publish(case), "pool")["next_step"] == "reopen_competition"
    assert competition.scope_digest(row) != before
    row["contribution"]["precision_basis"] = "precision supported by sample audit"
    del prior["candidates"][0]["contribution"]["precision_basis"]
    _refresh_first(case)
    assert selection.assess(study, "pool")["eligible"] == ["C1"]


def test_dated_search_can_precede_coverage_cutoff(case):
    _, cy, prior, _ = case
    prior["searches"][0]["date"] = cy["searches"][0]["date"] = "2026-11-17"
    cy["searches"][1]["date"] = "2026-11-18"
    assert _route(case)["eligible"] == ["C1"]


def test_no_invented_candidates_required(case, monkeypatch):
    study, cy, prior, _ = case
    folder = study / "protocol/idea_cycles/pool"
    for record in (cy, prior):
        record["candidates"] = record["candidates"][:1]
        record["initial_candidate_ids"] = ["C1"]
        record["pairwise_comparisons"] = []
        record["exploration"].update(used=1, limit=1, budget_exhausted=True)
    cy["choice"]["alternative"] = None
    case[3]["stop"]["alternative"] = None
    for lens in ("practice", "limits"):
        origin = folder / "origins" / (lens + ".json")
        data = core.json_read(origin)
        data.update(findings=[], no_candidate="no usable question", source="provider policy")
        entry = dict(candidate_ids=[], sha256=_write(origin, data))
        for record in (cy, prior):
            record["competition"]["origins"][lens] = entry
    cy["baseline_binding"]["sha256"] = _write(folder / "initial_pool.json", prior)
    path = folder / "first_read.json"
    first = core.json_read(path)
    first.update(request_sha256=competition.blind_pool(study, "pool")["request_sha256"],
                 judgments={"C1": first["judgments"]["C1"]})
    cy["first_read_sha256"] = _write(path, first)
    cy["searches"][-1]["first_read_sha256"] = cy["first_read_sha256"]
    case[3]["judgments"] = {"C1": case[3]["judgments"]["C1"]}
    _publish(case)
    monkeypatch.setattr(core, "ROOT", study.parents[1])
    assert selection.assess(study, "pool")["eligible"] == ["C1"]


@pytest.mark.parametrize("mode", ["lost_lead", "altered_lead", "clone", "other_title", "old_outside",
                                  "same_bytes", "same_query", "changed_precision", "reuse_for_change"])
def test_preference_cannot_close_by_deleting_evidence_or_renaming(case, mode):
    _, cy, prior, _ = case
    if mode in ("lost_lead", "altered_lead"):
        prior["exploration"]["leads"] = [dict(test="inspect date", change_if_found="change target", status="open")]
        if mode == "altered_lead":
            cy["exploration"]["leads"] = [dict(test="other date", change_if_found="change target",
                status="resolved", search_ids=["S1"], disposition="confirmed")]
    elif mode in ("clone", "other_title"):
        for k in competition.TOPIC:
            cy["candidates"][1][k] = cy["candidates"][0][k]
        if mode == "other_title":
            cy["candidates"][1]["title"] = "a renamed question"
            cy["candidates"][1]["mechanism"] += "!"
    elif mode == "old_outside":
        cy["choice"]["outside"]["search_ids"] = ["S1"]
    elif mode == "same_bytes":
        cy["searches"][-1]["sha256"] = cy["searches"][0]["sha256"]
    elif mode == "same_query":
        cy["searches"][-1]["query"] = cy["searches"][0]["query"]
    elif mode == "changed_precision":
        cy["candidates"][0]["data_feasibility"] = "precision below decision threshold"
    else:
        cy["candidates"][0]["intent"]["kind"] = "extension"
        cy["choice"]["reconsider"]["C1"] = dict(change="scope", alternative="existing practice",
                                                tradeoff="narrower", search_ids=["S1"])
        case[3]["judgments"]["C1"]["after_change"] = "sufficient for comparison"
    assert not _route(case)["eligible"]


def test_recheck_bound_to_updated_question_and_iteration(case):
    _, cy, _, r = case
    row = cy["candidates"][0]
    row["intent"]["endpoint"] = "a different construct"
    cy["iterations"][0]["revisions"] = [dict(candidate_id="C1", field="endpoint")]
    cy["choice"]["reconsider"]["C1"] = dict(change="different target", alternative="status quo",
                                            tradeoff="external relevance", search_ids=["S3"])
    r["judgments"]["C1"]["after_change"] = "sufficient for action"
    _recheck(case)
    assert _route(case)["eligible"] == ["C1"]
    cy["iterations"][-1]["round"] = 1
    assert not _route(case)["eligible"]
    cy["iterations"][-1]["round"] = 2
    row["intent"]["endpoint"] = "new choice"
    assert not _route(case)["eligible"]


@pytest.mark.parametrize("damage", ["repeated", "too_early", "prior_original", "preexisting_raw"])
def test_new_search_must_supply_new_evidence_after_change(case, damage):
    _, cy, prior, r = case
    cy["candidates"][0]["intent"]["endpoint"] = "changed target"
    cy["choice"]["reconsider"]["C1"] = dict(change="new outcome", alternative="usual practice",
                                            tradeoff="indirectness", search_ids=["S3"])
    r["judgments"]["C1"]["after_change"] = "usable within narrow scope"
    _recheck(case)
    if damage == "repeated":
        cy["iterations"][0]["search_ids"].append("S3")
    elif damage == "too_early":
        cy["iterations"][-1]["round"] = 1
    elif damage == "prior_original":
        prior["evidence"][0]["reading_snapshot"] = {"sha256": cy["searches"][-1]["sha256"]}
    else:
        prior["searches"].clear()
        cy["searches"][0]["purpose"] = "recheck"
        cy["searches"][-1]["sha256"] = prior["evidence"][0]["sha256"]
    assert _route(case)["next_step"] == "reopen_competition"


def _refresh_first(case):
    study, cy, prior, _ = case
    folder = study / "protocol/idea_cycles/pool"
    cy["baseline_binding"]["sha256"] = _write(folder / "initial_pool.json", prior)
    path = folder / "first_read.json"
    first = core.json_read(path)
    first["request_sha256"] = competition.blind_pool(study, "pool")["request_sha256"]
    cy["first_read_sha256"] = _write(path, first)
    cy["searches"][-1]["first_read_sha256"] = cy["first_read_sha256"]
    _publish(case)


def _hold(case):
    _, cy, prior, r = case
    prior["candidates"][0].update(decision="hold", reopen_condition="new population")
    cy["candidates"][0].update(evidence_ids=["E1", "E2"], reopen_condition="new population")
    r["judgments"]["C1"].update(reopen_condition="new population", reopen_evidence_id="E2",
                                reopen_basis="second source distinct and relevant")
    _refresh_first(case)


def test_prior_hold_cannot_lose_condition_or_evidence(case, monkeypatch):
    study, cy, prior, r = case
    _hold(case)
    monkeypatch.setattr(core, "ROOT", study.parents[1])
    assert selection.assess(study, "pool")["eligible"] == ["C1"]
    r["judgments"]["C1"]["reopen_condition"] = "different criterion"
    _publish(case)
    assert selection.assess(study, "pool")["eligible"] == []
    cy["candidates"][0].update(evidence_ids=["E2"], closest_evidence_ids=["E2"])
    cy["candidates"][0]["prior_art_collisions"][0]["evidence_id"] = "E2"
    with pytest.raises(ValueError, match="prior hold evidence"):
        competition.validate(study, cy, prior)


def test_prior_reading_binding_cannot_disappear(case):
    study, cy, prior, _ = case
    _hold(case)
    snap = dict(path="article.pdf", sha256="c"*64)
    cy["evidence"][0]["reading_snapshot"] = snap
    # Supplementing an unbound item is fine here. Full validation still checks the actual bytes.
    competition.validate(study, cy, prior)
    prior["evidence"][0]["reading_snapshot"] = snap
    _refresh_first(case)
    del cy["evidence"][0]["reading_snapshot"]
    with pytest.raises(ValueError, match="reading binding"):
        competition.validate(study, cy, prior)


@pytest.mark.parametrize("change", ["as_of", "methods", "final", "rewrite_mode", "tie"])
def test_prepared_request_is_stable(case, change):
    study, cy, prior, _ = case
    folder = study / "protocol/idea_cycles/pool"
    if change == "as_of":
        prior["as_of"] = cy["as_of"] = "2025-01-01"
    elif change == "methods":
        prior["method_binding"] = cy["method_binding"] = {"different": True}
    elif change == "final":
        cy["as_of"] = "2024-10-01"
    elif change == "tie":
        row = cy["candidates"][1]
        row["id"] = "tie"
        cy["pairwise_comparisons"][0].update(candidate_b="tie", winner_or_tie="tie", reverse_winner_or_tie="tie")
        cy["choice"]["alternative"] = case[3]["stop"]["alternative"] = "tie"
        case[3]["judgments"]["tie"] = case[3]["judgments"].pop("C2")
        assert not _route(case)["eligible"]
        assert "Reserved comparison" in str(fixtures.module("research_ideas").validate_cycle(
            study.parents[1], "example", cy)["errors"])
        return
    else:
        plan = core.json_read(folder / "cycle.json")
        plan["competition"].update(mode="fixed", question="replacement")
        _write(folder / "cycle.json", plan)
    with pytest.raises(ValueError):
        competition.validate(study, cy, prior)


def test_immutable_close_failure_cleans_only_owned_temp(tmp_path, monkeypatch):
    original = Path.open

    class FailOnClose:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self.stream

        def __exit__(self, *args):
            self.stream.close()
            raise OSError("synthetic buffered write failure")

    with monkeypatch.context() as m:
        m.setattr(Path, "open", lambda p, *a, **kw: FailOnClose(original(p, *a, **kw)))
        with pytest.raises(OSError, match="buffered write"):
            documents._immutable(tmp_path / "item", b"record")
    assert list(tmp_path.iterdir()) == []
    other = tmp_path / ".tmp-123456789012"
    other.write_bytes(b"unrelated")
    from types import SimpleNamespace
    monkeypatch.setattr(documents, "uuid", SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="123456789012")))
    with pytest.raises(FileExistsError):
        documents._immutable(tmp_path / "item", b"record")
    assert other.read_bytes() == b"unrelated"
