"""Offline execution-boundary tests for the project's pinned GitHub adapters."""
import copy
import subprocess
import sys

import pytest

from epistat import core, exports, github_tools as tools


@pytest.fixture
def pinned_tree(tmp_path, monkeypatch):
    """Only synthetic files in tmp_path are executable trust inputs."""
    root = tmp_path / "project"
    directory = root / "third_party/research-skills/fixture"
    relative = "skills/example/scripts/main.py"
    files = {
        relative: b"print('local main')\n",
        "skills/example/scripts/helper.py": b"def helper(): return 1\n",
        "skills/example/assets/template.json": b'{"template": "original"}\n',
    }
    for name, content in files.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    commit = "a" * 40
    core.json_write(root / "config/research_skills.json", {"sources": [
        {"id": "fixture", "directory": directory.relative_to(root).as_posix(), "commit": commit}
    ]})
    receipt = root / "third_party/research-skills/fixture.receipt.json"
    core.json_write(receipt, {"commit": commit, "files": {
        name: core.digest(directory / name) for name in files
    }})
    monkeypatch.setattr(core, "ROOT", root)
    return root, directory, relative, receipt


def test_pinned_script_accepts_original_commit_and_all_local_helpers(pinned_tree):
    _, directory, relative, _ = pinned_tree
    assert tools.pinned_script("fixture", relative) == directory / relative


@pytest.mark.parametrize("changed", ["main", "helper", "asset", "commit", "missing_hash"])
def test_pinned_execution_rejects_tampered_script_helper_asset_or_pin(pinned_tree, changed):
    _, directory, relative, receipt = pinned_tree
    if changed in {"main", "helper", "asset"}:
        name = {"main": relative, "helper": "skills/example/scripts/helper.py",
                "asset": "skills/example/assets/template.json"}[changed]
        (directory / name).write_bytes(b"changed after download\n")
    else:
        record = core.json_read(receipt)
        if changed == "commit":
            record["commit"] = "b" * 40
        else:
            record["files"].pop(relative)
        core.json_write(receipt, record)
    with pytest.raises(ValueError, match="mismatch"):
        tools.pinned_script("fixture", relative)


def test_pinned_script_rejects_escape_even_when_file_exists(pinned_tree):
    root, _, _, _ = pinned_tree
    (root / "outside.py").write_text("print('outside')", encoding="utf-8")
    with pytest.raises(ValueError, match="path or pin"):
        tools.pinned_script("fixture", "../../../outside.py")


@pytest.fixture
def study(tmp_path):
    directory = tmp_path / "study"
    directory.mkdir()
    raw = directory / "data/raw/original.csv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"id,value\n1,7\n")
    return directory


def test_local_input_resolves_original_without_writing(study):
    source = study / "data/raw/original.csv"
    before = source.read_bytes()
    assert tools.local_input(study, "data/raw/original.csv") == source
    assert source.read_bytes() == before


@pytest.mark.parametrize("relative", ["../outside.csv", "data/raw/missing.csv", "data/raw", None])
def test_local_input_rejects_missing_directory_or_escape(study, relative):
    (study.parent / "outside.csv").write_text("outside", encoding="utf-8")
    with pytest.raises(ValueError):
        tools.local_input(study, relative)


def test_local_input_rejects_absolute_even_inside_study(study):
    with pytest.raises(ValueError, match="study-relative"):
        tools.local_input(study, str(study / "data/raw/original.csv"))


@pytest.mark.parametrize("relative", ["../outside", ".", "data/raw/new", "runs/new",
                                     "workflow/tasks/new", "workflow/tasks"])
def test_output_cannot_target_originals_task_attempts_or_escape(study, relative):
    before = (study / "data/raw/original.csv").read_bytes()
    with pytest.raises(ValueError):
        tools.fresh_output(study, relative)
    assert (study / "data/raw/original.csv").read_bytes() == before


