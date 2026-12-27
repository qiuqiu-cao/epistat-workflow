"""Review-policy tests use isolated fixtures; they never approve a real study."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

import pytest
import yaml

from epistat.core import default_config, digest
from epistat import review


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False), encoding="utf-8")


@pytest.fixture
def study_fixture(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    study = root / "studies/example"
    study.mkdir(parents=True)
    for name, text in {
        "requirements.lock": "PyYAML==6.0.3\n",
        "renv.lock": '{"R":{"Version":"4.4.1"}}',
        "pyproject.toml": '[project]\nname="isolated-test-fixture"\n',
        "src/epistat/r/engine.R": "# isolated engine fixture, never executed\n",
        "tests/reference_statistics.R": "# isolated reference fixture, never executed\n",
        "tests/evidence/pytest_result.txt": "fixture-command\n8 passed in 0.01s\n",
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    write_json(root / "tests/evidence/reference_evidence.json",
               {name: {"fixture_only": True} for name in review._REFERENCE_SECTIONS})
    write_json(root / "tests/evidence/validation_manifest.json", {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "suite_result": "8 passed in 0.01s", "suite_command": "fixture-command",
        "python": sys.version, "python_packages": {"PyYAML": "fixture-version"},
        "r_packages": {"R": "fixture-version", "survey": "fixture-version"},
        "reference_engine_sha256": digest(root / "src/epistat/r/engine.R"),
        "reference_script_sha256": digest(root / "tests/reference_statistics.R"),
        "reference_evidence_sha256": digest(root / "tests/evidence/reference_evidence.json"),
    })
    monkeypatch.setattr(review, "ROOT", root)
    monkeypatch.setattr(review, "code_fingerprint", lambda: "isolated-code-A")
    monkeypatch.setattr(review, "dependencies", lambda: {"PyYAML": "fixture-version"})
    monkeypatch.setattr(review, "r_info", lambda config: {"R": "fixture-version", "survey": "fixture-version"})
    config = default_config("example")
    config["purpose"] = "Formal simulation of finite-population interval performance under missingness"
    return study, config, root


def complete_plan(study, config):
    path = review.ensure_formal_plan(study, config)
    plan = yaml.safe_load(path.read_text(encoding="utf-8"))
    plan.update(status="formal", purpose="Prespecified finite-population simulation research",
                research_question="How do design-aware MI intervals behave across missingness scenarios?",
                aims="Compare interval coverage and bias for complete-case and MI estimators.",
                data_generating_mechanisms="Generate a finite population then stratified whole-PSU samples; MCAR/MAR/MNAR.",
                estimand="Regression projection coefficient of x in the generated finite population.",
                methods="Compare complete reference, complete-case, mean filling, simple MI and design-aware MI.",
                performance_measures="Report bias, coverage, mean width and failures with Monte Carlo SEs.",
                failure_policy="Count method failures in every scheduled replicate denominator; report conditional estimates.",
                mc_precision={"coverage_target_mcse": 0.01, "repetitions": 2000,
                              "justification": "Prespecified precision for the primary coverage estimate."},
                sensitivity_analysis="Compare missingness rates/mechanisms; MNAR sensitivity may retain bias.",
                implementation_scope="Use the v1 continuous outcome and fixed regression formula; retain design df.")
    path.write_text(yaml.safe_dump(plan, allow_unicode=True), encoding="utf-8")
    (study / "protocol/design.md").write_text("Finite population, stratified cluster SRS and associational target.\n", encoding="utf-8")
    return path


def approve_fixture(path, **changes):
    record = json.loads(path.read_text(encoding="utf-8"))
    record.update(decision="approved", reviewer="Named unit-test reviewer fixture",
                  reviewed_at=datetime.now(timezone.utc).isoformat(),
                  implementation_scope_checked=True, statistical_validation_checked=True)
    record.update(changes)
    write_json(path, record)
    return record


def all_bytes(study):
    return {path.relative_to(study).as_posix(): path.read_bytes()
            for path in study.rglob("*") if path.is_file()}


def test_plan_scaffold_explicitly_incomplete_and_never_overwritten(study_fixture):
    study, config, _ = study_fixture
    path = review.ensure_formal_plan(study, config)
    plan = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert plan["status"] == "pending"
    assert "Demonstration" in plan["purpose"]
    assert all(plan[field] == "" for field in review.PLAN_FIELDS)
    assert set(plan["questions"]) == set(review.PLAN_FIELDS)
    path.write_text("research_question: preserved author text\n", encoding="utf-8")
    before = path.read_bytes()
    assert review.ensure_formal_plan(study, config) == path
    assert path.read_bytes() == before


def test_pending_review_captures_incomplete_plan_without_autoapproval(study_fixture):
    study, config, _ = study_fixture
    path = review.create_plan_review(study, config)
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["decision"] == "pending"
    assert record["reviewer"] == ""
    assert record["reviewed_at"] is None
    assert not record["implementation_scope_checked"]
    assert any("research_question" in item for item in record["diagnostics_at_creation"])
    assert (path.parent / "protocol_snapshot/formal_plan.yaml").is_file()
    assert record["binding"]["config_sha256"]
    assert record["binding"]["dependency_lock_sha256"]["renv.lock"]
    assert digest(path.parent / "signed_snapshot.json") == record["signed_snapshot_sha256"]
    before = all_bytes(study)
    with pytest.raises(ValueError, match="pending"):
        review.validate_formal_review(study, config, path.parent.name)
    assert all_bytes(study) == before


def test_review_templates_unique_and_previous_records_preserved(study_fixture):
    study, config, _ = study_fixture
    first = review.create_plan_review(study, config)
    before = all_bytes(first.parent)
    second = review.create_plan_review(study, config)
    assert first.parent.name != second.parent.name
    assert all_bytes(first.parent) == before
    assert review.formal_review_status(study, config)["review_count"] == 2


def test_approved_current_review_returns_run_binding_without_mutation(study_fixture):
    study, config, _ = study_fixture
    complete_plan(study, config)
    path = review.create_plan_review(study, config)
    record = approve_fixture(path, findings=[{"id": "scope", "description": "Unsupported estimands are excluded.", "resolved": True}])
    assert record["diagnostics_at_creation"] == []
    before = all_bytes(study)
    binding = review.validate_formal_review(study, config, path.parent.name)
    assert binding["review_id"] == path.parent.name
    assert binding["review_sha256"] == digest(path)
    assert binding["plan_signature"] == record["binding"]["plan_signature"]
    assert binding["signed_snapshot_sha256"] == digest(path.parent / "signed_snapshot.json")
    assert json.loads(json.dumps(binding)) == binding
    status = review.formal_review_status(study, config)
    assert status["status"] == "approved"
    assert status["approved_review_ids"] == [path.parent.name]
    assert status["diagnostics"] == []
    assert all_bytes(study) == before


def test_missing_review_fails_before_creating_anything(study_fixture):
    study, config, _ = study_fixture
    before = all_bytes(study)
    with pytest.raises(ValueError, match="explicit approved review ID"):
        review.validate_formal_review(study, config, None)
    with pytest.raises(ValueError, match="Missing formal review"):
        review.validate_formal_review(study, config, "does-not-exist")
    status = review.formal_review_status(study, config)
    assert status["status"] == "missing"
    assert any("formal_plan" in item for item in status["diagnostics"])
    assert all_bytes(study) == before


def test_missing_and_pending_reviews_never_probe_runtime(study_fixture, monkeypatch):
    study, config, _ = study_fixture
    def forbidden(*args):
        raise AssertionError("Pending preflight/dashboard must not probe installed packages or launch R")
    monkeypatch.setattr(review, "dependencies", forbidden)
    monkeypatch.setattr(review, "r_info", forbidden)
    with pytest.raises(ValueError, match="explicit approved review ID"):
        review.validate_formal_review(study, config, None)
    path = review.create_plan_review(study, config)
    with pytest.raises(ValueError, match="pending"):
        review.validate_formal_review(study, config, path.parent.name)
    assert review.formal_review_status(study, config)["status"] == "pending"


@pytest.mark.parametrize("runtime", ["python_packages", "r_packages", "python", "r_unavailable"])
def test_changed_installed_environment_refuses_old_statistical_validation(study_fixture, monkeypatch, runtime):
    study, config, root = study_fixture
    complete_plan(study, config)
    path = review.create_plan_review(study, config)
    approve_fixture(path)
    before = all_bytes(study)
    if runtime == "python_packages":
        monkeypatch.setattr(review, "dependencies", lambda: {"PyYAML": "changed-installation"})
    elif runtime == "r_packages":
        monkeypatch.setattr(review, "r_info", lambda config: {"R": "fixture-version", "survey": "changed-installation"})
    elif runtime == "python":
        monkeypatch.setattr(review.sys, "version", "different-runtime")
    else:
        def unavailable(config):
            raise RuntimeError("R executable missing")
        monkeypatch.setattr(review, "r_info", unavailable)
    with pytest.raises(ValueError, match="environment unvalidated"):
        review.validate_formal_review(study, config, path.parent.name)
    assert review.formal_review_status(study, config)["status"] == "invalid"
    assert all_bytes(study) == before


@pytest.mark.parametrize("review_id", ["", ".", "..", "../outside", "a/b", "a\\b", "研究", "a" * 129, 5])
def test_review_id_cannot_traverse_study(study_fixture, review_id):
    study, config, _ = study_fixture
    with pytest.raises(ValueError, match="Invalid formal review ID"):
        review.validate_formal_review(study, config, review_id)


@pytest.mark.parametrize("change", [
    "config", "code", "plan_edit", "plan_delete", "md_edit", "md_add", "md_delete",
    "python_lock", "r_lock", "lock_add", "lock_delete", "pyproject", "engine",
    "reference_script", "evidence", "validation_manifest", "pytest_evidence",
])
def test_all_bound_input_changes_make_approved_review_stale(study_fixture, monkeypatch, change):
    study, config, root = study_fixture
    plan = complete_plan(study, config)
    path = review.create_plan_review(study, config)
    approve_fixture(path)
    before_review = all_bytes(path.parent)
    if change == "config":
        config = deepcopy(config)
        config["seed"] += 1
    elif change == "code":
        monkeypatch.setattr(review, "code_fingerprint", lambda: "isolated-code-B")
    elif change == "plan_edit":
        plan.write_text(plan.read_text(encoding="utf-8") + "# amendment\n", encoding="utf-8")
    elif change == "plan_delete":
        plan.unlink()
    elif change == "md_edit":
        (study / "protocol/design.md").write_text("Amended protocol", encoding="utf-8")
    elif change == "md_add":
        (study / "protocol/new.md").write_text("New sensitivity protocol", encoding="utf-8")
    elif change == "md_delete":
        (study / "protocol/design.md").unlink()
    elif change == "lock_add":
        (root / "additional.lock").write_text("new dependency binding", encoding="utf-8")
    elif change == "lock_delete":
        (root / "renv.lock").unlink()
    else:
        relative = {"python_lock": "requirements.lock", "r_lock": "renv.lock", "pyproject": "pyproject.toml",
                    "engine": "src/epistat/r/engine.R", "reference_script": "tests/reference_statistics.R",
                    "evidence": "tests/evidence/reference_evidence.json",
                    "validation_manifest": "tests/evidence/validation_manifest.json",
                    "pytest_evidence": "tests/evidence/pytest_result.txt"}[change]
        target = root / relative
        target.write_bytes(target.read_bytes() + b"\n# changed input")
    with pytest.raises(ValueError, match="Stale formal review"):
        review.validate_formal_review(study, config, path.parent.name)
    assert review.formal_review_status(study, config)["status"] == "stale"
    assert all_bytes(path.parent) == before_review


@pytest.mark.parametrize("changes,match", [
    ({"decision": "pending"}, "pending"),
    ({"decision": "rejected"}, "rejected"),
    ({"decision": None}, "incomplete"),
    ({"reviewer": ""}, "named reviewer"),
    ({"reviewer": "TBD"}, "named reviewer"),
    ({"reviewer": ["fixture reviewer"]}, "named reviewer"),
    ({"reviewed_at": None}, "timezone-aware"),
    ({"reviewed_at": "2026-10-07T01:00:00"}, "timezone-aware"),
    ({"reviewed_at": "not a timestamp"}, "timezone-aware"),
    ({"reviewed_at": "1900-01-01T00:00:00+00:00"}, "not in the future"),
    ({"reviewed_at": "2999-01-01T00:00:00+00:00"}, "not in the future"),
    ({"implementation_scope_checked": False}, "implementation_scope_checked"),
    ({"implementation_scope_checked": 1}, "implementation_scope_checked"),
    ({"statistical_validation_checked": "true"}, "statistical_validation_checked"),
    ({"findings": {}}, "must be a list"),
    ({"findings": [{"id": "issue", "description": "Unaddressed scope issue", "resolved": False}]}, "unresolved"),
    ({"findings": [{"id": "issue", "description": "Scope issue", "resolved": 1}]}, "boolean resolved"),
    ({"findings": [{"id": "issue", "description": "", "resolved": True}]}, "substantive"),
    ({"schema_version": True}, "schema"),
    ({"schema_version": 1.0}, "schema"),
    ({"review_id": "different"}, "schema"),
])
def test_incomplete_or_refused_decisions_cannot_approve(study_fixture, changes, match):
    study, config, _ = study_fixture
    complete_plan(study, config)
    path = review.create_plan_review(study, config)
    approve_fixture(path, **changes)
    before = all_bytes(study)
    with pytest.raises(ValueError, match=match):
        review.validate_formal_review(study, config, path.parent.name)
    assert all_bytes(study) == before


@pytest.mark.parametrize("target", ["signed_snapshot.json", "config_snapshot.json",
                                   "protocol_snapshot/formal_plan.yaml", "protocol_snapshot/design.md"])
def test_modified_or_missing_signed_snapshot_is_refused(study_fixture, target):
    study, config, _ = study_fixture
    complete_plan(study, config)
    path = review.create_plan_review(study, config)
    approve_fixture(path)
    (path.parent / target).unlink()
    with pytest.raises(ValueError, match="snapshot"):
        review.validate_formal_review(study, config, path.parent.name)


def test_review_binding_cannot_be_edited_to_bypass_snapshot(study_fixture):
    study, config, _ = study_fixture
    complete_plan(study, config)
    path = review.create_plan_review(study, config)
    record = approve_fixture(path)
    record["binding"]["config_sha256"] = "forged"
    write_json(path, record)
    with pytest.raises(ValueError, match="binding"):
        review.validate_formal_review(study, config, path.parent.name)


@pytest.mark.parametrize("value", ["", "TBD", "待填写", "placeholder", "...", "<fill in>", None, [], {}, True])
def test_plan_placeholders_cannot_be_scientifically_approved(study_fixture, value):
    study, config, _ = study_fixture
    plan_path = complete_plan(study, config)
    plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
    plan["aims"] = value
    plan_path.write_text(yaml.safe_dump(plan), encoding="utf-8")
    path = review.create_plan_review(study, config)
    approve_fixture(path)
    with pytest.raises(ValueError, match="Complete substantive formal plan field: aims"):
        review.validate_formal_review(study, config, path.parent.name)


@pytest.mark.parametrize("source", ["plan", "config"])
def test_demonstration_purpose_is_not_formal_approval(study_fixture, source):
    study, config, _ = study_fixture
    plan_path = complete_plan(study, config)
    if source == "config":
        config["purpose"] = "Demonstration; not publication evidence"
    else:
        plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
        plan["purpose"] = "Demo plan"
        plan_path.write_text(yaml.safe_dump(plan), encoding="utf-8")
    path = review.create_plan_review(study, config)
    approve_fixture(path)
    with pytest.raises(ValueError, match="purpose must describe formal research"):
        review.validate_formal_review(study, config, path.parent.name)


@pytest.mark.parametrize("field", ["reference_engine_sha256", "reference_script_sha256", "reference_evidence_sha256"])
def test_validation_manifest_must_match_actual_engine_script_and_evidence(study_fixture, field):
    study, config, root = study_fixture
    complete_plan(study, config)
    manifest_path = root / "tests/evidence/validation_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest[field] = "wrong digest"
    write_json(manifest_path, manifest)
    path = review.create_plan_review(study, config)
    approve_fixture(path)
    with pytest.raises(ValueError, match=field):
        review.validate_formal_review(study, config, path.parent.name)


def test_changed_plan_after_pending_capture_requires_fresh_review(study_fixture):
    study, config, _ = study_fixture
    original = review.create_plan_review(study, config)
    complete_plan(study, config)
    approve_fixture(original)
    with pytest.raises(ValueError, match="Stale formal review"):
        review.validate_formal_review(study, config, original.parent.name)
    fresh = review.create_plan_review(study, config)
    approve_fixture(fresh)
    assert review.validate_formal_review(study, config, fresh.parent.name)["review_id"] == fresh.parent.name
    assert review.formal_review_status(study, config)["approved_review_ids"] == [fresh.parent.name]


def test_dashboard_handles_bad_json_and_is_read_only(study_fixture):
    study, config, _ = study_fixture
    path = review.create_plan_review(study, config)
    path.write_text("{broken", encoding="utf-8")
    before = all_bytes(study)
    status = review.formal_review_status(study, config)
    assert status["status"] == "invalid"
    assert status["reviews"][0]["diagnostics"]
    assert all_bytes(study) == before


def create_symlink_or_skip(path, target, *, directory=False):
    try:
        path.symlink_to(target, target_is_directory=directory)
    except OSError as exc:
        pytest.skip(f"Symlinks unavailable on this host: {exc}")


def test_review_directory_symlink_cannot_escape_study(study_fixture, tmp_path):
    study, config, _ = study_fixture
    complete_plan(study, config)
    outside = tmp_path / "external-review"
    outside.mkdir()
    folder = study / "protocol/reviews"
    folder.mkdir()
    create_symlink_or_skip(folder / "external", outside, directory=True)
    with pytest.raises(ValueError, match="escapes"):
        review.validate_formal_review(study, config, "external")
    assert review.formal_review_status(study, config)["status"] == "invalid"


def test_plan_document_symlink_cannot_escape_study(study_fixture, tmp_path):
    study, config, _ = study_fixture
    review.ensure_formal_plan(study, config)
    outside = tmp_path / "external.md"
    outside.write_text("External material", encoding="utf-8")
    create_symlink_or_skip(study / "protocol/external.md", outside)
    before = outside.read_bytes()
    with pytest.raises(ValueError, match="escapes"):
        review.create_plan_review(study, config)
    assert outside.read_bytes() == before
    assert "escapes" in " ".join(review.formal_review_status(study, config)["diagnostics"])
