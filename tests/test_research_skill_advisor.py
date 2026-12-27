"""Task-fact routing is planned and bounded; it cannot execute skills or approve science."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


STAGED = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def advisor():
    return load("advisor_under_test", STAGED / "scripts/research_skill_advisor.py")


@pytest.fixture
def fixture_project(tmp_path):
    project = tmp_path / "project"
    catalog = json.loads((STAGED / "config/research_skill_advisor.json").read_text(encoding="utf-8"))
    for item in catalog["skills"]:
        skill = tmp_path / "codex/skills" / item["relative_skill_path"]
        skill.parent.mkdir(parents=True, exist_ok=True)
        # Synthetic file records, for isolated tests only.
        skill.write_text("# Fixture " + item["id"] + "\n", encoding="utf-8")
        item["expected_sha256"] = hashlib.sha256(skill.read_bytes()).hexdigest()
    (project / "config").mkdir(parents=True)
    (project / "config/research_skill_advisor.json").write_text(json.dumps(catalog), encoding="utf-8")
    (project / "studies/example/config").mkdir(parents=True)
    (project / "studies/example/config/study.yaml").write_text("seed: 1\n", encoding="utf-8")
    return project, catalog, tmp_path / "codex/skills"


def test_no_facts_recommends_nothing(advisor, fixture_project):
    project, _, root = fixture_project
    result = advisor.recommend(project, "review", root=root)
    assert result["suggestions"] == []
    assert result["execution_status"] == "planned"
    assert result["scientific_review_status"] == "UNVERIFIED"


def test_multiple_facts_match_specific_distinct_needs(advisor, fixture_project):
    project, _, root = fixture_project
    result = advisor.recommend(project, "review", ["citation_verification", "statistics_review"], root=root)
    assert [x["id"] for x in result["suggestions"]] == ["reference-audit-skill", "statistics-review-skill"]
    assert all(x["status"] == "available" and x["role"] == "complementary" for x in result["suggestions"])
    assert all(x["reason"] and x["boundary"] and x["planned_output"] and x["deduplication"] for x in result["suggestions"])


def test_same_fact_does_not_match_an_unrelated_stage(advisor, fixture_project):
    project, _, root = fixture_project
    assert advisor.recommend(project, "idea", ["citation_verification"], root=root)["suggestions"] == []


def test_repeated_fact_does_not_repeat_the_skill(advisor, fixture_project):
    project, _, root = fixture_project
    result = advisor.recommend(project, "review", ["statistics_review", "statistics_review"], root=root)
    assert result["facts"] == ["statistics_review"]
    assert len(result["suggestions"]) == 1


@pytest.mark.parametrize("fact", ["free text request", "unknown_fact", "", "../foo"])
def test_unknown_fact_is_rejected(advisor, fixture_project, fact):
    project, _, root = fixture_project
    with pytest.raises(ValueError, match="Unknown task fact"):
        advisor.recommend(project, "review", [fact], root=root)


def test_missing_skill_is_disclosed_without_automatic_fallback(advisor, fixture_project):
    project, _, root = fixture_project
    (root / "statistics-review-skill/SKILL.md").unlink()
    item = advisor.recommend(project, "review", ["statistics_review"], root=root)["suggestions"][0]
    assert item["status"] == "missing" and item["observed_sha256"] is None
    assert item["recommendation"] == "unavailable_do_not_auto_use"


def test_changed_skill_is_disclosed_without_trusting_new_bytes(advisor, fixture_project):
    project, _, root = fixture_project
    (root / "statistics-review-skill/SKILL.md").write_text("modified", encoding="utf-8")
    item = advisor.recommend(project, "review", ["statistics_review"], root=root)["suggestions"][0]
    assert item["status"] == "changed" and item["observed_sha256"] != item["expected_sha256"]
    assert item["recommendation"] == "unavailable_do_not_auto_use"


@pytest.mark.parametrize("mutation", ["path_escape", "wrong_role", "unverified_pin", "duplicate_id"])
def test_tampered_catalog_is_rejected(advisor, fixture_project, mutation):
    project, catalog, root = fixture_project
    if mutation == "path_escape":
        catalog["skills"][0]["relative_skill_path"] = "../outside/SKILL.md"
    elif mutation == "wrong_role":
        catalog["skills"][0]["role"] = "primary"
    elif mutation == "unverified_pin":
        catalog["skills"][0]["expected_sha256"] = "unknown"
    else:
        catalog["skills"].append(catalog["skills"][0].copy())
    (project / "config/research_skill_advisor.json").write_text(json.dumps(catalog), encoding="utf-8")
    with pytest.raises(ValueError):
        advisor.recommend(project, "review", ["citation_verification"], root=root)


def test_no_execution_or_scientific_status_upgrade(advisor, fixture_project):
    project, _, root = fixture_project
    sentinel = project / "sensitive_private.txt"
    sentinel.write_text("CONFIDENTIAL_CONTENT_147", encoding="utf-8")
    result = advisor.recommend(project, "review", ["claim_verification"], root=root)
    assert not result["automatic_execution"] and result["completion_effect"] == "none"
    assert result["suggestions"][0]["content_review"] == "not_asserted"
    assert "CONFIDENTIAL_CONTENT_147" not in json.dumps(result)
    assert sentinel.read_text(encoding="utf-8") == "CONFIDENTIAL_CONTENT_147"


def test_fact_list_reports_stage_and_purpose_without_selection(advisor, fixture_project):
    project, _, _ = fixture_project
    facts = advisor.available_facts(project)
    assert len(facts) >= 10
    entry = next(x for x in facts if x["fact"] == "statistics_review")
    assert "review" in entry["stages"] and entry["purposes"]


@pytest.fixture
def routed(fixture_project, monkeypatch):
    project, _, root = fixture_project
    monkeypatch.setenv("CODEX_HOME", str(root.parent))
    monkeypatch.syspath_prepend(str(STAGED / "scripts"))
    source = project / "third_party/research-skills/test-source/README.md"
    source.parent.mkdir(parents=True)
    source.write_text("Reference file, not execution.\n", encoding="utf-8")
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    record = {"id": "test-source", "repo": "example/reference", "commit": "a" * 40,
              "archive_sha256": "b" * 64, "directory": "third_party/research-skills/test-source",
              "entries": ["README.md"]}
    receipt = {"commit": record["commit"], "archive_sha256": record["archive_sha256"], "files": {"README.md": source_sha}}
    (source.parent.parent / "test-source.receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    manifest = {"sources": [record], "project_policy": ["no automatic execution"],
                "stages": {"review": {"title": "Review", "goal": "Inspect evidence", "deliverables": ["review"],
                                      "checks": ["preserve unknowns"],
                                      "sources": [{"id": "test-source", "entries": ["README.md"], "role": "primary"}]}}}
    (project / "config/research_skills.json").write_text(json.dumps(manifest), encoding="utf-8")
    return load("route_under_test", STAGED / "scripts/research_skills.py"), project, manifest


def test_existing_route_works_without_advisor_registry(routed):
    tool, project, manifest = routed
    (project / "config/research_skill_advisor.json").unlink()
    p = tool.route(project, manifest, "review", "example")
    packet = json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))
    assert "skill_advisor" not in packet and packet["execution_status"] == "planned"


def test_route_attaches_explicit_fact_recommendation_and_hash(routed):
    tool, project, manifest = routed
    p = tool.route(project, manifest, "review", "example", facts=["statistics_review"])
    packet = json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))
    assert packet["skill_advisor"]["suggestions"][0]["status"] == "available"
    assert packet["skill_advisor"]["registry_sha256"] == hashlib.sha256((project / "config/research_skill_advisor.json").read_bytes()).hexdigest()
    assert packet["scientific_review_status"] == "UNVERIFIED"
    assert "statistics-review-skill" in p.read_text(encoding="utf-8")


def test_route_validates_fact_before_any_packet_is_created(routed):
    tool, project, manifest = routed
    with pytest.raises(ValueError, match="Unknown task fact"):
        tool.route(project, manifest, "review", "example", facts=["invented"])
    assert not (project / "studies/example/workflow/skills").exists()


def test_route_binds_specific_study_json_and_excludes_volatile_and_raw(routed):
    tool, project, manifest = routed
    study = project / "studies/example"
    for name in ["protocol/completed_cycle.json", "protocol/initial_pool.json", "protocol/skill_usage.json",
                 "literature/evidence_registry.json", "protocol/unlisted.json", "workflow/latest.json", "data/raw/private.json"]:
        path = study / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")
    packet_path = tool.route(project, manifest, "review", "example")
    packet = json.loads(packet_path.with_suffix(".json").read_text(encoding="utf-8"))
    present = {Path(x["path"]).relative_to(study).as_posix() for x in packet["inputs"]}
    assert {"protocol/completed_cycle.json", "protocol/initial_pool.json", "protocol/skill_usage.json", "literature/evidence_registry.json"} <= present
    assert not {"protocol/unlisted.json", "workflow/latest.json", "data/raw/private.json"} & present


def test_route_missing_advisor_registry_fails_before_writing(routed):
    tool, project, manifest = routed
    (project / "config/research_skill_advisor.json").unlink()
    with pytest.raises(ValueError, match="registry"):
        tool.route(project, manifest, "review", "example", facts=["statistics_review"])
    assert not (project / "studies/example/workflow/skills").exists()


def directory_link(link, target):
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip("Directory symlink creation unavailable on this platform/account: " + str(exc))


@pytest.mark.parametrize("linked_component", ["workflow", "skills"])
def test_route_rejects_existing_output_directory_symlink_before_writing(routed, tmp_path, linked_component):
    tool, project, manifest = routed
    study = project / "studies/example"
    outside = tmp_path / "outside_output"
    outside.mkdir()
    marker = outside / "keep.txt"
    marker.write_text("unchanged", encoding="utf-8")
    link = study / "workflow"
    if linked_component == "skills":
        link.mkdir()
        link = link / "skills"
    directory_link(link, outside)
    with pytest.raises(ValueError, match="symlink or junction"):
        tool.route(project, manifest, "review", "example")
    assert sorted(p.name for p in outside.iterdir()) == ["keep.txt"]
    assert marker.read_text(encoding="utf-8") == "unchanged"


@pytest.mark.parametrize("destination", ["other_study", "outside_project"])
def test_route_rejects_study_symlink_even_when_it_points_to_another_study(routed, tmp_path, destination):
    tool, project, manifest = routed
    target = project / "studies/example" if destination == "other_study" else tmp_path / "outside_study"
    target.mkdir(exist_ok=True)
    alias = project / "studies/alias"
    directory_link(alias, target)
    with pytest.raises(ValueError, match="symlink or junction"):
        tool.route(project, manifest, "review", "alias")
    assert not (target / "workflow/skills").exists()


def test_route_rejects_redirected_studies_root(routed, tmp_path):
    tool, _, _ = routed
    alternative_project = tmp_path / "other_project"
    alternative_project.mkdir()
    target = tmp_path / "external_studies"
    target.mkdir()
    directory_link(alternative_project / "studies", target)
    output = alternative_project / "studies/example/workflow/skills/fixed_review"
    with pytest.raises(ValueError, match="symlink or junction"):
        tool._route_output_boundary(alternative_project, "example", output)
    assert list(target.iterdir()) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows junction regression")
def test_route_rejects_existing_windows_junction_without_touching_target(routed, tmp_path):
    tool, project, manifest = routed
    study = project / "studies/example"
    workflow = study / "workflow"
    workflow.mkdir()
    target = tmp_path / "junction_target"
    target.mkdir()
    marker = target / "keep.txt"
    marker.write_text("unchanged", encoding="utf-8")
    link = workflow / "skills"
    result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                            capture_output=True, text=True)
    if result.returncode != 0 or not link.is_junction():
        pytest.skip("Windows junction creation unavailable: " + result.stderr)
    with pytest.raises(ValueError, match="symlink or junction"):
        tool.route(project, manifest, "review", "example")
    assert sorted(p.name for p in target.iterdir()) == ["keep.txt"]
    assert marker.read_text(encoding="utf-8") == "unchanged"


def test_route_rechecks_new_output_before_creating_any_packet_file(routed, tmp_path, monkeypatch):
    tool, project, manifest = routed
    outside = tmp_path / "swap_target"
    outside.mkdir()
    original = tool._route_output_boundary
    swapped = []
    def swap_after_directory_creation(project_, study_, output):
        original(project_, study_, output)
        if output.is_dir() and not swapped:
            # Only the test's newly created empty directory is removed; no
            # recursive deletion or pre-existing material is touched.
            output.rmdir()
            directory_link(output, outside)
            swapped.append(True)
            original(project_, study_, output)
    monkeypatch.setattr(tool, "_route_output_boundary", swap_after_directory_creation)
    with pytest.raises(ValueError, match="symlink or junction"):
        tool.route(project, manifest, "review", "example")
    assert swapped and list(outside.iterdir()) == []


def test_route_existing_final_directory_is_not_overwritten(routed, monkeypatch):
    from datetime import datetime as RealDateTime, timezone
    tool, project, manifest = routed
    instant = RealDateTime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
    class FixedDateTime:
        @staticmethod
        def now(tz=None):
            return instant
    monkeypatch.setattr(tool, "datetime", FixedDateTime)
    target = project / "studies/example/workflow/skills/20261110T120000000000Z_review"
    target.mkdir(parents=True)
    marker = target / "packet.json"
    marker.write_text("unchanged", encoding="utf-8")
    with pytest.raises(FileExistsError):
        tool.route(project, manifest, "review", "example")
    assert marker.read_text(encoding="utf-8") == "unchanged"
    assert not (target / "packet.md").exists()


def test_route_rejects_existing_final_directory_symlink(routed, tmp_path, monkeypatch):
    from datetime import datetime as RealDateTime, timezone
    tool, project, manifest = routed
    class FixedDateTime:
        @staticmethod
        def now(tz=None):
            return RealDateTime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(tool, "datetime", FixedDateTime)
    parent = project / "studies/example/workflow/skills"
    parent.mkdir(parents=True)
    outside = tmp_path / "existing_packet_target"
    outside.mkdir()
    marker = outside / "keep.txt"
    marker.write_text("unchanged", encoding="utf-8")
    directory_link(parent / "20261110T120000000000Z_review", outside)
    with pytest.raises(ValueError, match="symlink or junction"):
        tool.route(project, manifest, "review", "example")
    assert sorted(p.name for p in outside.iterdir()) == ["keep.txt"]
    assert marker.read_text(encoding="utf-8") == "unchanged"


def test_route_rejects_non_directory_output_parent_without_overwriting(routed):
    tool, project, manifest = routed
    parent = project / "studies/example/workflow"
    parent.write_text("do not replace", encoding="utf-8")
    with pytest.raises(ValueError, match="not a directory"):
        tool.route(project, manifest, "review", "example")
    assert parent.read_text(encoding="utf-8") == "do not replace"


def test_claim_verification_adaptation_is_explicit_in_real_catalog_and_packet(routed):
    tool, project, manifest = routed
    packet_path = tool.route(project, manifest, "review", "example", facts=["claim_verification"])
    packet = json.loads(packet_path.with_suffix(".json").read_text(encoding="utf-8"))
    item = packet["skill_advisor"]["suggestions"][0]
    boundary = item["boundary"]
    for phrase in ["日期缺失保持未知", "不推定最近年份", "不机械采用统一±10%", "四舍五入", "等值单位换算", "不一律判错", "不等于论断受支持"]:
        assert phrase in boundary
        assert phrase in packet_path.read_text(encoding="utf-8")
    assert item["execution_status"] == "planned" and item["content_review"] == "not_asserted"