@pytest.mark.parametrize("relative", ["reports/pilot", "workflow/pilots/pilot", "exports/pilot"])
def test_output_is_new_derived_directory_and_cannot_overwrite(study, relative):
    output = tools.fresh_output(study, relative)
    sentinel = output / "existing.txt"
    sentinel.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        tools.fresh_output(study, relative)
    assert sentinel.read_text(encoding="utf-8") == "keep"


def test_csl_conversion_preserves_authors_and_unknown_metadata_absence():
    source = {"title": "Original title", "authors": ["van der Waals, J D", "WHO Working Group", "李明"],
              "doi": "10.1000/example", "year": 2024, "fulltext_read": False, "claim_supported": False}
    original = copy.deepcopy(source)
    record = tools.csl_record(source, "source-1")
    assert record["author"] == [{"family": "van der Waals", "given": "J D"},
                                {"literal": "WHO Working Group"}, {"literal": "李明"}]
    assert record["DOI"] == "10.1000/example"
    assert record["issued"]["date-parts"] == [[2024]]
    assert "container-title" not in record and "volume" not in record
    assert "fulltext_read" not in record and "claim_supported" not in record
    assert source == original


@pytest.mark.parametrize("source_id", ["../outside", "x] [@extra", "bad\nnewline", "", "name;command"])
def test_csl_rejects_ids_that_can_escape_citation_syntax(source_id):
    with pytest.raises(ValueError, match="citation ID"):
        tools.csl_record({"title": "fixture", "authors": []}, source_id)


@pytest.fixture
def bibliography_fixture(tmp_path, monkeypatch):
    root = tmp_path / "project"
    study = root / "studies/example"
    bibliography = study / "literature/combined_records.json"
    core.json_write(bibliography, [{"source_id": "one", "title": "Known metadata",
                                  "authors": ["Doe, J", "Public Health Study Group"],
                                  "year": 2024, "fulltext_read": False, "claim_supported": False}])
    manifest = {"schema_version": 1, "study_id": "example", "title": "Reviewed fixture",
                "evidence_class": "DEMONSTRATION", "inputs": [
                    {"path": "literature/combined_records.json", "sha256": core.digest(bibliography)}],
                "citations": ["one"], "numbers": [],
                "document": {"sections": [{"heading": "Background", "paragraphs": ["Metadata {{cite:one}}."]}]},
                "slides": []}
    manifest["review"] = {"status": "accepted", "reviewer": "independent fixture reviewer",
                          "context": "independent", "content_sha256": exports.content_sha256(manifest)}
    source = study / "manuscript/export_manifest.json"
    core.json_write(source, manifest)
    exe = root / ".tools/pandoc/pandoc.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"placeholder executable, never invoked")
    csl = root / "third_party/research-tools/csl/nlm.csl"
    csl.parent.mkdir(parents=True)
    csl.write_bytes(b"placeholder style, never parsed by Pandoc")
    core.json_write(root / "config/research_tools.json", {
        "pandoc": {"executable": exe.relative_to(root).as_posix(), "files": {"pandoc.exe": core.digest(exe)}},
        "csl": {"directory": csl.parent.relative_to(root).as_posix(), "styles": {"vancouver": "nlm.csl"},
                "files": {"nlm.csl": {"sha256": core.digest(csl)}}}})
    calls = []
    def fake_run(arguments, output):
        calls.append([str(value) for value in arguments])
        (output / "references.md").write_text("Rendered fixture references", encoding="utf-8")
    monkeypatch.setattr(core, "ROOT", root)
    monkeypatch.setattr(tools, "run_local", fake_run)
    return study, source, bibliography, exe, csl, calls


def test_bibliography_uses_real_review_gate_preserves_evidence_and_sources(bibliography_fixture):
    study, source, bibliography, _, _, calls = bibliography_fixture
    original_manifest, original_bib = source.read_bytes(), bibliography.read_bytes()
    output = tools.bibliography(study, "manuscript/export_manifest.json", "exports/reference-pilot", "vancouver")
    assert len(calls) == 1 and "--citeproc" in calls[0]
    provenance = core.json_read(output / "provenance.json")
    assert provenance["evidence_class"] == "DEMONSTRATION"
    assert provenance["citation_mapping"][0]["fulltext_read"] is False
    assert provenance["citation_mapping"][0]["claim_supported"] is False
    records = core.json_read(output / "references.csl.json")
    assert records[0]["author"][-1] == {"literal": "Public Health Study Group"}
    assert source.read_bytes() == original_manifest and bibliography.read_bytes() == original_bib


