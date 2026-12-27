"""Native paper writing smoke cases, editorial counterexamples, and provenance regressions."""
from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from epistat import autopilot, branch_explorer, core, environments, exports, manuscript, workflow, writing_audit as audit
from epistat.model_runner import CallableRunner, ModelConfig

PRIMARY = ["effect", "lo", "hi"]
DRAFT = """# Health survey demonstration

## Abstract

The estimate was {{number:effect}} (CI {{number:lo}} to {{number:hi}}).

## Introduction

An alternative is described elsewhere {{cite:second}}.

## Methods

We accounted for survey weights, strata and PSUs {{cite:first}}.

## Results

### Primary analysis

We estimated {{number:effect}} (CI {{number:lo}} to {{number:hi}}).

## Discussion

We cannot infer a causal effect. Earlier studies used a different domain {{cite:second}}.
"""


@pytest.fixture
def study(tmp_path):
    root = tmp_path / "paper"
    run = root / "runs/demo"
    core.json_write(run / "manifest.json", {"run_id": "demo", "status": "complete", "signature": {"profile": "demo"}})
    core.json_write(run / "output.json", {"models": [{"effect": 0.7, "lo": 0.5, "hi": 0.9}, {"lo": 0.5}]})
    core.json_write(root / "literature/combined_records.json", [
        {"source_id": key, "title": key.title(), "pmid": str(i)} for i, key in enumerate(("first", "second"), 1)
    ])
    (root / "literature/read.md").write_text("First\nSecond\n", encoding="utf-8")
    names = ["literature/combined_records.json", "literature/read.md", "runs/demo/output.json", "runs/demo/manifest.json"]
    catalog = {
        "schema_version": 1, "study_id": root.name, "evidence_class": "DEMONSTRATION",
        "inputs": [{"path": name, "sha256": core.digest(root / name)} for name in names],
        "numbers": [{"id": key, "path": names[2], "pointer": f"/models/0/{key}", "expected": value, "format": ".1%"}
                    for key, value in zip(PRIMARY, [0.7, 0.5, 0.9])],
        "citations": ["first", "second"],
        "citation_evidence": {key: {"path": names[1], "location": f"L{i}", "verification_status": "abstract_checked"}
                              for i, key in enumerate(("first", "second"), 1)},
        "review": {"status": "accepted", "content_sha256": "old"}, "slides": [{"title": "old"}],
    }
    core.json_write(root / "manuscript/bindings.json", catalog)
    (root / "manuscript/paper.md").write_text(DRAFT, encoding="utf-8")
    return root


def build(study, *, write=False):
    return manuscript.prepare(study, "manuscript/paper.md", "manuscript/bindings.json", "survey", PRIMARY, write=write)


