import csv
from pathlib import Path

import pytest

from epistat import core
from epistat.workflow import audit_claims, audit_raw, audit_runs, collect_status, write_snapshot


def run_fixture(study):
    run = study / "runs/demo_fixture"
    run.mkdir(parents=True)
    (run / "source_snapshot.zip").write_bytes(b"fixture archive")
    engine = Path(core.__file__).parent / "r/engine.R"
    (run / "engine_snapshot.R").write_bytes(engine.read_bytes())
    core.json_write(run / "manifest.json", {"run_id": run.name, "status": "complete", "signature": {
        "kind": "simulate", "profile": "demo", "code_sha256": "historical code"},
        "source_archive_sha256": core.digest(run / "source_snapshot.zip"), "engine_sha256": core.digest(engine)})
    (run / "report").mkdir()
    (run / "report/report.html").write_text("fixture", encoding="utf-8")
    (run / "report/result.csv").write_text("estimate\n1\n", encoding="utf-8")
    core.json_write(run / "report/artifact_manifest.json", {"source_run": run.name, "files": {
        "report.html": core.digest(run / "report/report.html"), "result.csv": core.digest(run / "report/result.csv")}})
    return run


def claim_file(study, rows):
    file = study / "manuscript/claim_evidence.csv"
    file.parent.mkdir(exist_ok=True)
    fields = ["claim_id", "claim", "run_id", "result_file", "source_id", "verification_status", "result_location"]
    with file.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader(); writer.writerows(rows)
    return file


def test_historical_run_retains_integrity_without_claiming_current_code(tmp_path):
    run_fixture(tmp_path)
    records, issues = audit_runs(tmp_path)
    assert not issues
    assert records[0]["report_integrity"] == "pass"
    assert records[0]["code_matches_current"] is False
    assert records[0]["engine_matches_current"] is True
    assert records[0]["evidence_class"] == "DEMONSTRATION"


@pytest.mark.parametrize("target", ["source_snapshot.zip", "engine_snapshot.R", "report/result.csv"])
def test_run_tampering_is_an_integrity_failure(tmp_path, target):
    run = run_fixture(tmp_path)
    (run / target).write_bytes(b"tampered")
    _, issues = audit_runs(tmp_path)
    assert issues
    assert any(target in issue["artifact"] for issue in issues)


def test_malformed_run_is_reported_not_silently_dropped(tmp_path):
    folder = tmp_path / "runs/broken"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text("{", encoding="utf-8")
    records, issues = audit_runs(tmp_path)
    assert records == []
    assert issues[0]["code"] == "invalid_run"


def test_claim_pointer_does_not_certify_numeric_or_semantic_content(tmp_path):
    run = run_fixture(tmp_path)
    # The incorrect prose is deliberate: pointer existence cannot verify its number.
    claim_file(tmp_path, [{"claim_id": "D1", "claim": "Estimate=999", "run_id": run.name,
        "result_file": "../runs/demo_fixture/report/result.csv", "result_location": "estimate row 1",
        "verification_status": "claimed_verified"}])
    runs, _ = audit_runs(tmp_path)
    claims, issues = audit_claims(tmp_path, {}, runs)
    assert not issues
    assert claims[0]["pointer_check"] == "pass"
    assert claims[0]["semantic_verification"] == "not_automatically_checked"
    assert claims[0]["verification_status"] == "claimed_verified"


@pytest.mark.parametrize("change", ["escape", "wrong_run", "missing_file", "missing_location"])
def test_broken_claim_provenance_is_refused(tmp_path, change):
    run = run_fixture(tmp_path)
    row = {"claim_id": "D1", "run_id": run.name,
           "result_file": "../runs/demo_fixture/report/result.csv", "result_location": "row 1"}
    if change == "escape": row["result_file"] = "../../outside.csv"
    if change == "wrong_run": row["run_id"] = "absent"
    if change == "missing_file": row["result_file"] += ".absent"
    if change == "missing_location": row["result_location"] = ""
    claim_file(tmp_path, [row])
    runs, _ = audit_runs(tmp_path)
    _, issues = audit_claims(tmp_path, {}, runs)
    assert issues[0]["code"] == "claim_pointer"


def test_raw_audit_never_repairs_or_overwrites_changed_bytes(tmp_path):
    raw = tmp_path / "data/raw"
    raw.mkdir(parents=True)
    (raw / "DEMO_I.xpt").write_bytes(b"original")
    core.json_write(raw / "download_manifest.json", {"files": {"DEMO_I": {
        "url": "https://example.test/data", "documentation": "https://example.test/dictionary",
        "downloaded_at": "2026-10-07T12:00:00+08:00", "format": "SAS XPORT", "sha256": "mismatching"}}})
    result, issues = audit_raw(tmp_path)
    assert result["status"] == "fail" and issues
    assert (raw / "DEMO_I.xpt").read_bytes() == b"original"


def test_snapshot_is_versioned_and_no_scientific_stage_is_autoapproved(tmp_path):
    config = core.default_config("example")
    first = write_snapshot(tmp_path, config)
    before = (first / "status.json").read_bytes()
    second = write_snapshot(tmp_path, config)
    assert first != second
    assert (first / "status.json").read_bytes() == before
    state = core.json_read(second / "status.json")
    assert state["machine_audit"] == "pass"
    assert state["scientific_approval"] == "not_automatically_determined"
    assert state["material_passport"]["verification_status"] == "UNVERIFIED"
    assert not any(s["status"] == "approved" for s in state["stages"])
    assert core.json_read(tmp_path / "workflow/latest.json")["status_sha256"] == core.digest(second / "status.json")


