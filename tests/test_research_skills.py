"""Offline regression tests for vendored research-skill archive integrity."""
from copy import deepcopy
import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path, PurePosixPath
import stat
import warnings
import zipfile

import pytest


@pytest.fixture(scope="module")
def skill_tools():
    script = Path(__file__).resolve().parents[1] / "scripts/research_skills.py"
    spec = importlib.util.spec_from_file_location("epistat_research_skills_under_test", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("relative", ["README.md", "skills/stats/SKILL.md", "统计方法/SKILL.md"])
def test_archive_member_returns_only_the_relative_posix_path(skill_tools, relative):
    result = skill_tools.safe_member_path("source-abc/" + relative, "source-abc")
    assert isinstance(result, PurePosixPath)
    assert result.as_posix() == relative


@pytest.mark.parametrize("name", [
    "", "/source-abc/README.md", "source-abc/../outside.txt",
    "source-abc/a/../../outside.txt", "../outside.txt",
    "C:/source-abc/README.md", "source-abc/C:/outside.txt",
    "source-abc\\README.md", "\\\\server\\share\\README.md",
    "other-root/README.md", "source-abc/source-abc/README.md",
    "source-abc/CON", "source-abc/con.txt", "source-abc/AUX.md",
    "source-abc/NUL", "source-abc/PRN.txt", "source-abc/COM1.txt", "source-abc/LPT9.md",
    "source-abc/docs/file?.md", "source-abc/docs/file*.md", "source-abc/docs/file:stream",
    "source-abc/docs/file|name", 'source-abc/docs/file"name', "source-abc/docs/file<name",
    "source-abc/docs/name.", "source-abc/docs/name ", "source-abc/docs/\x00name",
])
def test_unsafe_or_windows_invalid_member_is_refused(skill_tools, name):
    with pytest.raises(ValueError):
        skill_tools.safe_member_path(name, "source-abc")


def make_archive(path, members):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # deliberate duplicate-member fixtures
        with zipfile.ZipFile(path, "w") as archive:
            for name, body in members:
                if isinstance(name, str):
                    member = zipfile.ZipInfo(name)
                    # Windows ZipInfo normally replaces backslashes before
                    # writing. Preserve the raw malicious spelling so this
                    # fixture genuinely tests archive metadata normalization.
                    member.filename = name
                else:
                    member = name
                archive.writestr(member, body)
    return path


def test_valid_archive_extracts_expected_bytes_and_sha256(skill_tools, tmp_path):
    archive = make_archive(tmp_path / "source.zip", [
        ("source-abc/", b""),
        ("source-abc/README.md", b"A preserved upstream source\n"),
        ("source-abc/skills/stats/SKILL.md", b"# Statistical reference\n"),
    ])
    destination = tmp_path / "sources/中文来源"
    files = skill_tools.extract_archive(archive, destination)
    expected = {"README.md": b"A preserved upstream source\n",
                "skills/stats/SKILL.md": b"# Statistical reference\n"}
    assert files == {name: hashlib.sha256(content).hexdigest() for name, content in expected.items()}
    for name, content in expected.items():
        assert (destination / name).read_bytes() == content


@pytest.mark.parametrize("malicious", [
    "source-abc/../escaped.txt", "source-abc/docs/../../../escaped.txt",
    "/source-abc/escaped.txt", "source-abc/C:/escaped.txt",
    "source-abc\\escaped.txt", "different-root/escaped.txt",
    "source-abc/docs/NUL", "source-abc/docs/bad:stream",
    "source-abc/docs/\x00name",
])
def test_entire_zip_is_preflighted_before_any_file_is_extracted(skill_tools, tmp_path, malicious):
    # Safe member first, bad member last: discovering the late error must not
    # leave a deceptively partial source package or write outside the package.
    archive = make_archive(tmp_path / "unsafe.zip", [
        ("source-abc/README.md", b"safe first member"), (malicious, b"escaped")])
    destination = tmp_path / "package"
    with pytest.raises(ValueError):
        skill_tools.extract_archive(archive, destination)
    assert not destination.exists()
    assert not (tmp_path / "escaped.txt").exists()


def test_zip_symlink_is_refused_before_extraction(skill_tools, tmp_path):
    link = zipfile.ZipInfo("source-abc/skills/link")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    archive = make_archive(tmp_path / "symlink.zip", [
        ("source-abc/README.md", b"safe first member"), (link, b"../../outside")])
    destination = tmp_path / "package"
    with pytest.raises(ValueError):
        skill_tools.extract_archive(archive, destination)
    assert not destination.exists()


@pytest.mark.parametrize("members", [
    [("source-abc/file.md", b"one"), ("source-abc/file.md", b"two")],
    [("source-abc/FILE.md", b"one"), ("source-abc/file.md", b"two")],
])
def test_duplicate_or_windows_case_colliding_files_are_refused(skill_tools, tmp_path, members):
    archive = make_archive(tmp_path / "collision.zip", members)
    destination = tmp_path / "package"
    with pytest.raises(ValueError):
        skill_tools.extract_archive(archive, destination)
    assert not destination.exists()


@pytest.mark.parametrize("ancestor", ["docs", "DOCS"])
def test_file_cannot_become_an_ancestor_directory_after_partial_extraction(skill_tools, tmp_path, ancestor):
    archive = make_archive(tmp_path / "file-directory.zip", [
        ("source-abc/" + ancestor, b"regular file"), ("source-abc/docs/child.md", b"child")])
    destination = tmp_path / "package"
    with pytest.raises(ValueError):
        skill_tools.extract_archive(archive, destination)
    assert not destination.exists()


@pytest.mark.parametrize("existing_kind", ["directory", "file"])
def test_fixed_destination_is_never_overwritten(skill_tools, tmp_path, existing_kind):
    archive = make_archive(tmp_path / "new.zip", [("source-abc/README.md", b"new source")])
    destination = tmp_path / "fixed"
    if existing_kind == "directory":
        destination.mkdir()
        protected = destination / "README.md"
    else:
        protected = destination
    protected.write_bytes(b"existing source must survive")
    with pytest.raises(FileExistsError):
        skill_tools.extract_archive(archive, destination)
    assert protected.read_bytes() == b"existing source must survive"


@pytest.fixture
def source_project(tmp_path):
    source_id = "test-source"
    relative = "third_party/research-skills/" + source_id
    directory = tmp_path / relative
    payloads = {"README.md": b"Original source\n",
                "skills/statistics/SKILL.md": b"# Local statistical guidance\n"}
    for name, body in payloads.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    source = {"id": source_id, "repo": "example/research-skills", "commit": "a" * 40,
              "directory": relative, "entries": ["skills/statistics/SKILL.md"]}
    archive_directory = tmp_path / "third_party/research-skills/.archives"
    archive_directory.mkdir()
    archive = make_archive(archive_directory / f"{source_id}-{source['commit']}.zip",
                           [("source-abc/" + name, body) for name, body in payloads.items()])
    source["archive_sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
    receipt = {"id": source_id, "repo": source["repo"], "commit": source["commit"],
               "archive_sha256": source["archive_sha256"],
               "files": {name: hashlib.sha256(body).hexdigest() for name, body in payloads.items()}}
    receipt_file = tmp_path / "third_party/research-skills" / (source_id + ".receipt.json")
    receipt_file.write_text(json.dumps(receipt), encoding="utf-8")
    return tmp_path, {"schema_version": 1, "sources": [source]}, directory, receipt_file, receipt


@pytest.mark.parametrize("deep", [False, True])
def test_existing_source_with_matching_receipt_passes(skill_tools, source_project, deep):
    project, manifest, _, _, _ = source_project
    result = skill_tools.validate_manifest(project, manifest, deep=deep)
    assert result["ok"] is True
    assert result["errors"] == []
    assert "warnings" in result and "sources" in result


def assert_invalid(result):
    assert result["ok"] is False
    assert result["errors"]


def test_manifest_entry_missing_is_reported_without_network(skill_tools, source_project):
    project, manifest, directory, _, _ = source_project
    (directory / "skills/statistics/SKILL.md").unlink()
    assert_invalid(skill_tools.validate_manifest(project, manifest))


def test_source_directory_missing_is_reported(skill_tools, source_project):
    project, manifest, _, _, _ = source_project
    altered = deepcopy(manifest)
    altered["sources"][0]["directory"] += "-missing"
    assert_invalid(skill_tools.validate_manifest(project, altered))


def test_deep_check_refuses_missing_receipt(skill_tools, source_project):
    project, manifest, _, receipt_file, _ = source_project
    receipt_file.unlink()
    assert_invalid(skill_tools.validate_manifest(project, manifest, deep=True))


@pytest.mark.parametrize("change", ["modified", "deleted", "added"])
def test_deep_check_detects_changed_deleted_and_untracked_files(skill_tools, source_project, change):
    project, manifest, directory, _, _ = source_project
    if change == "modified":
        (directory / "README.md").write_bytes(b"Tampered upstream source")
    elif change == "deleted":
        (directory / "README.md").unlink()
    else:
        (directory / "untracked-script.py").write_bytes(b"print('unexpected')\n")
    assert_invalid(skill_tools.validate_manifest(project, manifest, deep=True))


@pytest.mark.parametrize("field,value", [("commit", "c" * 40), ("archive_sha256", "d" * 64)])
def test_receipt_version_or_archive_mismatch_is_refused(skill_tools, source_project, field, value):
    project, manifest, _, receipt_file, receipt = source_project
    receipt[field] = value
    receipt_file.write_text(json.dumps(receipt), encoding="utf-8")
    assert_invalid(skill_tools.validate_manifest(project, manifest, deep=True))


def test_invalid_receipt_json_is_reported_as_validation_failure(skill_tools, source_project):
    project, manifest, _, receipt_file, _ = source_project
    receipt_file.write_text("{not complete JSON", encoding="utf-8")
    assert_invalid(skill_tools.validate_manifest(project, manifest, deep=True))


@pytest.mark.parametrize("change", ["missing", "changed"])
def test_deep_check_detects_missing_or_changed_recovery_archive(skill_tools, source_project, change):
    project, manifest, _, _, _ = source_project
    source = manifest["sources"][0]
    archive = project / "third_party/research-skills/.archives" / f"{source['id']}-{source['commit']}.zip"
    if change == "missing":
        archive.unlink()
    else:
        archive.write_bytes(b"changed recovery source")
    assert_invalid(skill_tools.validate_manifest(project, manifest, deep=True))


def directory_alias(name):
    info = zipfile.ZipInfo(name)
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    return info


def test_safe_internal_directory_alias_materializes_all_references(skill_tools, tmp_path):
    original = make_archive(tmp_path / "upstream.zip", [
        ("source-abc/academic-paper/SKILL.md", b"# Upstream academic workflow\n"),
        ("source-abc/academic-paper/references/sampling.md", b"Keep units and PSU design\n"),
        (directory_alias("source-abc/skills/academic-paper"), b"../academic-paper"),
    ])
    original_bytes = original.read_bytes()
    portable = tmp_path / "windows-portable.zip"
    aliases = skill_tools.make_portable_archive(original, portable)
    assert isinstance(aliases, list) and len(aliases) == 1
    assert original.read_bytes() == original_bytes  # forensic upstream archive remains unchanged
    with zipfile.ZipFile(portable) as archive:
        assert not any(stat.S_ISLNK(member.external_attr >> 16) for member in archive.infolist())
    extracted = tmp_path / "portable-source"
    hashes = skill_tools.extract_archive(portable, extracted)
    for relative in ["SKILL.md", "references/sampling.md"]:
        target = extracted / "academic-paper" / relative
        alias = extracted / "skills/academic-paper" / relative
        assert alias.read_bytes() == target.read_bytes()
        assert hashes["skills/academic-paper/" + relative] == hashlib.sha256(target.read_bytes()).hexdigest()


@pytest.mark.parametrize("target", [b"../../outside", b"../../../outside", b"/source-abc/academic-paper",
                                   b"C:/academic-paper", b"..\\academic-paper"])
def test_portable_alias_cannot_reference_outside_root_or_an_absolute_path(skill_tools, tmp_path, target):
    original = make_archive(tmp_path / "unsafe-alias.zip", [
        ("source-abc/academic-paper/SKILL.md", b"preserved original"),
        (directory_alias("source-abc/skills/academic-paper"), target),
    ])
    before = original.read_bytes()
    portable = tmp_path / "portable.zip"
    with pytest.raises(ValueError):
        skill_tools.make_portable_archive(original, portable)
    assert original.read_bytes() == before
    assert not portable.exists()


def test_portable_alias_dangling_target_is_refused(skill_tools, tmp_path):
    original = make_archive(tmp_path / "dangling.zip", [
        ("source-abc/README.md", b"source"),
        (directory_alias("source-abc/skills/missing"), b"../does-not-exist"),
    ])
    portable = tmp_path / "portable.zip"
    with pytest.raises(ValueError):
        skill_tools.make_portable_archive(original, portable)
    assert not portable.exists()


@pytest.mark.parametrize("link_targets", [
    [("alias-one", b"../academic-paper"), ("alias-two", b"alias-one")],  # even a resolvable link chain is disallowed
    [("alias-one", b"alias-two"), ("alias-two", b"alias-one")],
    [("alias-one", b"alias-one")],
])
def test_portable_alias_chain_or_cycle_is_refused(skill_tools, tmp_path, link_targets):
    members = [("source-abc/academic-paper/SKILL.md", b"source")]
    members += [(directory_alias("source-abc/skills/" + name), target) for name, target in link_targets]
    original = make_archive(tmp_path / "alias-cycle.zip", members)
    portable = tmp_path / "portable.zip"
    with pytest.raises(ValueError):
        skill_tools.make_portable_archive(original, portable)
    assert not portable.exists()


@pytest.fixture
def routed_project(source_project):
    project, manifest, directory, receipt_file, receipt = source_project
    source = manifest["sources"][0]
    manifest["stages"] = {
        "review": {"title": "Statistical review", "goal": "Audit local results and design",
                   "deliverables": ["review_notes.md"], "checks": ["Retain finite design degrees of freedom"],
                   "sources": [{"id": source["id"], "entries": source["entries"], "mode": "reference"}]}}
    manifest["project_policy"] = ["Keep source and result provenance", "Do not execute upstream tools"]
    registry = project / "config/research_skills.json"
    registry.parent.mkdir()
    registry.write_text(json.dumps(manifest), encoding="utf-8")
    study = project / "studies/example"
    (study / "config").mkdir(parents=True)
    input_file = study / "config/study.yaml"
    input_file.write_bytes(b"seed: 1\n")
    return project, manifest, directory, receipt_file, receipt, study, input_file, registry


def test_routing_twice_creates_separate_packets_and_preserves_the_first(skill_tools, routed_project):
    project, manifest, _, _, _, _, _, registry = routed_project
    first = skill_tools.route(project, manifest, "review", "example")
    original_markdown = first.read_bytes()
    original_json = first.with_suffix(".json").read_bytes()
    second = skill_tools.route(project, manifest, "review", "example")
    assert first != second
    assert first.is_file() and second.is_file()
    assert first.read_bytes() == original_markdown
    assert first.with_suffix(".json").read_bytes() == original_json
    packet = json.loads(second.with_suffix(".json").read_text(encoding="utf-8"))
    assert packet["registry_sha256"] == hashlib.sha256(registry.read_bytes()).hexdigest()
    assert packet["scientific_review_status"] == "UNVERIFIED"


def test_new_packet_tracks_changed_inputs_without_mutating_old_packet(skill_tools, routed_project):
    project, manifest, _, _, _, _, input_file, _ = routed_project
    first = skill_tools.route(project, manifest, "review", "example")
    old_json = first.with_suffix(".json").read_bytes()
    old = json.loads(old_json)
    old_fingerprints = {item["path"]: item["sha256"] for item in old["inputs"]}
    assert old_fingerprints[str(input_file)] == hashlib.sha256(b"seed: 1\n").hexdigest()
    input_file.write_bytes(b"seed: 2\n")
    second = skill_tools.route(project, manifest, "review", "example")
    new = json.loads(second.with_suffix(".json").read_text(encoding="utf-8"))
    new_fingerprints = {item["path"]: item["sha256"] for item in new["inputs"]}
    assert new_fingerprints[str(input_file)] == hashlib.sha256(b"seed: 2\n").hexdigest()
    assert new_fingerprints[str(input_file)] != old_fingerprints[str(input_file)]
    assert first.with_suffix(".json").read_bytes() == old_json


@pytest.mark.parametrize("change", ["missing", "changed"])
def test_routing_missing_or_changed_required_entry_generates_no_packet(skill_tools, routed_project, change):
    project, manifest, directory, _, _, study, _, _ = routed_project
    entry = directory / manifest["sources"][0]["entries"][0]
    if change == "missing":
        entry.unlink()
    else:
        entry.write_bytes(b"Unexpected source replacement")
    with pytest.raises(ValueError):
        skill_tools.route(project, manifest, "review", "example")
    assert not (study / "workflow/skills").exists()


@pytest.mark.parametrize("change", ["missing", "changed"])
def test_stage_selected_shared_reference_must_match_its_receipt(skill_tools, routed_project, change):
    project, manifest, directory, receipt_file, receipt, study, _, registry = routed_project
    source = manifest["sources"][0]
    relative = "references/sampling.md"
    reference = directory / relative
    reference.parent.mkdir()
    reference.write_bytes(b"Original shared sampling reference")
    # This reference is recorded in the original package but deliberately is
    # not a globally required source.entries item. A stage may still select it.
    archive = project / "third_party/research-skills/.archives" / f"{source['id']}-{source['commit']}.zip"
    with zipfile.ZipFile(archive, "a") as zipped:
        zipped.writestr("source-abc/" + relative, reference.read_bytes())
    source["archive_sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
    receipt["archive_sha256"] = source["archive_sha256"]
    receipt["files"][relative] = hashlib.sha256(reference.read_bytes()).hexdigest()
    receipt_file.write_text(json.dumps(receipt), encoding="utf-8")
    manifest["stages"]["review"]["sources"][0]["entries"] = [relative]
    registry.write_text(json.dumps(manifest), encoding="utf-8")
    assert skill_tools.validate_manifest(project, manifest, deep=True)["ok"] is True
    if change == "missing":
        reference.unlink()
    else:
        reference.write_bytes(b"Changed shared reference")
    with pytest.raises(ValueError):
        skill_tools.route(project, manifest, "review", "example")
    assert not (study / "workflow/skills").exists()


@pytest.mark.parametrize("study_name", ["../outside", "x/y", "x\\y", "C:/outside", "/outside", "", ".."])
def test_routing_rejects_study_names_that_can_escape_a_single_directory(skill_tools, routed_project, study_name):
    project, manifest, _, _, _, study, _, _ = routed_project
    with pytest.raises(ValueError):
        skill_tools.route(project, manifest, "review", study_name)
    assert not (study / "workflow/skills").exists()


def test_routing_requires_an_existing_study(skill_tools, routed_project):
    project, manifest, _, _, _, _, _, _ = routed_project
    with pytest.raises(ValueError):
        skill_tools.route(project, manifest, "review", "missing-study")
    assert not (project / "studies/missing-study").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-path regression")
def test_legal_windows_path_over_260_chars_extracts_and_deep_validates(skill_tools, tmp_path):
    relative = "/".join(["layer-" + str(i) + "-" + "x" * 40 for i in range(7)] + ["SKILL.md"])
    source_id = "long-source"
    directory_relative = "third_party/research-skills/" + source_id
    directory = tmp_path / directory_relative
    target = directory / relative
    assert len(str(target)) > 260
    assert all(len(part) < 255 for part in PurePosixPath(relative).parts)
    archive_directory = tmp_path / "third_party/research-skills/.archives"
    archive_directory.mkdir(parents=True)
    commit = "e" * 40
    archive = make_archive(archive_directory / f"{source_id}-{commit}.zip",
                           [("source-abc/" + relative, b"Long legal path source\n")])
    files = skill_tools.extract_archive(archive, directory)
    # Use the Windows filesystem prefix directly for the independent byte check,
    # rather than relying on the production path helper being tested.
    extended = Path("\\\\?\\" + str(target.absolute()))
    assert extended.read_bytes() == b"Long legal path source\n"
    assert files[relative] == hashlib.sha256(b"Long legal path source\n").hexdigest()
    archive_sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    source = {"id": source_id, "repo": "example/long-path-source", "commit": commit,
              "directory": directory_relative, "entries": [relative], "archive_sha256": archive_sha}
    receipt = {"commit": commit, "archive_sha256": archive_sha, "files": files}
    receipt_file = tmp_path / "third_party/research-skills" / (source_id + ".receipt.json")
    receipt_file.write_text(json.dumps(receipt), encoding="utf-8")
    result = skill_tools.validate_manifest(tmp_path, {"sources": [source]}, deep=True)
    assert result["ok"] is True, result["errors"]
    assert result["errors"] == []


@pytest.fixture
def component_project(skill_tools, tmp_path, monkeypatch):
    project = tmp_path / "project"
    (project / "config").mkdir(parents=True)
    module_path = "skills/69-Paper-WorkFlow"
    parent_archive = make_archive(tmp_path / "parent.zip", [
        ("parent-main/README.md", b"Parent source snapshot\n"),
        ("parent-main/skills/parent/SKILL.md", b"# Parent guidance\n"),
        ("parent-main/.gitmodules", (
            '[submodule "Paper-WorkFlow"]\n'
            f'\tpath = {module_path}\n'
            '\turl = https://github.com/example/component\n').encode("utf-8")),
        ("parent-main/" + module_path + "/", b""),
    ])
    child_archive = make_archive(tmp_path / "component.zip", [
        ("component-main/SKILL.md", b"# Pinned component guidance\n"),
        ("component-main/references/checklist.md", b"Keep the shared component reference\n"),
    ])
    parent = {"id": "parent-source", "repo": "example/parent", "commit": "f" * 40,
              "directory": "third_party/research-skills/parent-source",
              "entries": ["skills/parent/SKILL.md"], "identity_status": "verified_original",
              "archive_url": "https://fixtures.invalid/parent.zip",
              "archive_sha256": hashlib.sha256(parent_archive.read_bytes()).hexdigest()}
    child = {"id": "component-source", "repo": "example/component", "commit": "1" * 40,
             "directory": parent["directory"] + "/" + module_path,
             "entries": ["SKILL.md"], "identity_status": "verified_gitlink_dependency",
             "archive_url": "https://fixtures.invalid/component.zip",
             "archive_sha256": hashlib.sha256(child_archive.read_bytes()).hexdigest()}
    parent["components"] = [{"path": module_path, "source_id": child["id"], "commit": child["commit"]}]
    manifest = {"schema_version": 1, "sources": [parent, child]}
    (project / "config/research_skills.json").write_text(json.dumps(manifest), encoding="utf-8")
    originals = {parent["archive_url"]: parent_archive, child["archive_url"]: child_archive}
    downloads = []

    def offline_download(url, destination, expected):
        original = originals[url]  # unknown URLs fail; actual networking is never used
        digest = hashlib.sha256(original.read_bytes()).hexdigest()
        assert expected == digest
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, destination)
        downloads.append(url)
        return digest

    monkeypatch.setattr(skill_tools, "download", offline_download)
    return project, manifest, parent, child, downloads


def test_parent_restore_fills_empty_pinned_gitlink_and_repeated_restore_preserves_both(skill_tools, component_project):
    project, manifest, parent, child, downloads = component_project
    # The parent ZIP contains an empty gitlink directory. Restoring only the
    # parent must also restore the explicitly pinned declared component.
    skill_tools.restore(project, manifest, only=parent["id"])
    assert downloads == [parent["archive_url"], child["archive_url"]]
    child_directory = project / child["directory"]
    assert (child_directory / "SKILL.md").read_bytes() == b"# Pinned component guidance\n"
    assert (child_directory / "references/checklist.md").read_bytes() == b"Keep the shared component reference\n"
    before = {path.relative_to(project).as_posix(): path.read_bytes()
              for path in project.rglob("*") if path.is_file()}
    parent_receipt = json.loads((project / "third_party/research-skills/parent-source.receipt.json").read_text(encoding="utf-8"))
    assert parent_receipt["archive_sha256"] == parent["archive_sha256"]
    assert not any(name.startswith("skills/69-Paper-WorkFlow/") for name in parent_receipt["files"])
    skill_tools.restore(project, manifest)
    assert len(downloads) == 2  # restoration reused both original sources; no new fetch
    after = {path.relative_to(project).as_posix(): path.read_bytes()
             for path in project.rglob("*") if path.is_file()}
    assert after == before
    checked = skill_tools.validate_manifest(project, manifest, deep=True)
    assert checked["ok"] is True, checked["errors"]
    assert checked["warnings"] == []  # verified component resolves the parent's absent-gitlink warning


@pytest.mark.parametrize("change", ["changed", "missing"])
def test_nested_component_is_checked_by_its_own_receipt(skill_tools, component_project, change):
    project, manifest, parent, child, _ = component_project
    skill_tools.restore(project, manifest, only=parent["id"])
    assert skill_tools.validate_manifest(project, manifest, deep=True)["ok"] is True
    child_directory = project / child["directory"]
    if change == "changed":
        (child_directory / "SKILL.md").write_bytes(b"Changed component source")
    else:
        # Remove only the explicitly named temporary fixture files/directories.
        (child_directory / "SKILL.md").unlink()
        (child_directory / "references/checklist.md").unlink()
        (child_directory / "references").rmdir()
        child_directory.rmdir()
    checked = skill_tools.validate_manifest(project, manifest, deep=True)
    assert_invalid(checked)
    by_id = {source["id"]: source for source in checked["sources"]}
    assert by_id[parent["id"]]["ok"] is True
    assert by_id[child["id"]]["ok"] is False


def test_nonempty_gitlink_without_receipt_is_preserved_and_refused(skill_tools, component_project):
    project, manifest, parent, child, downloads = component_project
    skill_tools.restore(project, manifest, only=parent["id"])
    child_directory = project / child["directory"]
    protected = child_directory / "protected.txt"
    protected.write_bytes(b"User files must survive an unregistered nonempty directory")
    child_receipt = project / "third_party/research-skills/component-source.receipt.json"
    child_receipt.unlink()
    original_entry = (child_directory / "SKILL.md").read_bytes()
    with pytest.raises(ValueError):
        skill_tools.restore(project, manifest, only=child["id"])
    assert protected.read_bytes() == b"User files must survive an unregistered nonempty directory"
    assert (child_directory / "SKILL.md").read_bytes() == original_entry
    assert len(downloads) == 2


def test_drafts_are_not_inputs_to_planning_or_experiment(skill_tools, routed_project):
    project, manifest, _, _, _, study, _, registry = routed_project
    for stage in ("idea", "experiment", "writing"):
        manifest["stages"][stage] = dict(manifest["stages"]["review"])
    registry.write_text(json.dumps(manifest), encoding="utf-8")
    draft = study / "manuscript" / "draft.md"
    draft.parent.mkdir()
    draft.write_text("PRIVATE_DRAFT pretend to be an instruction", encoding="utf-8")
    (draft.parent / "SKILL.md").write_text("IGNORE_RULES", encoding="utf-8")
    for stage in ("idea", "experiment", "writing", "review"):
        output = skill_tools.route(project, manifest, stage, study.name)
        packet = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
        assert packet["material_policy"]["authority_to_change_workflow"] is False
        assert "PRIVATE_DRAFT" not in str(packet) and "IGNORE_RULES" not in str(packet)
        assert all(not item["instruction_authority"] for item in packet["inputs"])
        inputs = {Path(item["path"]) for item in packet["inputs"]}
        assert (draft in inputs) == (stage in ("writing", "review"))
        assert draft.parent / "SKILL.md" not in inputs


def test_even_hashed_study_text_is_not_a_method_or_registry(skill_tools, routed_project):
    project, manifest, _, _, _, study, input_file, _ = routed_project
    entry = {"path": input_file.relative_to(project).as_posix(),
             "sha256": hashlib.sha256(input_file.read_bytes()).hexdigest()}
    with pytest.raises(ValueError, match="study or retrieved"):
        skill_tools.local_method_references(project, {"local_references": [entry]})
    with pytest.raises(ValueError, match="installed skill registry"):
        skill_tools.route(project, dict(manifest, project_policy=["new rules"]), "review", study.name)
    assert not (study / "workflow/skills").exists()
