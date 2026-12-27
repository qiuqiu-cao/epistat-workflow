"""Offline checks for the Codex-led, selected research-source adaptation.

All mutation fixtures live below pytest's temporary directory. These tests
never invoke a vendored script, an external model, or a network client.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import stat
import sys
import zipfile

import pytest


@pytest.fixture
def curation_tools(monkeypatch):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    spec = importlib.util.spec_from_file_location("research_skills", scripts / "research_skills.py")
    assert spec is not None and spec.loader is not None
    tools = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "research_skills", tools)
    spec.loader.exec_module(tools)
    spec = importlib.util.spec_from_file_location("adapt_research_skills", scripts / "adapt_research_skills.py")
    assert spec is not None and spec.loader is not None
    adapter = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "adapt_research_skills", adapter)
    spec.loader.exec_module(adapter)

    def forbidden_network(*args, **kwargs):
        pytest.fail("Curation tests must not reach the network")
    monkeypatch.setattr(tools.urllib.request, "urlopen", forbidden_network)
    return adapter, tools


def digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def save_manifest(project: Path, manifest: dict) -> None:
    target = project / "config/research_skills.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def load_manifest(project: Path) -> dict:
    return json.loads((project / "config/research_skills.json").read_text(encoding="utf-8"))


def record_source(project: Path, source_id: str, payloads: dict[str, bytes], *,
                  directory: str | None = None, entries: list[str] | None = None,
                  retention: str = "curated", keep_globs: list[str] | None = None,
                  commit: str = "a" * 40) -> dict:
    """A tiny upstream source with a separate original archive and receipt."""
    relative = directory or "third_party/research-skills/" + source_id
    source_directory = project / relative
    for name, body in payloads.items():
        target = source_directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
    archive_directory = project / "third_party/research-skills/.archives"
    archive_directory.mkdir(parents=True, exist_ok=True)
    archive = archive_directory / f"{source_id}-{commit}.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        for name, body in payloads.items():
            zipped.writestr("upstream-" + commit + "/" + name, body)
    source = {"id": source_id, "repo": "fixtures/" + source_id, "commit": commit,
              "directory": relative, "entries": entries or [],
              "identity_status": "verified_original", "execution_mode": "passive_source",
              "archive_url": "https://fixtures.invalid/" + source_id + ".zip",
              "archive_sha256": digest(archive.read_bytes()), "license": "MIT",
              "retention": retention, "keep_globs": keep_globs or []}
    receipt = {"id": source_id, "repo": source["repo"], "commit": commit,
               "archive_sha256": source["archive_sha256"],
               "archive_url": source["archive_url"],
               "files": {name: digest(body) for name, body in payloads.items()},
               "skill_file_count": sum(name.endswith("SKILL.md") for name in payloads),
               "unmaterialized_submodules": [], "materialized_symlinks": []}
    receipt_path(project, source_id).write_text(json.dumps(receipt), encoding="utf-8")
    return source


def receipt_path(project: Path, source_id: str) -> Path:
    return project / "third_party/research-skills" / (source_id + ".receipt.json")


def receipt_for(project: Path, source: dict) -> dict:
    return json.loads(receipt_path(project, source["id"]).read_text(encoding="utf-8"))


def source_snapshot(project: Path, sources: list[dict]) -> dict[str, bytes]:
    snapshot = {}
    for source in sources:
        directory = project / source["directory"]
        if directory.exists():
            for path in directory.rglob("*"):
                if path.is_file():
                    snapshot[path.relative_to(project).as_posix()] = path.read_bytes()
        receipt = receipt_path(project, source["id"])
        if receipt.exists():
            snapshot[receipt.relative_to(project).as_posix()] = receipt.read_bytes()
    snapshot["config/research_skills.json"] = (project / "config/research_skills.json").read_bytes()
    return snapshot


@pytest.fixture
def curated_project(tmp_path):
    project = tmp_path / "中文研究项目"
    payloads = {
        "LICENSE": b"MIT License\nCopyright test fixture\n",
        "README.md": b"Original research-source attribution\n",
        "skills/stats/SKILL.md": b"# Design-aware inference\nRead references/design.md.\n",
        "skills/stats/references/design.md": b"Retain strata, PSU and finite design df.\n",
        "references/claims.md": b"Claims require inspected result evidence.\n",
        "scripts/offline_stats.py": b"raise AssertionError('vendored code must not run')\n",
        "platform/client.py": b"raise AssertionError('model API must not run')\n",
        "platform/package.json": b'{"name":"unused-web-platform"}\n',
        "platform/.env.example": b"MODEL_API_KEY=\n",
        "images/demo.png": b"unused binary image fixture",
    }
    keep = ["LICENSE", "README.md", "skills/stats/**", "references/**", "scripts/offline_stats.py"]
    source = record_source(project, "methods", payloads,
                           entries=["skills/stats/SKILL.md"], keep_globs=keep)
    manifest = {"schema_version": 1, "sources": [source], "stages": {},
                "project_policy": ["Codex directs the work; retain Python/R statistical inference."]}
    save_manifest(project, manifest)
    return project, manifest, source, payloads


def run_curation(adapter, project: Path, manifest: dict) -> dict:
    result = adapter.curate(project, manifest)
    assert isinstance(result, dict)
    return load_manifest(project)


def assert_no_network(monkeypatch, tools):
    def forbidden(*args, **kwargs):
        pytest.fail("Offline restoration unexpectedly called the downloader")
    monkeypatch.setattr(tools, "download", forbidden)


def recovery_path(project: Path, source: dict) -> Path:
    """The manifest explicitly identifies the selected-content recovery ZIP."""
    archive = project / source["curated_archive"]
    assert archive.resolve().is_relative_to(project.resolve())
    return archive


def remove_fixture_source(project: Path, source: dict) -> None:
    directory = (project / source["directory"]).resolve()
    # The explicit check applies even though pytest's temp project is isolated.
    assert directory.is_relative_to(project.resolve()) and directory != project.resolve()
    shutil.rmtree(directory)


def test_curation_keeps_guidance_resources_license_and_offline_code(curation_tools, curated_project):
    adapter, tools = curation_tools
    project, manifest, source, payloads = curated_project
    original_sha = source["archive_sha256"]
    curated = run_curation(adapter, project, manifest)
    current = curated["sources"][0]
    expected_names = {name for name in payloads if not name.startswith(("platform/", "images/"))}
    directory = project / current["directory"]
    actual = {path.relative_to(directory).as_posix() for path in directory.rglob("*") if path.is_file()}
    assert actual == expected_names
    for relative in expected_names:
        assert (directory / relative).read_bytes() == payloads[relative]
    receipt = receipt_for(project, current)
    assert receipt["files"] == {name: digest(payloads[name]) for name in expected_names}
    assert current["archive_sha256"] == original_sha
    assert receipt["archive_sha256"] == original_sha
    assert current["commit"] == source["commit"] and current["repo"] == source["repo"]
    assert digest(recovery_path(project, current).read_bytes()) == current["curated_archive_sha256"]
    checked = tools.validate_manifest(project, curated, deep=True)
    assert checked["ok"] is True, checked["errors"]


def test_curated_source_restores_exact_selected_files_from_local_zip(curation_tools, curated_project, monkeypatch):
    adapter, tools = curation_tools
    project, manifest, _, payloads = curated_project
    curated = run_curation(adapter, project, manifest)
    source = curated["sources"][0]
    expected = receipt_for(project, source)["files"].copy()
    remove_fixture_source(project, source)
    assert_no_network(monkeypatch, tools)
    tools.restore(project, curated)
    directory = project / source["directory"]
    restored = {path.relative_to(directory).as_posix(): digest(path.read_bytes())
                for path in directory.rglob("*") if path.is_file()}
    assert restored == expected
    assert not (directory / "platform").exists()
    assert not (directory / "images").exists()
    assert tools.validate_manifest(project, curated, deep=True)["ok"] is True
    before = source_snapshot(project, curated["sources"])
    tools.restore(project, curated)
    assert source_snapshot(project, curated["sources"]) == before


def test_missing_curated_zip_can_rebuild_only_selected_files_from_pinned_upstream(curation_tools, curated_project, monkeypatch):
    adapter, tools = curation_tools
    project, manifest, original_source, _ = curated_project
    original_archive = project / "third_party/research-skills/.archives" / f"{original_source['id']}-{original_source['commit']}.zip"
    original_bytes = original_archive.read_bytes()
    curated = run_curation(adapter, project, manifest)
    source = curated["sources"][0]
    expected = receipt_for(project, source)["files"].copy()
    remove_fixture_source(project, source)
    recovery_path(project, source).unlink()
    requests = []

    def offline_download(url, destination, expected_sha):
        assert url == original_source["archive_url"]
        assert expected_sha == digest(original_bytes)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(original_bytes)
        requests.append(url)
        return digest(original_bytes)

    monkeypatch.setattr(tools, "download", offline_download)
    monkeypatch.setattr(adapter, "download", offline_download)
    tools.restore(project, curated)
    directory = project / source["directory"]
    restored = {path.relative_to(directory).as_posix(): digest(path.read_bytes())
                for path in directory.rglob("*") if path.is_file()}
    assert restored == expected
    assert recovery_path(project, source).is_file()
    assert tools.validate_manifest(project, curated, deep=True)["ok"] is True


@pytest.mark.parametrize("change", ["modified", "unregistered", "missing"])
def test_curation_refuses_local_changes_before_removing_any_files(curation_tools, curated_project, change):
    adapter, _ = curation_tools
    project, manifest, source, _ = curated_project
    directory = project / source["directory"]
    if change == "modified":
        (directory / "README.md").write_bytes(b"User edited material must survive")
    elif change == "unregistered":
        (directory / "user_notes.md").write_bytes(b"Unregistered personal research notes")
    else:
        (directory / "references/claims.md").unlink()
    before = source_snapshot(project, manifest["sources"])
    with pytest.raises((ValueError, RuntimeError)):
        adapter.curate(project, manifest)
    assert source_snapshot(project, manifest["sources"]) == before


def test_late_invalid_source_does_not_partially_curate_earlier_source(curation_tools, curated_project):
    adapter, _ = curation_tools
    project, manifest, _, _ = curated_project
    second = record_source(project, "late-invalid", {"SKILL.md": b"# Valid original\n", "platform/api.py": b"unused"},
                           entries=["SKILL.md"], keep_globs=["SKILL.md"], commit="b" * 40)
    manifest["sources"].append(second)
    save_manifest(project, manifest)
    (project / second["directory"] / "SKILL.md").write_bytes(b"Modified before adaptation")
    before = source_snapshot(project, manifest["sources"])
    with pytest.raises((ValueError, RuntimeError)):
        adapter.curate(project, manifest)
    assert source_snapshot(project, manifest["sources"]) == before


@pytest.mark.parametrize("change", ["modified", "unregistered", "missing"])
def test_curated_doctor_checks_the_selected_tree(curation_tools, curated_project, change):
    adapter, tools = curation_tools
    project, manifest, _, _ = curated_project
    curated = run_curation(adapter, project, manifest)
    directory = project / curated["sources"][0]["directory"]
    if change == "modified":
        (directory / "README.md").write_bytes(b"Changed selected source")
    elif change == "unregistered":
        (directory / "new_api_client.py").write_bytes(b"unrecorded content")
    else:
        (directory / "references/claims.md").unlink()
    checked = tools.validate_manifest(project, curated, deep=True)
    assert checked["ok"] is False
    assert checked["errors"]


def test_curated_recovery_checksum_tampering_fails_doctor_and_restore(curation_tools, curated_project, monkeypatch):
    adapter, tools = curation_tools
    project, manifest, _, _ = curated_project
    curated = run_curation(adapter, project, manifest)
    source = curated["sources"][0]
    archive = recovery_path(project, source)
    with zipfile.ZipFile(archive, "a") as zipped:
        zipped.writestr("unexpected/extra.txt", b"Tampered recovery content")
    checked = tools.validate_manifest(project, curated, deep=True)
    assert checked["ok"] is False and checked["errors"]
    remove_fixture_source(project, source)
    assert_no_network(monkeypatch, tools)
    with pytest.raises((ValueError, RuntimeError)):
        tools.restore(project, curated)
    assert not (project / source["directory"]).exists()


def test_curated_restore_requires_file_hashes_even_if_zip_hash_is_replaced(curation_tools, curated_project, monkeypatch):
    adapter, tools = curation_tools
    project, manifest, _, _ = curated_project
    curated = run_curation(adapter, project, manifest)
    source = curated["sources"][0]
    archive = recovery_path(project, source)
    with zipfile.ZipFile(archive) as zipped:
        members = [(info.filename, zipped.read(info)) for info in zipped.infolist() if not info.is_dir()]
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        for name, body in members:
            zipped.writestr(name, b"Tampered selected guidance" if name.endswith("README.md") else body)
    replacement_sha = digest(archive.read_bytes())
    source["curated_archive_sha256"] = replacement_sha
    receipt = receipt_for(project, source)
    receipt["curated_archive_sha256"] = replacement_sha
    receipt_path(project, source["id"]).write_text(json.dumps(receipt), encoding="utf-8")
    save_manifest(project, curated)
    remove_fixture_source(project, source)
    assert_no_network(monkeypatch, tools)
    with pytest.raises((ValueError, RuntimeError)):
        tools.restore(project, curated)
    assert not (project / source["directory"]).exists()


@pytest.mark.parametrize("field,replacement", [("commit", "f" * 40), ("archive_sha256", "f" * 64),
                                               ("curated_archive_sha256", "e" * 64)])
def test_restore_refuses_receipt_metadata_mismatch_before_writing_source(curation_tools, curated_project, monkeypatch, field, replacement):
    adapter, tools = curation_tools
    project, manifest, _, _ = curated_project
    curated = run_curation(adapter, project, manifest)
    source = curated["sources"][0]
    receipt = receipt_for(project, source)
    receipt[field] = replacement
    receipt_path(project, source["id"]).write_text(json.dumps(receipt), encoding="utf-8")
    remove_fixture_source(project, source)
    assert_no_network(monkeypatch, tools)
    with pytest.raises((ValueError, RuntimeError)):
        tools.restore(project, curated)
    assert not (project / source["directory"]).exists()


def test_upstream_fallback_restores_materialized_internal_alias_resources(curation_tools, tmp_path, monkeypatch):
    adapter, tools = curation_tools
    project = tmp_path / "alias-project"
    commit = "9" * 40
    shared = {"SKILL.md": b"# Upstream academic method\n", "references/design.md": b"Retain design-aware uncertainty\n"}
    payloads = {"LICENSE": b"MIT License\n", "README.md": b"Attribution\n"}
    for relative, body in shared.items():
        payloads["academic-paper/" + relative] = body
        payloads["skills/academic-paper/" + relative] = body
    source = record_source(project, "portable-alias", payloads, commit=commit,
                           entries=["skills/academic-paper/SKILL.md"],
                           keep_globs=["LICENSE", "README.md", "skills/academic-paper/**"])
    archive = project / "third_party/research-skills/.archives" / f"{source['id']}-{commit}.zip"
    root = "upstream-" + commit
    with zipfile.ZipFile(archive, "w") as zipped:
        for name, body in payloads.items():
            if not name.startswith("skills/"):
                zipped.writestr(root + "/" + name, body)
        link = zipfile.ZipInfo(root + "/skills/academic-paper")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        zipped.writestr(link, b"../academic-paper")
    original_bytes = archive.read_bytes()
    source["archive_sha256"] = digest(original_bytes)
    receipt = receipt_for(project, source)
    receipt["archive_sha256"] = source["archive_sha256"]
    receipt["materialized_symlinks"] = [{"path": root + "/skills/academic-paper", "target": "../academic-paper",
                                         "resolved": root + "/academic-paper"}]
    receipt_path(project, source["id"]).write_text(json.dumps(receipt), encoding="utf-8")
    manifest = {"schema_version": 1, "sources": [source], "stages": {}, "project_policy": []}
    save_manifest(project, manifest)
    curated = run_curation(adapter, project, manifest)
    current = curated["sources"][0]
    expected = receipt_for(project, current)["files"].copy()
    recovery_path(project, current).unlink()
    remove_fixture_source(project, current)

    def offline_download(url, destination, expected_sha):
        assert url == source["archive_url"] and expected_sha == digest(original_bytes)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(original_bytes)
        return digest(original_bytes)

    monkeypatch.setattr(tools, "download", offline_download)
    monkeypatch.setattr(adapter, "download", offline_download)
    tools.restore(project, curated)
    restored = receipt_for(project, current)["files"]
    assert restored == expected
    directory = project / current["directory"]
    for relative, body in shared.items():
        assert (directory / "skills/academic-paper" / relative).read_bytes() == body
    assert tools.validate_manifest(project, curated, deep=True)["ok"] is True


def test_provenance_only_source_is_recorded_but_never_restored(curation_tools, curated_project, monkeypatch):
    adapter, tools = curation_tools
    project, manifest, _, _ = curated_project
    dormant = record_source(project, "unused-platform", {"README.md": b"Upstream attribution\n", "client.py": b"unused API"},
                            retention="provenance_only", commit="c" * 40)
    manifest["sources"].append(dormant)
    save_manifest(project, manifest)
    curated = run_curation(adapter, project, manifest)
    dormant_current = next(source for source in curated["sources"] if source["id"] == dormant["id"])
    assert dormant_current["repo"] == dormant["repo"]
    assert dormant_current["commit"] == dormant["commit"]
    assert dormant_current["archive_sha256"] == dormant["archive_sha256"]
    directory = project / dormant_current["directory"]
    if directory.exists():
        remove_fixture_source(project, dormant_current)
    assert tools.validate_manifest(project, curated, deep=True)["ok"] is True
    assert_no_network(monkeypatch, tools)
    tools.restore(project, curated)
    assert not directory.exists()


def test_curation_can_repeat_after_provenance_only_duplicate_was_removed(curation_tools, curated_project):
    adapter, tools = curation_tools
    project, manifest, _, _ = curated_project
    dormant = record_source(project, "duplicate", {"README.md": b"Original attribution"},
                            retention="provenance_only", commit="8" * 40)
    manifest["sources"].append(dormant)
    save_manifest(project, manifest)
    curated = run_curation(adapter, project, manifest)
    before = {s["id"]: receipt_for(project, s)["files"] for s in curated["sources"]}
    repeated = run_curation(adapter, project, curated)
    assert {s["id"]: receipt_for(project, s)["files"] for s in repeated["sources"]} == before
    assert not (project / dormant["directory"]).exists()
    assert tools.validate_manifest(project, repeated, deep=True)["ok"]


def test_repeated_curation_preserves_reintroduced_provenance_directory(curation_tools, curated_project):
    adapter, _ = curation_tools
    project, manifest, _, _ = curated_project
    dormant = record_source(project, "duplicate", {"README.md": b"Original attribution"},
                            retention="provenance_only", commit="8" * 40)
    manifest["sources"].append(dormant)
    save_manifest(project, manifest)
    curated = run_curation(adapter, project, manifest)
    directory = project / dormant["directory"]
    directory.mkdir()
    note = directory / "user_note.md"
    note.write_bytes(b"User material must survive")
    before = source_snapshot(project, curated["sources"])
    with pytest.raises((ValueError, RuntimeError)):
        adapter.curate(project, curated)
    assert source_snapshot(project, curated["sources"]) == before
    assert note.read_bytes() == b"User material must survive"


def test_required_stage_reference_is_preserved_or_rejected_before_mutation(curation_tools, curated_project):
    adapter, tools = curation_tools
    project, manifest, source, _ = curated_project
    # Stage references may be broader than the source's globally required
    # entries. Adaptation must never silently strand a registered stage.
    manifest["stages"] = {"review": {"title": "Review", "goal": "Read shared guidance", "deliverables": [], "checks": [],
                                   "sources": [{"id": source["id"], "entries": ["references/claims.md"]}]}}
    source["keep_globs"] = ["LICENSE", "README.md", "skills/stats/**"]
    save_manifest(project, manifest)
    before = source_snapshot(project, manifest["sources"])
    try:
        curated = run_curation(adapter, project, manifest)
    except (ValueError, RuntimeError):
        assert source_snapshot(project, manifest["sources"]) == before
    else:
        assert (project / source["directory"] / "references/claims.md").is_file()
        assert tools.validate_manifest(project, curated, deep=True)["ok"] is True


def test_provenance_only_source_cannot_silently_strand_registered_stage(curation_tools, curated_project):
    adapter, _ = curation_tools
    project, manifest, source, _ = curated_project
    source["retention"] = "provenance_only"
    manifest["stages"] = {"review": {"title": "Review", "goal": "Read statistical method", "deliverables": [], "checks": [],
                                   "sources": [{"id": source["id"], "entries": source["entries"]}]}}
    save_manifest(project, manifest)
    before = source_snapshot(project, manifest["sources"])
    with pytest.raises((ValueError, RuntimeError)):
        adapter.curate(project, manifest)
    assert source_snapshot(project, manifest["sources"]) == before


def test_provenance_only_optional_reference_is_refused_before_any_curation(curation_tools, curated_project):
    adapter, _ = curation_tools
    project, manifest, first, _ = curated_project
    dormant = record_source(project, "optional-platform", {"SKILL.md": b"# Optional upstream method\n", "client.py": b"unused client"},
                            retention="provenance_only", entries=["SKILL.md"], commit="8" * 40)
    manifest["sources"].append(dormant)
    manifest["stages"] = {"review": {"title": "Review", "goal": "Audit an optional method", "deliverables": [], "checks": [],
                                   "sources": [{"id": first["id"], "entries": first["entries"]}],
                                   "optional_sources": {"sensitivity": [{"id": dormant["id"], "entries": dormant["entries"]}]}}}
    save_manifest(project, manifest)
    before = source_snapshot(project, manifest["sources"])
    with pytest.raises((ValueError, RuntimeError)):
        adapter.curate(project, manifest)
    assert source_snapshot(project, manifest["sources"]) == before


def test_curation_preserves_nested_components_and_restores_them_independently(curation_tools, tmp_path, monkeypatch):
    adapter, tools = curation_tools
    project = tmp_path / "nested-project"
    parent_payload = {"LICENSE": b"MIT License\n", "README.md": b"Parent attribution\n", "skills/parent/SKILL.md": b"# Parent guidance\n",
                      "platform/api.py": b"Unused parent API\n"}
    parent = record_source(project, "parent", parent_payload, entries=["skills/parent/SKILL.md"],
                           keep_globs=["LICENSE", "README.md", "skills/parent/**"], commit="d" * 40)
    module_path = "skills/component"
    child = record_source(project, "child", {"SKILL.md": b"# Component guidance\n", "references/checklist.md": b"Shared offline reference\n",
                                             "platform/server.py": b"Unused component server\n"},
                          directory=parent["directory"] + "/" + module_path, entries=["SKILL.md"],
                          keep_globs=["SKILL.md", "references/**"], commit="e" * 40)
    child["identity_status"] = "verified_gitlink_dependency"
    parent["components"] = [{"path": module_path, "source_id": child["id"], "commit": child["commit"]}]
    manifest = {"schema_version": 1, "sources": [parent, child], "stages": {}, "project_policy": []}
    save_manifest(project, manifest)
    curated = run_curation(adapter, project, manifest)
    assert tools.validate_manifest(project, curated, deep=True)["ok"] is True
    parent_current, child_current = curated["sources"]
    parent_receipt = receipt_for(project, parent_current)
    child_receipt = receipt_for(project, child_current)
    assert not any(name.startswith(module_path + "/") for name in parent_receipt["files"])
    assert set(child_receipt["files"]) == {"SKILL.md", "references/checklist.md"}
    with zipfile.ZipFile(recovery_path(project, parent_current)) as zipped:
        assert not any("/" + module_path + "/" in member.filename for member in zipped.infolist())
    remove_fixture_source(project, parent_current)
    assert_no_network(monkeypatch, tools)
    tools.restore(project, curated, only=parent_current["id"])
    child_directory = project / child_current["directory"]
    assert (child_directory / "SKILL.md").read_bytes() == b"# Component guidance\n"
    assert (child_directory / "references/checklist.md").read_bytes() == b"Shared offline reference\n"
    assert not (child_directory / "platform").exists()
    checked = tools.validate_manifest(project, curated, deep=True)
    assert checked["ok"] is True, checked["errors"]


def test_curation_refuses_an_outside_project_directory(curation_tools, curated_project, tmp_path):
    adapter, _ = curation_tools
    project, manifest, _, _ = curated_project
    outside = tmp_path / "outside-protected"
    outside.mkdir()
    protected = outside / "README.md"
    protected.write_bytes(b"Outside the authorized project")
    altered = deepcopy(manifest)
    altered["sources"][0]["directory"] = str(outside)
    before = source_snapshot(project, manifest["sources"])
    with pytest.raises((ValueError, RuntimeError)):
        adapter.curate(project, altered)
    assert protected.read_bytes() == b"Outside the authorized project"
    assert source_snapshot(project, manifest["sources"]) == before


def test_entire_batch_refuses_source_outside_store_before_replacing_first_source(curation_tools, curated_project):
    adapter, _ = curation_tools
    project, manifest, _, _ = curated_project
    misplaced = record_source(project, "misplaced", {"SKILL.md": b"Study files are outside the source store\n"},
                               directory="studies/protected-source", entries=["SKILL.md"],
                               keep_globs=["SKILL.md"], commit="7" * 40)
    manifest["sources"].append(misplaced)
    save_manifest(project, manifest)
    before = source_snapshot(project, manifest["sources"])
    with pytest.raises((ValueError, RuntimeError)) as failure:
        adapter.curate(project, manifest)
    assert "store" in str(failure.value).lower()
    assert source_snapshot(project, manifest["sources"]) == before


def study_route(project: Path, manifest: dict) -> Path:
    source = manifest["sources"][0]
    manifest["stages"] = {"review": {"title": "Statistical review", "goal": "Review the local study", "deliverables": ["review.md"],
                                   "checks": ["Numerical claims need result evidence"],
                                   "sources": [{"id": source["id"], "entries": ["skills/stats/SKILL.md"], "role": "primary"}],
                                   "optional_sources": {"sensitivity": [{"id": source["id"], "entries": ["references/claims.md"],
                                                                          "role": "auxiliary"}]}}}
    study = project / "studies/example"
    (study / "config").mkdir(parents=True)
    (study / "config/study.yaml").write_text("seed: 7\n", encoding="utf-8")
    save_manifest(project, manifest)
    return study


def test_optional_methods_are_routed_only_when_requested(curation_tools, curated_project):
    adapter, tools = curation_tools
    project, manifest, _, _ = curated_project
    curated = run_curation(adapter, project, manifest)
    study_route(project, curated)
    default = tools.route(project, curated, "review", "example")
    default_packet = json.loads(default.with_suffix(".json").read_text(encoding="utf-8"))
    assert default_packet["conditions"] == []
    assert [source["entry"] for source in default_packet["sources"]] == ["skills/stats/SKILL.md"]
    selected = tools.route(project, curated, "review", "example", include=["sensitivity", "sensitivity"])
    packet = json.loads(selected.with_suffix(".json").read_text(encoding="utf-8"))
    assert packet["conditions"] == ["sensitivity"]
    assert [source["entry"] for source in packet["sources"]] == ["skills/stats/SKILL.md", "references/claims.md"]
    assert [source["role"] for source in packet["sources"]] == ["primary", "auxiliary"]
    assert packet["executor"] == "current_codex_agent"
    assert packet["execution_status"] == "planned"
    assert packet["scientific_review_status"] == "UNVERIFIED"


def test_unknown_optional_condition_produces_no_work_packet(curation_tools, curated_project):
    adapter, tools = curation_tools
    project, manifest, _, _ = curated_project
    curated = run_curation(adapter, project, manifest)
    study = study_route(project, curated)
    with pytest.raises(ValueError, match="Unknown condition"):
        tools.route(project, curated, "review", "example", include=["not-registered"])
    assert not (study / "workflow/skills").exists()


@pytest.mark.parametrize("optional", [False, True])
def test_provenance_only_source_is_rejected_by_default_and_optional_routes(curation_tools, curated_project, optional):
    adapter, tools = curation_tools
    project, manifest, _, _ = curated_project
    curated = run_curation(adapter, project, manifest)
    study = study_route(project, curated)
    curated["sources"][0]["retention"] = "provenance_only"
    if optional:
        curated["stages"]["review"]["sources"] = []
    save_manifest(project, curated)
    with pytest.raises(ValueError, match="Provenance-only"):
        tools.route(project, curated, "review", "example", include=["sensitivity"] if optional else None)
    assert not (study / "workflow/skills").exists()
