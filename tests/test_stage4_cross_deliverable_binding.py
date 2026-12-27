"""Stage 4 regression tests: cross-deliverable evidence binding, single-P-value mutation sync, and alert scoring."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from epistat import core, exports, writing_render


def _setup_bound_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    studies_root = tmp_path / "studies"
    studies_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(core, "STUDIES", studies_root)
    study = core.new_general_study("obs_stage4", title="Cross-Deliverable Binding Fixture")

    result_path = study / "results" / "primary_model.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)
    core.json_write(result_path, {
        "effect_or": 1.42,
        "ci_low": 1.08,
        "ci_high": 1.87,
        "p_value": 0.0251,
        "denominator": 112,
    })
    bib_path = study / "literature" / "combined_records.json"
    core.json_write(bib_path, [{
        "source_id": "SRC001",
        "title": "Reproducible epidemiological evidence binding",
        "authors": ["Lumley T"],
        "year": 2020,
        "journal": "Journal of Statistical Software",
        "doi": "10.18637/jss.v009.i08",
    }])

    drafts = study / "drafts"
    drafts.mkdir(parents=True, exist_ok=True)
    (drafts / "results.md").write_text(
        "In the observed domain (n={{number:denom}}), the adjusted association was "
        "OR={{number:or_val}} (CI {{number:ci_lo}} to {{number:ci_hi}}, P={{number:p_val}}).\n",
        encoding="utf-8",
    )
    (drafts / "table.md").write_text(
        "| Metric | Value |\n|---|---|\n"
        "| Denominator | {{number:denom}} |\n"
        "| Adjusted OR | {{number:or_val}} |\n"
        "| Lower CI | {{number:ci_lo}} |\n"
        "| Upper CI | {{number:ci_hi}} |\n"
        "| P value | {{number:p_val}} |\n",
        encoding="utf-8",
    )
    (drafts / "speech.md").write_text(
        "Across n={{number:denom}} observed participants, the estimated association is "
        "{{number:or_val}} (CI {{number:ci_lo}}-{{number:ci_hi}}, P={{number:p_val}}); "
        "this cross-sectional association does not establish causality.\n",
        encoding="utf-8",
    )

    def build_manifest(p_expected: float) -> dict:
        return {
            "schema_version": 1,
            "study_id": "obs_stage4",
            "evidence_class": "DEMONSTRATION",
            "title": "Stage Four Bound Brief",
            "bibliography": "literature/combined_records.json",
            "citations": ["SRC001"],
            "inputs": [
                {"path": "results/primary_model.json", "sha256": core.digest(result_path)},
                {"path": "literature/combined_records.json", "sha256": core.digest(bib_path)},
            ],
            "numbers": [
                {"id": "denom", "path": "results/primary_model.json", "pointer": "/denominator", "expected": 112, "format": ".0f", "meaning": "Observed domain denominator"},
                {"id": "or_val", "path": "results/primary_model.json", "pointer": "/effect_or", "expected": 1.42, "format": ".2f", "meaning": "Adjusted odds ratio"},
                {"id": "ci_lo", "path": "results/primary_model.json", "pointer": "/ci_low", "expected": 1.08, "format": ".2f", "meaning": "Lower 95% confidence bound"},
                {"id": "ci_hi", "path": "results/primary_model.json", "pointer": "/ci_high", "expected": 1.87, "format": ".2f", "meaning": "Upper 95% confidence bound"},
                {"id": "p_val", "path": "results/primary_model.json", "pointer": "/p_value", "expected": p_expected, "format": ".4f", "meaning": "Two-sided P value"},
            ],
            "document": {
                "sections": [{
                    "heading": "Summary",
                    "paragraphs": ["Across n={{number:denom}}, OR {{number:or_val}} (CI {{number:ci_lo}}-{{number:ci_hi}}, P={{number:p_val}}) {{cite:SRC001}}."],
                }],
            },
            "slides": [
                {"title": f"Slide {i}", "paragraphs": ["n={{number:denom}}, OR {{number:or_val}} ({{number:ci_lo}}-{{number:ci_hi}}), P={{number:p_val}} {{cite:SRC001}}."]}
                for i in range(1, 9)
            ],
        }

    return study, result_path, drafts, build_manifest


def test_failed_claim_audit_reports_evidence_before_publishing(tmp_path, monkeypatch):
    study, _, drafts, build = _setup_bound_fixture(tmp_path, monkeypatch)
    manifest = study / "exports" / "manifest.json"
    core.json_write(manifest, build(0.0251))
    exports.record_independent_review(manifest, reviewer="blind-reviewer-alpha")
    ref = dict(n_design=150, n_domain=120, n_observed=112, n_missing=8,
               estimate=0.5, se=0.05, ci_low=0.39, ci_high=0.61, df=12)
    out = study / "published"
    with pytest.raises(ValueError, match=r"results.md.*50\.00%"):
        writing_render.render_from_manifest(study, manifest, drafts, out, writing_audit_ref=ref)
    assert not (out / "results.md").exists()


def test_single_pvalue_mutation_invalidates_review_and_synchronously_updates_all_five_deliverables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    study, result_path, drafts, build_manifest = _setup_bound_fixture(tmp_path, monkeypatch)
    manifest_path = study / "exports" / "manifest.json"
    out_dir = study / "published"

    # Initial reviewed render (P = 0.0251)
    manifest_v1 = build_manifest(0.0251)
    core.json_write(manifest_path, manifest_v1)
    review_v1 = exports.record_independent_review(manifest_path, reviewer="blind-reviewer-alpha")

    audit_v1 = writing_render.render_from_manifest(study, manifest_path, drafts, out_dir)
    assert audit_v1["numeric_binding"] == "passed"
    assert audit_v1["semantic_review"] == "not_assessed_requires_independent_reviewer"
    for fname in ("results.md", "table.md", "speech.md"):
        assert "0.0251" in (out_dir / fname).read_text(encoding="utf-8")
    assert "0.0251" in writing_render.read_ooxml_text(out_dir / "brief.docx")
    assert "0.0251" in writing_render.read_ooxml_text(out_dir / "slides.pptx")

    # Mutate ONLY p_value in source JSON (0.0251 -> 0.0418)
    data = core.json_read(result_path)
    data["p_value"] = 0.0418
    core.json_write(result_path, data)

    # 1. Stale input hash MUST immediately fail render!
    with pytest.raises(ValueError, match="SHA-256 changed"):
        writing_render.render_from_manifest(study, manifest_path, drafts, out_dir)

    # 2. Updating input hash + expected value WITHOUT fresh independent review MUST still fail!
    manifest_stale_review = build_manifest(0.0418)
    manifest_stale_review["review"] = review_v1  # old content_sha256!
    core.json_write(manifest_path, manifest_stale_review)
    with pytest.raises(ValueError, match="independent content review"):
        writing_render.render_from_manifest(study, manifest_path, drafts, out_dir)

    # 3. Record fresh independent review -> re-render synchronously updates ALL 5 deliverables!
    manifest_v2 = build_manifest(0.0418)
    core.json_write(manifest_path, manifest_v2)
    exports.record_independent_review(manifest_path, reviewer="blind-reviewer-beta")

    audit_v2 = writing_render.render_from_manifest(study, manifest_path, drafts, out_dir)
    assert audit_v2["numeric_binding"] == "passed"
    for fname in ("results.md", "table.md", "speech.md"):
        text = (out_dir / fname).read_text(encoding="utf-8")
        assert "0.0418" in text
        assert "0.0251" not in text
    docx_text = writing_render.read_ooxml_text(out_dir / "brief.docx")
    pptx_text = writing_render.read_ooxml_text(out_dir / "slides.pptx")
    assert "0.0418" in docx_text and "0.0251" not in docx_text
    assert "0.0418" in pptx_text and "0.0251" not in pptx_text


def test_unbound_hardcoded_digit_blocked_with_exact_file_line_col(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    study, _, drafts, build_manifest = _setup_bound_fixture(tmp_path, monkeypatch)
    manifest_path = study / "exports" / "manifest.json"
    manifest = build_manifest(0.0251)
    core.json_write(manifest_path, manifest)
    exports.record_independent_review(manifest_path, reviewer="blind-reviewer-alpha")

    # Inject one hardcoded unbound digit into results.md on line 2
    bad_results = drafts / "results.md"
    bad_results.write_text(
        bad_results.read_text(encoding="utf-8") + "Hardcoded P=0.0251 leaked here.\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=r"results\.md:2:\d+: unbound digit 0"):
        writing_render.render_from_manifest(study, manifest_path, drafts, study / "published_bad")

    # CLI check subcommand exits nonzero and pinpoints line & column
    rc = writing_render.main(["check", "--draft", str(bad_results)])
    assert rc == 2


def test_case_rule_extra_alert_scoring_and_readonly_suyuan_jianfu_integrity() -> None:
    # Verify separate scoring of case-level alert, exact rule hits, missed rules, and extra alerts
    scored = writing_render.score_case_alerts(
        expected_rule_ids=["PC001", "PC002", "PC010"],
        predicted_rule_ids=["PC001", "PC002", "PC099"],
    )
    assert scored["case_level_match"] is True
    assert scored["rule_hits"] == ["PC001", "PC002"]
    assert scored["missed_rules"] == ["PC010"]
    assert scored["extra_alerts"] == ["PC099"]
    assert scored["extra_alert_count"] == 1

    # Read-only regression check on sealed studies/suyuan_jianfu (NEVER modifies any file there!)
    suyuan = core.ROOT / "studies" / "suyuan_jianfu"
    manifest_file = suyuan / "PROJECT_MANIFEST_SHA256.json"
    case_file = suyuan / "results" / "case_single_condition_experiment.json"
    if manifest_file.is_file() and case_file.is_file():
        proj_manifest = core.json_read(manifest_file)
        assert proj_manifest["files"]["results/case_single_condition_experiment.json"]["sha256"] == core.digest(case_file)
        case_data = core.json_read(case_file)
        cond_a = case_data["conditions"]["A_original"]
        assert cond_a["n_cascade_alerts"] == 3
        # Single-date-change condition B reduces active cascade alerts consistently with documented explanation
        cond_keys = [k for k in case_data["conditions"] if k != "A_original"]
        assert len(cond_keys) >= 1
        assert any(case_data["conditions"][k]["n_cascade_alerts"] != cond_a["n_cascade_alerts"] for k in cond_keys)
