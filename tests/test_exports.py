import copy
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET
import zipfile

import pytest

from epistat import core, exports


@pytest.fixture
def exported_study(tmp_path):
    study = tmp_path / "example"
    bibliography = study / "literature/combined_records.json"
    bibliography.parent.mkdir(parents=True)
    bibliography.write_text(json.dumps([
        {"source_id": "one", "title": "Missing data methods", "authors": ["White, I"], "year": 2025,
         "journal": "A journal", "doi": "10.1/example", "pmid": "123", "metadata_verified": True,
         "fulltext_read": False, "claim_supported": False},
        {"source_id": "two", "title": "Sampling", "authors": ["Doe, J"], "year": 2024,
         "journal": "B journal", "doi": "10.1/second", "metadata_verified": True},
    ]), encoding="utf-8")
    run = study / "runs/demo_run"
    run.mkdir(parents=True)
    (run / "result.csv").write_text("scenario,method,coverage\nMAR_30,mi_design,0.94\nMAR_30,complete_case,0.88\n", encoding="utf-8")
    core.json_write(run / "audit.json", {"sample": {"adults": 5474}, "estimates": [0.94]})
    core.json_write(run / "manifest.json", {"run_id": "demo_run", "status": "complete", "signature": {"profile": "demo"}})
    inputs = [{"path": p.relative_to(study).as_posix(), "sha256": core.digest(p)}
              for p in (bibliography, run / "result.csv", run / "audit.json", run / "manifest.json")]
    manifest = {
        "schema_version": 1, "study_id": "example", "title": "Demonstration study",
        "evidence_class": "DEMONSTRATION", "inputs": inputs, "citations": ["one"],
        "numbers": [{"id": "coverage", "path": "runs/demo_run/result.csv", "selector": {"scenario": "MAR_30", "method": "mi_design"},
                     "field": "coverage", "expected": 0.94, "format": ".1%"}],
        "document": {"sections": [{"heading": "Methods", "paragraphs": ["Methods {{cite:one}}. Coverage {{number:coverage}}."]}]},
        "slides": [{"title": f"研究 {i}", "paragraphs": ["检查研究证据"], "citations": ["one"]} for i in range(8)],
    }
    seal(manifest)
    return study, manifest


def seal(manifest):
    manifest["review"] = {"status": "accepted", "reviewer": "Codex independent reviewer", "context": "independent",
                          "content_sha256": exports.content_sha256(manifest)}


def test_slide_evidence_uses_checked_state_and_retains_declared_scope(exported_study):
    study, manifest = exported_study
    binding = dict(path="literature/combined_records.json", location="p1", verification_status="claim_supported")
    manifest["citation_evidence"] = {"one": binding}
    seal(manifest)
    with pytest.raises(ValueError, match="citation support"):
        exports.validate_manifest(study, manifest, output_format="pptx")
    binding["verification_status"] = "abstract_checked"
    seal(manifest)
    content = exports.validate_manifest(study, manifest, output_format="pptx")
    locator = content["citation_mapping"][0]["source_evidence"]
    assert locator["verification_status"] == "metadata_only"
    assert locator["declared_verification_status"] == "abstract_checked"
    assert binding["verification_status"] == "abstract_checked"


def test_resolves_source_bound_numbers_without_upgrading_evidence(exported_study):
    study, manifest = exported_study
    answer = exports.validate_manifest(study, manifest)
    assert answer["document"]["sections"][0]["paragraphs"][0] == "Methods [1]. Coverage 94.0%."
    assert answer["citation_mapping"][0]["fulltext_read"] is False
    assert answer["citation_mapping"][0]["claim_supported"] is False
    assert len(answer["full_records"]) == 2
    assert len(answer["cited_records"]) == 1


def test_task_review_decision_is_compatible_with_manifest_review(exported_study):
    study, manifest = exported_study
    manifest["review"].pop("status")
    manifest["review"]["decision"] = "accept"
    assert exports.validate_manifest(study, manifest)["numbers"][0]["value"] == 0.94


@pytest.mark.parametrize("status,decision", [("pending", "accept"), ("accepted", "revise"),
                                             (None, "revise"), (None, "reject")])