@pytest.mark.parametrize("invalid", ["unreviewed", "self_review", "changed_content", "changed_source"])
def test_bibliography_cannot_bypass_export_review_or_source_fingerprints(bibliography_fixture, invalid):
    study, source, bibliography, _, _, calls = bibliography_fixture
    manifest = core.json_read(source)
    if invalid == "unreviewed":
        manifest["review"]["status"] = "pending"
    elif invalid == "self_review":
        manifest["review"]["context"] = "self"
    elif invalid == "changed_content":
        manifest["title"] = "Changed after review"
    else:
        bibliography.write_text("[]", encoding="utf-8")
    core.json_write(source, manifest)
    with pytest.raises(ValueError):
        tools.bibliography(study, "manuscript/export_manifest.json", "exports/blocked", "vancouver")
    assert not calls and not (study / "exports/blocked").exists()


@pytest.mark.parametrize("changed", ["executable", "style"])
def test_bibliography_refuses_tampered_executable_or_style_before_invocation(bibliography_fixture, changed):
    study, _, _, exe, csl, calls = bibliography_fixture
    (exe if changed == "executable" else csl).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="checksum mismatch"):
        tools.bibliography(study, "manuscript/export_manifest.json", "exports/blocked", "vancouver")
    assert not calls and not (study / "exports/blocked").exists()


def test_bibliography_cannot_overwrite_existing_derived_artifact(bibliography_fixture):
    study, _, _, _, _, calls = bibliography_fixture
    output = tools.bibliography(study, "manuscript/export_manifest.json", "exports/pilot", "vancouver")
    original = (output / "references.md").read_bytes()
    with pytest.raises(FileExistsError):
        tools.bibliography(study, "manuscript/export_manifest.json", "exports/pilot", "vancouver")
    assert len(calls) == 1 and (output / "references.md").read_bytes() == original


@pytest.fixture
def notebook_fixture(tmp_path, monkeypatch):
    root = tmp_path / "project"
    study = root / "studies/example"
    run = study / "runs/demo_run"
    source = run / "report/replicate_results.csv"
    source.parent.mkdir(parents=True)
    source.write_text("scenario,replicate,method,status,df,sample_seed\nMAR,1,design,ok,12,101\n", encoding="utf-8")
    core.json_write(run / "manifest.json", {"status": "complete", "signature": {"profile": "demo"}})
    (root / "pyproject.toml").write_text("# fixture root", encoding="utf-8")
    helper = root / "new_notebook.py"
    helper.write_text("# not executed in tests", encoding="utf-8")
    monkeypatch.setattr(core, "ROOT", root)
    monkeypatch.chdir(root)
    monkeypatch.setattr(tools, "pinned_script", lambda *args: helper)
    calls = []
    def fake_run(arguments, output):
        calls.append([str(value) for value in arguments])
        core.json_write(output / "run_audit.ipynb", {"nbformat": 4, "nbformat_minor": 5, "metadata": {}, "cells": []})
    monkeypatch.setattr(tools, "run_local", fake_run)
    return study, run, source, calls


@pytest.mark.parametrize("profile", ["demo", "smoke"])
def test_notebook_runs_generated_checks_and_keeps_demo_classification(notebook_fixture, profile):
    study, run, source, calls = notebook_fixture
    core.json_write(run / "manifest.json", {"status": "complete", "signature": {"profile": profile}})
    original = source.read_bytes()
    output = tools.notebook(study, "demo_run", "workflow/pilots/notebook")
    document = core.json_read(output / "run_audit.ipynb")
    assert len(calls) == 1
    assert document["metadata"]["epistat"]["evidence_class"] == "DEMONSTRATION"
    assert "Jupyter kernel/UI not exercised" in document["metadata"]["epistat"]["execution"]
    code_cells = [cell for cell in document["cells"] if cell["cell_type"] == "code"]
    assert [cell["execution_count"] for cell in code_cells] == [1, 2, 3]
    provenance = core.json_read(output / "provenance.json")
    assert provenance["summary"] == {"records": 1, "statuses": {"ok": 1},
                                      "scenario_repetitions": 1, "population_sample_seeds": 1}
    assert provenance["input_sha256"] == core.digest(source)
    assert source.read_bytes() == original