def test_dashboard_escapes_untrusted_claim_text(tmp_path):
    run = run_fixture(tmp_path)
    # An adversarial name from a JSON manifest is data, never HTML markup.
    core.json_write(run / "report/artifact_manifest.json", {"source_run": run.name,
        "files": {"<img onerror=alert(1)>.csv": "absent"}})
    snapshot = write_snapshot(tmp_path, core.default_config("example"))
    page = (snapshot / "dashboard.html").read_text(encoding="utf-8")
    assert "<img onerror" not in page
    assert "&lt;img onerror" in page


def test_formal_guard_runs_before_r_or_creation_of_run_directory(tmp_path, monkeypatch):
    def must_not_launch(config):
        raise AssertionError("R dependencies must not be inspected before rejected formal review")
    monkeypatch.setattr(core, "r_info", must_not_launch)
    with pytest.raises(ValueError):
        core.create_run(tmp_path, core.default_config("example"), "simulate", "formal")
    assert not (tmp_path / "runs").exists()


@pytest.mark.parametrize("artifact,content", [
    ("literature/records.json", "{"),
    ("literature/records.json", '[{"source_id":"S1","local_claims":null}]'),
    ("data/raw/download_manifest.json", "{"),
    ("data/raw/download_manifest.json", '{"files":[]}'),
])
def test_broken_materials_still_produce_a_failed_audit_snapshot(tmp_path, artifact, content):
    path = tmp_path / artifact
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    snapshot = write_snapshot(tmp_path, core.default_config("example"))
    status = core.json_read(snapshot / "status.json")
    assert status["machine_audit"] == "fail"
    assert status["issues"]
    assert (snapshot / "dashboard.html").is_file()


def test_numeric_claim_cannot_point_at_another_existing_run(tmp_path):
    run = run_fixture(tmp_path)
    other = tmp_path / "runs/other_run"
    other.mkdir()
    (other / "result.csv").write_text("estimate\n999\n", encoding="utf-8")
    claim_file(tmp_path, [{"claim_id": "D1", "run_id": run.name,
        "result_file": "../runs/other_run/result.csv", "result_location": "row 1"}])
    runs, _ = audit_runs(tmp_path)
    _, issues = audit_claims(tmp_path, {}, runs)
    assert "result_belongs_to_a_different_run" in issues[0]["detail"]


def test_report_source_freshness_uses_actual_source_results(tmp_path):
    from epistat.reporting import report_run
    run = run_fixture(tmp_path)
    meta = core.json_read(run / "manifest.json")
    meta["signature"]["kind"] = "analyze"
    meta["signature"]["profile"] = None
    meta["created_at"] = core.now()
    core.json_write(run / "manifest.json", meta)
    result = {"records": [{"method": "complete_case", "status": "ok", "estimate": 1.0,
        "se": 0.1, "df": 12, "lower": 0.8, "upper": 1.2, "n": 100}]}
    core.json_write(run / "analysis_results.json", result)
    core.json_write(run / "nhanes_audit.json", {"adult_examined": 100, "adult_observed_bmi_sbp": 100, "analysis_domain_n": 100})
    meta.update(schema_version=2, execution_files=core._execution_files(run, "analyze"))
    core.json_write(run / "manifest.json", meta)
    report_run(run)
    records, issues = audit_runs(tmp_path)
    assert not issues and records[0]["source_freshness"] == "pass"
    # Generated report bytes are unchanged, but its underlying estimate changed.
    result["records"][0]["estimate"] = 999.0
    core.json_write(run / "analysis_results.json", result)
    records, issues = audit_runs(tmp_path)
    assert records[0]["report_integrity"] == "pass"
    assert records[0]["source_freshness"] == "fail"
    assert any(i["code"] == "report_source_changed" for i in issues)
    assert any(i["code"] == "execution_changed" for i in issues)
    with pytest.raises(ValueError, match="Execution outputs changed"):
        report_run(run)


def test_status_records_curated_evidence_and_manuscript_inputs(tmp_path):
    core.json_write(tmp_path / "protocol/evidence_sources.json", [{"source_id": "CURATED1"}])
    manuscript = tmp_path / "manuscript/discussion.md"
    manuscript.parent.mkdir()
    manuscript.write_text("Draft; not scientifically reviewed.", encoding="utf-8")
    status = collect_status(tmp_path, core.default_config("example"))
    assert status["inputs"]["study_files_sha256"]["protocol/evidence_sources.json"]
    assert status["inputs"]["study_files_sha256"]["manuscript/discussion.md"] == core.digest(manuscript)
    assert status["stages"][4]["status"] == "draft_present_review_needed"


def test_report_directory_symlink_cannot_write_outside_run(tmp_path):
    from epistat.reporting import report_run
    run = tmp_path / "run"
    outside = tmp_path / "outside"
    run.mkdir(); outside.mkdir()
    core.json_write(run / "manifest.json", {"signature": {"kind": "simulate"}})
    try:
        (run / "report").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks unavailable")
    with pytest.raises(ValueError, match="escapes"):
        report_run(run)
    assert not list(outside.iterdir())