def test_unaccepted_or_conflicting_review_records_are_rejected(exported_study, status, decision):
    study, manifest = exported_study
    if status is None:
        manifest["review"].pop("status")
    else:
        manifest["review"]["status"] = status
    manifest["review"]["decision"] = decision
    with pytest.raises(ValueError, match="independent content review"):
        exports.validate_manifest(study, manifest)


@pytest.mark.parametrize("mutation", ["text", "review", "input"])
def test_stale_review_or_input_is_rejected(exported_study, mutation):
    study, manifest = exported_study
    if mutation == "text":
        manifest["title"] = "Changed"
    elif mutation == "review":
        manifest["review"]["context"] = "self"
    else:
        (study / "runs/demo_run/result.csv").write_text("changed")
    with pytest.raises(ValueError):
        exports.validate_manifest(study, manifest)


def test_numeric_selector_is_unique_and_expected_value_checked(exported_study):
    study, manifest = exported_study
    manifest["numbers"][0]["selector"] = {"scenario": "MAR_30"}
    seal(manifest)
    with pytest.raises(ValueError, match="exactly one"):
        exports.validate_manifest(study, manifest)
    manifest["numbers"][0]["selector"] = {"where": {"scenario": "MAR_30", "method": "mi_design"}}
    manifest["numbers"][0]["expected"] = 0.95
    seal(manifest)
    with pytest.raises(ValueError, match="differs"):
        exports.validate_manifest(study, manifest)


def test_json_pointer_and_list_numeric_binding(exported_study):
    study, manifest = exported_study
    manifest["numbers"][0] = {"id": "coverage", "path": "runs/demo_run/audit.json", "pointer": "/estimates/0", "expected": 0.94, "format": ".3f"}
    seal(manifest)
    assert exports.validate_manifest(study, manifest)["numbers"][0]["displayed"] == "0.940"


@pytest.mark.parametrize("change", ["run_status", "run_missing", "source_missing", "unused_number", "citations_order", "table", "slide_count", "path_escape"])
def test_manifest_contract_failures(exported_study, change):
    study, manifest = exported_study
    if change == "run_status":
        core.json_write(study / "runs/demo_run/manifest.json", {"status": "failed"})
        manifest["inputs"][-1]["sha256"] = core.digest(study / "runs/demo_run/manifest.json")
    elif change == "run_missing":
        manifest["inputs"].pop()
    elif change == "source_missing":
        manifest["citations"] = ["absent"]
    elif change == "unused_number":
        manifest["document"]["sections"][0]["paragraphs"] = ["Methods {{cite:one}}."]
    elif change == "citations_order":
        manifest["citations"] = ["two", "one"]
        manifest["document"]["sections"][0]["paragraphs"] += ["{{cite:two}}"]
    elif change == "table":
        manifest["slides"][0]["table"] = {"columns": ["A", "B"], "rows": [["short"]]}
    elif change == "slide_count":
        manifest["slides"].pop()
    else:
        manifest["inputs"][0]["path"] = "../../secret.json"
    seal(manifest)
    with pytest.raises(ValueError):
        exports.validate_manifest(study, manifest)


def test_cited_and_full_ris_libraries_are_separate_and_reproducible(exported_study):
    study, manifest = exported_study
    source = study / "content.json"
    core.json_write(source, manifest)
    first = exports.export_study(study, source, "ris")
    second = exports.export_study(study, source, "ris")
    assert first["status"] == "accepted"
    assert first["path"] != second["path"]
    assert first["outputs"] == second["outputs"]
    cited = (Path(first["path"]) / "output/cited_references.ris").read_text()
    full = (Path(first["path"]) / "output/study_references.ris").read_text()
    assert cited.count("TY  -") == 1
    assert full.count("TY  -") == 2
    assert "AN  - 123" in cited