def test_native_preview_and_durable_candidate_require_fresh_independent_review(study):
    result = build(study)
    assert not (study / "workflow").exists()
    assert "DEMONSTRATION · UNVERIFIED" in result["preview"]
    assert result["preview"].count("70.0% (CI 50.0% to 90.0%)") == 2
    assert "elsewhere [1]" in result["preview"] and "PSUs [2]" in result["preview"]
    assert result == build(study, write=True)
    root = study / "workflow/manuscript"
    assert {p.name for p in root.iterdir()} == {"preview.md", "trace.json", "candidate.json", "review.md"}
    candidate = core.json_read(root / "candidate.json")
    assert "review" not in candidate and "slides" not in candidate
    assert exports.content_sha256(candidate) == result["report"]["content_sha256"]
    assert result["report"]["citations"][0]["assessment"] == "requires_claim_review"
    assert result["report"]["outline"][3]["numbers"] == PRIMARY
    assert result["report"]["numbers"]["effect"]["pointer"] == "/models/0/effect"
    assert exports.preview_manifest(study, candidate, "docx")["review_status"] == "missing_review"
    with pytest.raises(ValueError, match="independent"):
        exports.validate_manifest(study, candidate, "docx")
    exports.record_independent_review(root / "candidate.json", "fixture reviewer")
    signed = core.json_read(root / "candidate.json")
    assert exports.validate_manifest(study, signed, "docx")["document"]["sections"][0]["heading"] == "Abstract"
    with pytest.raises(ValueError, match="Preserve signed"):
        build(study, write=True)
    (study / "manuscript/paper.md").write_text(DRAFT.replace("alternative", "comparison"), encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        exports.validate_manifest(study, signed, "docx")


@pytest.mark.parametrize("old,new,match", [
    ("{{number:lo}}", "{{number:hi}}", "order"),
    ("{{number:effect}}", "70%", "unbound"),
    ("{{number:effect}}", "{{{number:effect}}}", "malformed"),
    ("The estimate was", "TODO", "unfinished"),
    ("## Discussion", "## Notes", "discussion"),
    ("We cannot", "{{number:other}} We cannot", "absent"),
    ("{{cite:second}}", "{{cite:unknown}}", "citation"),
    ("{{number:lo}} to {{number:hi}}", "", "uncertainty"),
])
def test_invalid_draft_does_not_publish_partial_outputs(study, old, new, match):
    (study / "manuscript/paper.md").write_text(DRAFT.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        build(study, write=True)
    assert not (study / "workflow").exists()


@pytest.mark.parametrize("problem,match", [
    ("hash", "SHA-256"), ("record", "same result record"), ("scale", "display scale"),
    ("location", "location"), ("expected", "differs"), ("raw", "Raw data"), ("path", "study-relative"),
])
def test_rejects_mismatched_or_unlocated_evidence(study, problem, match):
    path = study / "manuscript/bindings.json"
    source = core.json_read(path)
    if problem == "hash":
        source["inputs"][0]["sha256"] = "0" * 64
    elif problem == "record":
        source["numbers"][1]["pointer"] = "/models/1/lo"
    elif problem == "scale":
        source["numbers"][0]["scale"] = 100
    elif problem == "location":
        source["citation_evidence"]["second"]["location"] = " "
    elif problem == "expected":
        source["numbers"][0]["expected"] = 0.8
    elif problem == "raw":
        core.json_write(study / "data/raw/raw.json", {})
        source["bibliography"] = "data/raw/raw.json"
    else:
        source["bibliography"] = "../other.json"
    core.json_write(path, source)
    with pytest.raises(ValueError, match=match):
        build(study)


def test_formal_gate_and_demo_profile_remain_independent(study, monkeypatch):
    path = study / "manuscript/bindings.json"
    core.json_write(path, {**core.json_read(path), "evidence_class": "FORMAL"})
    core.json_write(study / "config/study.yaml", core.default_config("paper"))
    with pytest.raises(ValueError, match="review|approval"):
        build(study)
    monkeypatch.setattr("epistat.review.validate_formal_review", lambda *args: {})
    with pytest.raises(ValueError, match="demonstration"):
        build(study)


def test_legacy_diagnosis_chinese_and_english_drift_and_findings():
    draft = """# 调查
## 摘要
暴露导致患病率升高 12%。
## 引言
近年来，已有研究。
## 方法
我们使用了权重。
## 结果
患病率为 11%。
## 讨论
患病率为 11%。

This does not cause harm.
"""
    report = audit.diagnose(draft, "survey")
    codes = [i["code"] for i in report["issues"]]
    assert {"generic_opening", "repeated_lead", "survey_design", "abstract_alignment", "uncertainty"} <= set(codes)
    assert codes.count("causal_language") == 1
    assert report["outline"][0]["line"] == 3
    assert report["scientific_review_status"] == "UNVERIFIED"
    assert "12%" in audit.report_text(report)
    report = audit.diagnose("## Results\nCoverage was 90%.", "simulation")
    assert {i["code"] for i in report["issues"]} == {"mcse", "uncertainty", "failures"}


@pytest.mark.parametrize("delta", ["+0.23 [4]", "-0.23 [5]", "-0.23% [4]", "-0.32 [4]", "-0.23"])
def test_prose_polish_regression(delta, tmp_path, capsys):
    original, current = tmp_path / "source.md", tmp_path / "edited.md"
    original.write_text("An estimate of -0.23 [4].", encoding="utf8")
    current.write_text(f"We observed {delta}.", encoding="utf8")
    assert manuscript.main(["diagnose", str(current), "--against", str(original), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["issues"][0]["code"] == "protected_change"
    current.write_text("We observed -0.23 [4].", encoding="utf8")
    assert manuscript.main(["diagnose", str(current), "--against", str(original)]) == 0


def test_workflow_does_not_promote_empty_headings_or_claim_approval(tmp_path):
    draft = tmp_path / "manuscript/paper.md"
    draft.parent.mkdir()
    draft.write_text(DRAFT.split("## Discussion")[0] + "## Discussion\n", encoding="utf8")
    state = workflow.collect_status(tmp_path)
    assert state["stages"][3]["status"] == "draft_present_review_needed"
    assert state["stages"][4]["status"] == "not_started"
    assert any("补写 discussion" in text for text in state["next_actions"])


def test_brief_no_unobserved_sensitivity_or_invented_denominator():
    out = {"n_total": 100, "n_observed": None, "estimate": 0.2, "ci_low": 0.1, "ci_high": 0.3, "df": 10.25}
    summary = {"selected_branch_id": "main", "decision": "proceed", "branches_passed": 1, "branches_total": 1,
               "branches": [{"branch_id": "main", "role": "primary", "scale": "difference", "passed": True, "output": out}]}
    packet, drafts = autopilot._build_bound_packet_from_branch(summary, summary_sha256="a" * 64)
    assert "concordant" not in drafts["results.md"]
    assert packet["facts"]["n_analytic"]["source"].endswith("/n_total")
    assert "analytic count was unavailable" in drafts["results.md"]
    assert "We analysed" not in drafts["speech.md"]
    assert packet["facts"]["design_df"]["display"] == "10.25"
    assert autopilot._score_draft(drafts, packet)["passed"]
    for text in ("No numbers.", "{{number:unknown}}", None):
        assert not autopilot._score_draft({**drafts, "results.md": text}, packet)["passed"]
    for fragment in ("−\n{{number:primary_est}}", "{{number:primary_est}}\r\n%", "-\r\n  {{number:primary_est}}"):
        changed = drafts["results.md"].replace("{{number:primary_est}}", fragment)
        score = autopilot._score_draft({**drafts, "results.md": changed}, packet)
        assert not score["passed"] and score["unbound_digit_count"] == 1
    summary["decision"] = "pivot_narrow"
    summary["branches"][0]["role"] = "fallback_narrow"
    _, revised = autopilot._build_bound_packet_from_branch(summary, summary_sha256="a" * 64)
    assert "primary analysis failed" in revised["results.md"]
    del out["n_total"]
    with pytest.raises(ValueError, match="denominator"):
        autopilot._build_bound_packet_from_branch(summary, summary_sha256="a" * 64)


def test_binding_failures_travel_back_to_author_even_if_overlooked_in_blind_review(tmp_path):
    cfg = ModelConfig()
    env = environments.default_environments(tmp_path / "workflow/environments", cfg)["writing_defense"]

    def author(request, _):
        feedback = request.user_payload.get("allowed_feedback")
        if feedback is None:
            return {"text": "missing"}
        assert feedback == {"decision": "revise", "actionable_comments": ["Missing estimate"]}
        return {"text": "repaired"}

    result = environments.run_blind_review_loop(
        tmp_path, env, "write", {}, {},
        author_runner=CallableRunner(cfg, author),
        reviewer_runner=CallableRunner(cfg, lambda *_: {"decision": "accept", "actionable_comments": []}),
        scorer=lambda out: {"passed": True} if out["text"] == "repaired" else
        {"passed": False, "binding_errors": ["Missing estimate"]}, max_rounds=2,
    )
    assert result["rounds_executed"] == 2 and result["final_revised_score"]["passed"]


def test_writing_route_includes_native_method_and_source_fingerprints(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(core.ROOT / "scripts"))
    from research_capabilities import capability_route

    registry = core.json_read(core.ROOT / "config/research_skills.json")
    registry["stages"]["writing"]["sources"] = []  # isolate native resources from external archives
    catalog = core.json_read(core.ROOT / "config/research_capabilities.json")
    core.json_write(tmp_path / "config/research_skills.json", registry)
    core.json_write(tmp_path / "config/research_capabilities.json", catalog)
    core.json_write(tmp_path / "config/research_tools.json", {})
    for rel in (catalog["capabilities"]["writing"]["workflow_reference"], "templates/manuscript_example.md"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(core.ROOT / rel, tmp_path / rel)
    core.json_write(tmp_path / "studies/paper/manuscript/bindings.json", {})
    doc = capability_route(tmp_path, registry, catalog, "writing", "paper")
    packet = core.json_read(doc.with_suffix(".json"))
    assert packet["scientific_review_status"] == "UNVERIFIED"
    assert "Native writing-method" in doc.read_text(encoding="utf8")
    assert Path(packet["inputs"][0]["path"]).name == "bindings.json"
    for row in packet["local_references"] + packet["capability_resources"]:
        assert core.digest(row["path"]) == row["sha256"]


@pytest.mark.parametrize("replacement", ["-{{number:effect}}", "− {{number:effect}}", "{{number:effect}}%", "{{number:effect}} ％", "{{number:effect}}\n%"])
def test_sign_and_unit_cannot_be_changed_outside_binding(study, replacement):
    changed = DRAFT.replace("{{number:effect}}", replacement, 1)
    (study / "manuscript/paper.md").write_text(changed, encoding="utf8")
    assert {i["code"] for i in audit.diagnose(changed, "survey", original=DRAFT)["issues"]} >= {
        "protected_change", "numeric_modifier"}
    with pytest.raises(ValueError, match="external sign"):
        build(study)
    assert audit.diagnose("20 percent", "survey", original="20 percentage points")["issues"][0]["code"] == "unit_change"


def test_supplement_repeated_notes_are_traced_without_prose_repetition_warnings():
    note = "The denominator includes failures {{number:n}}."
    draft = DRAFT + f"\n## Supplement A\n{note}\n\n## Supplement B\n{note}\n"
    report = audit.diagnose(draft, "simulation")
    assert all(p["numbers"] == ["n"] for p in report["outline"][-2:])
    assert not any(i["code"] == "repeated_lead" for i in report["issues"])


def test_two_key_mcse_scale_and_nested_abstract(study):
    draft = DRAFT.replace("{{number:lo}} to {{number:hi}}", "{{number:lo}}").replace("CI ", "MCSE ")
    draft = draft.replace("The estimate", "Results: The estimate").replace("## Introduction", "Conclusions: Limited.\n\n## Introduction")
    draft += "\n## Limitations\n\nThis proves the claim {{number:effect}} {{cite:first}}."
    (study / "manuscript/paper.md").write_text(draft, encoding="utf8")
    path = study / "manuscript/bindings.json"
    catalog = core.json_read(path)
    # Synthetic field representing a Monte Carlo SE, on the same scale as the primary estimate.
    def preview():
        return manuscript.prepare(study, "manuscript/paper.md", "manuscript/bindings.json", "simulation", PRIMARY[:2])

    report = preview()["report"]
    assert report["outline"][-1]["heading"] == "Limitations"
    assert report["outline"][-1]["citations"] == ["first"]
    assert report["outline"][-1]["numbers"] == ["effect"]
    assert [p["label"] for p in report["read_across"]][-2:] == ["摘要结果", "摘要末段"]
    assert any(i["code"] == "causal_language" for i in audit.diagnose(draft, "survey")["issues"])
    for wrong in (-1, 0, 100):
        catalog["numbers"][1]["scale"] = wrong
        core.json_write(path, catalog)
        with pytest.raises(ValueError, match="display scale"):
            preview()


@pytest.mark.parametrize("reviewer", ["   ", 42, ["name"], True])
def test_blank_reviewer_never_authorizes_export(study, reviewer):
    candidate = build(study)["candidate"]
    candidate["review"] = {"reviewer": reviewer, "context": "independent", "status": "accepted",
                           "content_sha256": exports.content_sha256(candidate)}
    assert not exports.preview_manifest(study, candidate, "docx")["ready_for_export"]
    with pytest.raises(ValueError, match="independent"):
        exports.validate_manifest(study, candidate, "docx")


@pytest.mark.parametrize("estimate,scale,high,expected", [
    (0.55, "difference", None, "could not compare"),
    (0.55, "ratio", 0.7, "could not compare"),
    (0, "difference", 0.7, "at the null"),
    (-0.15, "difference", 0.7, "reversed"),
    (0.5, "difference", 0.7, "overlapped"),
])
def test_sensitivity_claims_require_actual_comparable_intervals(estimate, scale, high, expected):
    selected = {"role": "primary", "branch_id": "main", "scale": "difference", "passed": True,
                "output": {"estimate": 0.4, "ci_low": 0.1, "ci_high": 0.8, "n_total": 100}}
    other = {"role": "sensitivity", "branch_id": "sens", "scale": scale, "passed": True,
             "output": {"estimate": estimate, "ci_low": -0.3, "ci_high": high, "n_total": 100}}
    for branch in (selected, other):
        branch["metadata"] = dict(measure="MD", population="adults", outcome="BP", contrast="A vs B",
                                  reference="B", time_window="baseline", unit="mmHg", adjustment="none")
    summary = {"selected_branch_id": "main", "decision": "proceed", "branches_passed": 2, "branches_total": 2,
               "branches": [selected, other], "sensitivity_comparisons": [{"ci_overlaps_primary": True, "status": "ok"}]}
    if high is None or scale == "ratio":
        assert branch_explorer.compare_sensitivity(selected, other)["ci_overlaps_primary"] is None
    _, drafts = autopilot._build_bound_packet_from_branch(summary, summary_sha256="a" * 64)
    assert expected in drafts["results.md"] and expected in drafts["speech.md"]


def example_study(tmp_path: Path) -> Path:
    """Reproduce the writing demonstration without touching study inputs or copying participant files."""
    source = core.study_path("survey_missingness")
    study = tmp_path / source.name
    historical = core.json_read(source / "manuscript/export_manifest.json")
    run = "runs/20261007T195925714640_analyze_public/"
    safe_inputs = {"literature/combined_records.json", "workflow/deliverables/literature_audit.md",
                   *(run + name for name in ("manifest.json", "analysis_results.json", "config_snapshot.json", "nhanes_audit.json"))}
    inputs = [item for item in historical["inputs"] if item["path"] in safe_inputs]
    assert len(inputs) == len(safe_inputs)
    for item in inputs:
        target = study / item["path"]
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source / item["path"], target)
        assert core.digest(target) == item["sha256"]
    numbers = [row for row in historical["numbers"] if row["path"] in safe_inputs]
    for key, pointer, value, spec in (("age", "/nhanes/adult_min_age", 20, ".0f"),
                                       ("imputations", "/nhanes/imputations", 20, ".0f"),
                                       ("confidence", "/confidence", 0.95, ".0%")):
        numbers.append({"id": key, "path": run + "config_snapshot.json", "pointer": pointer,
                        "expected": value, "format": spec})
    cite = "STATCAN_Reiter2006"
    catalog = {"study_id": source.name, "schema_version": 1, "evidence_class": "DEMONSTRATION",
               "inputs": inputs, "numbers": numbers, "citations": [cite],
               "citation_evidence": {cite: historical["citation_evidence"][cite]}}
    core.json_write(study / "manuscript/bindings.json", catalog)
    shutil.copyfile(core.ROOT / "templates/manuscript_example.md", study / "manuscript/paper.md")
    return study


def test_existing_survey_example_in_local_sandbox(tmp_path, monkeypatch, capsys):
    if not (core.study_path("survey_missingness") / "manuscript/export_manifest.json").exists():
        pytest.skip("Requires the preserved survey_missingness demonstration")
    study = example_study(tmp_path)
    monkeypatch.setattr(core, "STUDIES", tmp_path)
    assert manuscript.main(["prepare", study.name, "--design", "survey", "--bindings", "manuscript/bindings.json",
                            "--primary", "nhanes_mi_design_estimate", "nhanes_mi_design_lower", "nhanes_mi_design_upper",
                            "--write"]) == 0
    assert "UNVERIFIED" in capsys.readouterr().out
    preview = (study / "workflow/manuscript/preview.md").read_text(encoding="utf8")
    assert "0.414 mmHg per kg/m² (95% confidence interval 0.307 to 0.521)" in preview
    assert "5315" in preview and "5263" in preview
    trace = core.json_read(study / "workflow/manuscript/trace.json")
    assert "0.414" in trace["read_across"][1]["text"] and trace["read_across"][1]["label"] == "主结果段"
    assert "{{" not in preview