@pytest.mark.parametrize("status,profile", [("complete", "formal"), ("failed", "demo"),
                                            ("running", "smoke"), ("complete", "unknown")])
def test_notebook_refuses_formal_unfinished_or_unrecognized_runs(notebook_fixture, status, profile):
    study, run, _, calls = notebook_fixture
    core.json_write(run / "manifest.json", {"status": status, "signature": {"profile": profile}})
    with pytest.raises(ValueError):
        tools.notebook(study, "demo_run", "workflow/pilots/blocked")
    assert not calls and not (study / "workflow/pilots/blocked").exists()


@pytest.mark.parametrize("run_id", ["../outside", "x/y", "", "x;cmd"])
def test_notebook_rejects_run_id_escape_before_reading(notebook_fixture, run_id):
    study, _, _, calls = notebook_fixture
    with pytest.raises(ValueError, match="run ID"):
        tools.notebook(study, run_id, "workflow/pilots/blocked")
    assert not calls


@pytest.mark.parametrize("defect", ["duplicate", "nan_df", "infinite_df", "zero_df"])
def test_notebook_detects_duplicate_results_or_invalid_inference_df(notebook_fixture, defect):
    study, _, source, _ = notebook_fixture
    if defect == "duplicate":
        source.write_text(source.read_text(encoding="utf-8") + "MAR,1,design,ok,12,101\n", encoding="utf-8")
    else:
        value = {"nan_df": "nan", "infinite_df": "inf", "zero_df": "0"}[defect]
        source.write_text("scenario,replicate,method,status,df,sample_seed\n" + f"MAR,1,design,ok,{value},101\n", encoding="utf-8")
    with pytest.raises(AssertionError):
        tools.notebook(study, "demo_run", "workflow/pilots/failed-check")
    assert not (study / "workflow/pilots/failed-check/provenance.json").exists()


def test_failed_tool_return_retains_logs_and_does_not_report_completion(tmp_path, monkeypatch):
    result = subprocess.CompletedProcess(["fake-local-tool"], 7, "partial output", "local failure")
    monkeypatch.setattr(tools.subprocess, "run", lambda *args, **kwargs: result)
    with pytest.raises(RuntimeError, match="Local tool failed"):
        tools.run_local(["fake-local-tool", "input.csv"], tmp_path)
    assert (tmp_path / "stdout.txt").read_text(encoding="utf-8") == "partial output"
    assert (tmp_path / "stderr.txt").read_text(encoding="utf-8") == "local failure"
    failure = core.json_read(tmp_path / "failure.json")
    assert failure["status"] == "failed" and failure["returncode"] == 7
    assert not (tmp_path / "provenance.json").exists()


def test_local_subprocess_import_does_not_mutate_pinned_source_tree(tmp_path, monkeypatch):
    source_tree = tmp_path / "pinned-source"
    source_tree.mkdir()
    helper = source_tree / "helper.py"
    helper.write_text("VALUE = 42\n", encoding="utf-8")
    script = source_tree / "main.py"
    script.write_text("import helper\nprint(helper.VALUE)\n", encoding="utf-8")
    output = tmp_path / "new-output"
    output.mkdir()
    before = {path.name: core.digest(path) for path in source_tree.iterdir()}
    monkeypatch.setattr(core, "ROOT", tmp_path)
    tools.run_local([sys.executable, script], output)
    assert (output / "stdout.txt").read_text(encoding="utf-8").strip() == "42"
    assert {path.name: core.digest(path) for path in source_tree.iterdir()} == before
    assert not list(source_tree.rglob("*.pyc"))