def test_generation_and_rendering_do_not_imply_visual_acceptance(exported_study, monkeypatch):
    study, manifest = exported_study
    source = study / "content.json"
    core.json_write(source, manifest)
    monkeypatch.setattr(exports, "_runtime", lambda *args: {"bundle_version": "fake", "render_docx": str(study / "render_docx.py"), "python": "fake", "node": "fake", "soffice": None})
    monkeypatch.setattr(exports, "_marker", lambda *args: {"returncode": 0})
    def fake_run(command, *args, **kwargs):
        Path(command[-1]).write_bytes(b"docx")
        return {"returncode": 0}
    monkeypatch.setattr(exports, "_run", fake_run)
    answer = exports.export_study(study, source, "docx")
    assert answer["status"] == "generated_unverified"
    assert answer["checks"]["visual_review"] == "pending"
    assert "output/research_report.docx" in answer["outputs"]
    assert answer["issues"][0]["format"] == "docx"


def test_visual_review_binds_every_page_and_current_artifacts(exported_study):
    study, manifest = exported_study
    folder = study / "exports/example"
    folder.mkdir(parents=True)
    core.json_write(folder / "input_manifest.json", manifest)
    page = folder / "qa/docx/page-1.png"
    page.parent.mkdir(parents=True)
    page.write_bytes(b"image")
    output = folder / "output/research_report.docx"
    output.parent.mkdir()
    output.write_bytes(b"document")
    record = {"format": "docx", "status": "generated_unverified", "content_sha256": exports.content_sha256(manifest),
              "inputs": {i["path"]: i["sha256"] for i in manifest["inputs"]},
              "outputs": {"output/research_report.docx": core.digest(output)},
              "pages": {"docx": {"qa/docx/page-1.png": core.digest(page)}}, "checks": {}, "issues": []}
    core.json_write(folder / "export_record.json", record)
    with pytest.raises(ValueError, match="every"):
        exports.register_visual_review(folder, "Reviewer", {})
    answer = exports.register_visual_review(folder, "Reviewer", record["pages"]["docx"])
    assert answer["status"] == "accepted"
    output.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        exports.register_visual_review(folder, "Reviewer", record["pages"]["docx"])


def test_visual_findings_keep_export_unverified(exported_study):
    study, manifest = exported_study
    folder = study / "exports/example"
    folder.mkdir(parents=True)
    core.json_write(folder / "input_manifest.json", manifest)
    page = folder / "page-1.png"
    page.write_bytes(b"page")
    record = {"format": "docx", "content_sha256": exports.content_sha256(manifest),
              "inputs": {item["path"]: item["sha256"] for item in manifest["inputs"]}, "outputs": {},
              "pages": {"docx": {"page-1.png": core.digest(page)}}, "checks": {}, "issues": []}
    core.json_write(folder / "export_record.json", record)
    answer = exports.register_visual_review(folder, "Reviewer", record["pages"]["docx"], issues=["Clipped table"])
    assert answer["status"] == "generated_unverified"
    assert answer["checks"]["visual_review"] == "needs_revision"


def test_native_word_table_geometry_and_editable_structure(tmp_path):
    runtime_file = core.ROOT / "config/tool_runtime.json"
    if not runtime_file.is_file():
        pytest.skip("Native Codex document runtime is not configured")
    runtime = core.json_read(runtime_file)
    if not Path(runtime.get("python", "missing")).is_file():
        pytest.skip("Native Codex document runtime is unavailable")
    content = {"title": "Controlled table fixture", "evidence_class": "DEMONSTRATION", "references": [],
               "document": {"sections": [{"heading": "Results", "tables": [{"caption": "Fixture values",
                             "columns": ["Method", "Coverage"], "column_widths_inches": [4, 2.5],
                             "rows": [["Complete case", "0.940"], ["Multiple imputation", "0.950"]]}]}]}}
    source, output = tmp_path / "content.json", tmp_path / "fixture.docx"
    core.json_write(source, content)
    exports._marker(runtime, Path(runtime["render_docx"]).parent, "docx")
    subprocess.run([runtime["python"], str(core.ROOT / "scripts/export_documents.py"), str(source), str(output)], check=True)
    with zipfile.ZipFile(output) as archive:
        xml = ET.fromstring(archive.read("word/document.xml"))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    key = "{" + ns["w"] + "}"
    page = xml.find(".//w:pgSz", ns)
    assert (page.get(key + "w"), page.get(key + "h")) == ("12240", "15840")
    table = xml.find(".//w:tbl", ns)
    assert [item.get(key + "w") for item in table.findall("w:tblGrid/w:gridCol", ns)] == ["5760", "3600"]
    for row in table.findall("w:tr", ns):
        for index, cell in enumerate(row.findall("w:tc", ns)):
            assert cell.find("w:tcPr/w:tcW", ns).get(key + "w") == ["5760", "3600"][index]
            assert cell.find("w:tcPr/w:vAlign", ns).get(key + "val") == "center"
            borders = cell.findall("w:tcPr/w:tcBorders/*", ns)
            assert len(borders) == 4
            assert all(border.get(key + "color") == "D9D9D9" for border in borders)
            assert cell.find("w:tcPr/w:tcMar/w:left", ns).get(key + "w") == "120"
    header = table.find("w:tr/w:tc/w:tcPr/w:shd", ns)
    assert header.get(key + "fill") == "D9EAF7"
    assert table.findall("w:tr", ns)[1].findall("w:tc", ns)[1].find("w:p/w:pPr/w:jc", ns).get(key + "val") == "center"


def test_native_word_section_breaks_and_narrow_header_regression(tmp_path):
    """Prevent the default title rule and the observed blank table-tail page."""
    runtime_file = core.ROOT / "config/tool_runtime.json"
    if not runtime_file.is_file():
        pytest.skip("Native Codex document runtime is not configured")
    runtime = core.json_read(runtime_file)
    if not Path(runtime.get("python", "missing")).is_file():
        pytest.skip("Native Codex document runtime is unavailable")
    content = {"title": "Complex sampling report", "evidence_class": "DEMONSTRATION", "references": [],
               "document": {"sections": [
                   {"heading": "Results", "tables": [{"caption": "Coverage",
                    "columns": ["Mechanism", "Method", "Bias", "Coverage", "MCSE", "Failures"],
                    "column_widths_inches": [0.7, 1.75, 0.8, 0.9, 0.75, 0.8],
                    "rows": [["MCAR", "Complete reference", "0.0054", "93.0%", "0.026", "0.0%"]]}]},
                   {"heading": "Interpretation", "page_break": True, "paragraphs": ["Demonstration only."]}
               ]}}
    source, output = tmp_path / "content.json", tmp_path / "fixture.docx"
    core.json_write(source, content)
    exports._marker(runtime, Path(runtime["render_docx"]).parent, "docx")
    subprocess.run([runtime["python"], str(core.ROOT / "scripts/export_documents.py"), str(source), str(output)], check=True)
    with zipfile.ZipFile(output) as archive:
        xml = ET.fromstring(archive.read("word/document.xml"))
        styles = ET.fromstring(archive.read("word/styles.xml"))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    key = "{" + ns["w"] + "}"
    assert styles.find("w:style[@w:styleId='Title']/w:pPr/w:pBdr", ns) is None
    assert not xml.findall(".//w:br[@w:type='page']", ns)
    interpretation = next(paragraph for paragraph in xml.findall("w:body/w:p", ns)
                          if "".join(paragraph.itertext()) == "Interpretation")
    assert interpretation.find("w:pPr/w:pageBreakBefore", ns) is not None
    grid = xml.findall(".//w:tblGrid/w:gridCol", ns)
    widths = [int(column.get(key + "w")) for column in grid]
    assert widths[0] == 1440
    assert widths[1] == 2520  # Preserve the already generous method column.
    assert sum(widths) <= 9360
    assert "Mechanism" in "".join(xml.itertext())


@pytest.mark.parametrize("sep", ["", ".", "e", "\u200b"])
def test_document_rejects_joined_bound_fields(exported_study, sep):
    study, manifest = exported_study
    section = manifest["document"]["sections"][0]
    section["paragraphs"] = ["{{cite:one}} {{number:coverage}}" + sep + "{{number:coverage}}"]
    seal(manifest)
    with pytest.raises(ValueError, match="joined numeric"):
        exports.validate_manifest(study, manifest)
