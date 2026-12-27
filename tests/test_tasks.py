"""Task lifecycle tests use isolated studies, never approve a real protocol."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from epistat import core, tasks


@pytest.fixture
def study(tmp_path, monkeypatch):
    root = tmp_path / "workspace中文"
    study = root / "studies/example"
    study.mkdir(parents=True)
    (study / "protocol").mkdir()
    (study / "protocol/plan.md").write_text("original protocol", encoding="utf-8")
    (study / "input.txt").write_text("actual input", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs/shared_method.md").write_text("fixed borrowed method", encoding="utf-8")
    monkeypatch.setattr(core, "ROOT", root)
    return study


def spec(key="first", *, deps=None, targets=None, inputs=None):
    return {"id": key, "role": "literature", "goal": "Audit exact literature evidence positions",
            "depends_on": deps or [], "acceptance": ["Source positions are verified"],
            "inputs": ["input.txt"] if inputs is None else inputs,
            "targets": ["protocol/plan.md"] if targets is None else targets}


def plan(study, specs=None, **kwargs):
    return tasks.plan_tasks(study, specs or [spec()], **kwargs)


def active(study, key="first", actor="worker-one"):
    ledger = tasks.task_start(study, key, actor)
    return ledger["tasks"][key]["attempts"][-1]


def submit(study, key="first", actor="worker-one", target="protocol/plan.md", text="reviewed candidate", **kwargs):
    status = tasks.task_status(study)
    output_dir = Path(status["tasks"][key]["attempts"][-1]["output_dir"])
    (output_dir / "candidate.md").write_text(text, encoding="utf-8")
    return tasks.task_submit(study, key, actor, [{"path": "candidate.md", "target": target}],
                             ["Read actual inputs and prepared candidate"], **kwargs)


def checks(passed=True):
    return [{"criterion": "Source positions are verified", "passed": passed,
             "evidence": "Independent fixture reviewer checked the candidate against input.txt"}]


def accept(study, key="first", **kwargs):
    return tasks.task_review(study, key, "independent-review-context", "accept", checks(),
                             coordinator="current_codex", **kwargs)


def test_plan_has_five_roles_without_implying_completed_work(study):
    ledger = tasks.plan_tasks(study)
    assert len(ledger["tasks"]) == 5
    assert set(t["role"] for t in ledger["tasks"].values()) == set(tasks.ROLES)
    assert all(t["state"] == "planned" for t in ledger["tasks"].values())
    assert ledger["scientific_approval"] == "not_automatically_determined"
    assert ledger["formal_review_effect"] == "none"


def test_submission_requires_independent_acceptance_and_coordinator_promotion(study):
    plan(study)
    attempt = active(study)
    assert Path(attempt["output_dir"]).is_relative_to(study / "workflow/tasks/first")
    submitted = submit(study, gaps=["Full-text support remains unread"])
    assert submitted["tasks"]["first"]["state"] == "submitted"
    assert (study / "protocol/plan.md").read_text() == "original protocol"
    with pytest.raises(ValueError, match="independent"):
        tasks.task_review(study, "first", "worker-one", "accept", checks(), coordinator="current_codex")
    with pytest.raises(ValueError, match="coordinator"):
        tasks.task_review(study, "first", "reviewer", "accept", checks(), coordinator="other")
    accepted = accept(study)
    assert (study / "protocol/plan.md").read_text() == "reviewed candidate"
    assert accepted["tasks"]["first"]["state"] == "accepted"
    assert accepted["tasks"]["first"]["unresolved"] == ["Full-text support remains unread"]


def test_downstream_requires_accepted_upstream_not_file_presence(study):
    plan(study, [spec(), spec("second", deps=["first"], targets=[])])
    with pytest.raises(ValueError, match="Dependencies"):
        active(study, "second")
    active(study)
    submit(study)
    with pytest.raises(ValueError, match="Dependencies"):
        active(study, "second")
    accept(study)
    assert active(study, "second")["dependency_attempts"]["first"]


@pytest.mark.parametrize("specs", [
    [spec("first", deps=["missing"])],
    [spec("first", deps=["second"]), spec("second", deps=["first"])],
    [spec(), spec()],
    [{**spec(), "acceptance": []}],
    [{**spec(), "role": "unknown"}],
    [{**spec(), "goal": ""}],
    [{**spec(), "id": "../escape"}],
    [{**spec(), "depends_on": ["first", "first"]}],
    [{**spec(), "targets": ["protocol/plan.md", "protocol/plan.md"]}],
    [{**spec(), "acceptance": ["same", "same"]}],
])
def test_invalid_plans_never_commit(study, specs):
    with pytest.raises(ValueError):
        tasks.plan_tasks(study, specs)
    assert not (study / "workflow/tasks/ledger.json").exists()


@pytest.mark.parametrize("limits", [{"max_running": 4}, {"max_running": 0}, {"max_running": 1.5},
                                     {"max_revision_rounds": 3}, {"max_revision_rounds": True}])
def test_autonomous_limits(study, limits):
    with pytest.raises(ValueError):
        plan(study, **limits)


def test_append_preserves_previous_history_and_cas(study):
    first = plan(study)
    second = tasks.plan_tasks(study, [spec("second", deps=["first"], targets=[])], expected_revision=first["revision"])
    assert len(second["events"]) == 2
    assert set(second["tasks"]) == {"first", "second"}
    with pytest.raises(tasks.TaskConflict, match="revision"):
        tasks.task_start(study, "first", "worker", expected_revision=first["revision"])
    assert tasks.task_status(study)["revision"] == second["revision"]


def test_concurrent_starts_and_worker_limit(study):
    plan(study, [spec(f"task{i}", targets=[]) for i in range(4)])
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda i: tasks.task_start(study, f"task{i}", f"worker{i}"), range(3)))
    assert len({r["revision"] for r in results}) == 3
    with pytest.raises(ValueError, match="limit"):
        active(study, "task3", "worker3")
    assert sum(t["state"] == "running" for t in tasks.task_status(study)["tasks"].values()) == 3


def test_concurrent_submissions_do_not_lose_updates(study):
    plan(study, [spec("first", targets=[]), spec("second", targets=[])])
    for key in ["first", "second"]:
        attempt = active(study, key, key)
        (Path(attempt["output_dir"]) / "candidate.md").write_text(key)
    def worker(key):
        return tasks.task_submit(study, key, key, [{"path": "candidate.md"}], ["Read and audited inputs"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, ["first", "second"]))
    ledger = tasks.task_status(study)
    assert {t["state"] for t in ledger["tasks"].values()} == {"submitted"}
    assert len([e for e in ledger["events"] if e["action"] == "submitted"]) == 2
    assert len({r["revision"] for r in results}) == 2


def test_only_one_of_two_stale_cas_submissions_commits(study):
    plan(study, [spec("first", targets=[]), spec("second", targets=[])])
    for key in ["first", "second"]:
        attempt = active(study, key, key)
        (Path(attempt["output_dir"]) / "candidate.md").write_text(key)
    revision = tasks.task_status(study)["revision"]
    def worker(key):
        try:
            tasks.task_submit(study, key, key, [{"path": "candidate.md"}], ["Audit"], expected_revision=revision)
            return "committed"
        except tasks.TaskConflict:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(worker, ["first", "second"])) == ["committed", "conflict"]


def test_changed_canonical_target_cannot_be_overwritten(study):
    plan(study)
    active(study)
    submit(study)
    (study / "protocol/plan.md").write_text("concurrent user edit")
    with pytest.raises(tasks.TaskConflict, match="target changed"):
        accept(study)
    assert (study / "protocol/plan.md").read_text() == "concurrent user edit"
    task = tasks.task_status(study)["tasks"]["first"]
    assert task["state"] == "stale"
    assert task["reviews"][-1]["decision"] == "promotion_blocked"


def test_multi_file_promotion_preflights_all_targets(study):
    plan(study, [spec(targets=["protocol/plan.md", "new.md"])])
    attempt = active(study)
    output = Path(attempt["output_dir"])
    (output / "one.md").write_text("one")
    (output / "two.md").write_text("two")
    tasks.task_submit(study, "first", "worker-one", [
        {"path": "one.md", "target": "protocol/plan.md"}, {"path": "two.md", "target": "new.md"}], ["Audit"])
    (study / "new.md").write_text("external new file")
    with pytest.raises(tasks.TaskConflict):
        accept(study)
    assert (study / "protocol/plan.md").read_text() == "original protocol"


def test_changed_candidate_cannot_be_accepted(study):
    plan(study)
    attempt = active(study)
    submit(study)
    (Path(attempt["output_dir"]) / "candidate.md").write_text("modified after review submission")
    with pytest.raises(tasks.TaskConflict, match="candidate changed"):
        accept(study)
    assert (study / "protocol/plan.md").read_text() == "original protocol"


def test_changed_inputs_stale_running_work_and_prohibit_submission(study):
    plan(study)
    active(study)
    (study / "input.txt").write_text("changed input")
    with pytest.raises(tasks.TaskConflict, match="state=stale"):
        submit(study)
    task = tasks.task_status(study)["tasks"]["first"]
    assert task["state"] == "stale"
    assert task["attempts"][-1]["state"] == "running"  # historical execution state retained


def test_changed_inputs_invalidate_only_related_started_downstream(study):
    plan(study, [spec(), spec("second", deps=["first"], targets=[], inputs=[]),
                 spec("unrelated", targets=[], inputs=[])])
    active(study)
    submit(study)
    accept(study)
    active(study, "second", "second-worker")
    active(study, "unrelated", "unrelated-worker")
    (study / "input.txt").write_text("changed input")
    ledger = tasks.task_status(study)
    assert ledger["tasks"]["first"]["state"] == "stale"
    assert ledger["tasks"]["second"]["state"] == "stale"
    assert ledger["tasks"]["unrelated"]["state"] == "running"


def test_accepted_output_modification_invalidates_acceptance(study):
    plan(study, [spec(targets=[])])
    attempt = active(study)
    submit(study, target=None)
    accept(study)
    (Path(attempt["output_dir"]) / "candidate.md").write_text("edited accepted evidence")
    assert tasks.task_status(study)["tasks"]["first"]["state"] == "stale"


def test_rejection_and_two_revision_round_limit(study):
    plan(study)
    for round_no in range(3):
        active(study)
        submit(study)
        ledger = tasks.task_review(study, "first", "independent", "revise", checks(False),
                                   findings=["Evidence position is missing"])
        task = ledger["tasks"]["first"]
        assert task["revision_rounds"] == min(round_no + 1, 2)
        assert task["state"] == ("revision_requested" if round_no < 2 else "revision_exhausted")
    with pytest.raises(ValueError, match="revision_exhausted"):
        active(study)
    assert (study / "protocol/plan.md").read_text() == "original protocol"


def test_upstream_revision_routes_findings_and_invalidates_downstream(study):
    plan(study, [spec(), spec("second", deps=["first"], targets=[])])
    active(study)
    submit(study)
    accept(study)
    active(study, "second", "second-worker")
    submit(study, "second", "second-worker", target=None)
    ledger = tasks.task_review(study, "second", "independent", "revise", checks(False),
                               findings=["Correct upstream evidence position"], affected_tasks=["first"])
    assert ledger["tasks"]["first"]["state"] == "revision_requested"
    assert ledger["tasks"]["second"]["state"] == "stale"
    assert ledger["tasks"]["first"]["unresolved"] == ["Correct upstream evidence position"]
    active(study)
    submit(study, text="revised")
    accept(study)
    assert active(study, "second", "second-worker")["revision_round"] == 0


def test_reject_records_failure_and_can_be_restarted(study):
    plan(study)
    active(study)
    submit(study)
    rejected = tasks.task_review(study, "first", "independent", "reject", checks(False),
                                 findings=["No usable evidence"])
    assert rejected["tasks"]["first"]["state"] == "failed"
    assert active(study)["attempt_id"] != rejected["tasks"]["first"]["attempts"][-1]["attempt_id"]


def test_interrupted_resume_retains_old_outputs_and_requires_observed_actor_state(study):
    plan(study)
    prior = active(study)
    old_file = Path(prior["output_dir"]) / "checkpoint.md"
    old_file.write_text("preserved unfinished output")
    revision = tasks.task_status(study)["revision"]
    unchanged = tasks.task_resume(study, "first", "worker-one", actor_state="running")
    assert unchanged["revision"] == revision
    resumed = tasks.task_resume(study, "first", "replacement-native-context", actor_state="interrupted")
    attempts = resumed["tasks"]["first"]["attempts"]
    assert len(attempts) == 2
    assert attempts[0]["state"] == "interrupted"
    assert attempts[1]["resumed_from"] == attempts[0]["attempt_id"]
    assert Path(attempts[1]["output_dir"]) != old_file.parent
    assert old_file.read_text() == "preserved unfinished output"
    assert resumed["tasks"]["first"]["state"] == "running"


def test_failed_native_actor_is_recorded_without_false_completion(study):
    plan(study)
    active(study)
    failed = tasks.task_resume(study, "first", "coordinator", actor_state="failed", reason="Native worker crashed")
    assert failed["tasks"]["first"]["state"] == "failed"
    assert failed["tasks"]["first"]["attempts"][-1]["interruption"]["reason"] == "Native worker crashed"


def test_resume_refuses_changed_inputs(study):
    plan(study)
    active(study)
    (study / "input.txt").write_text("changed")
    with pytest.raises(tasks.TaskConflict, match="unchanged"):
        tasks.task_resume(study, "first", "replacement")


def test_skill_use_requires_actual_source_hashes(study):
    plan(study)
    active(study)
    source = study.parents[1] / "docs/shared_method.md"
    with pytest.raises(ValueError, match="actually-read"):
        submit(study, skill_usage={"primary": "borrowed-method"})
    with pytest.raises(tasks.TaskConflict, match="source fingerprint"):
        submit(study, skill_usage={"primary": "borrowed-method", "read_sources": [
            {"path": str(source), "sha256": "wrong"}]})
    result = submit(study, skill_usage={"primary": "borrowed-method", "helpers": [], "read_sources": [
        {"path": str(source), "sha256": core.digest(source), "source_commit": "fixture-pinned"}]})
    assert result["tasks"]["first"]["attempts"][-1]["skill_usage"]["read_sources"][0]["sha256"] == core.digest(source)


@pytest.mark.parametrize("target", ["../escape.md", "data/raw/original.xpt", "runs/past/result.json",
                                     "workflow/tasks/ledger.json"])
def test_target_boundaries(study, target):
    with pytest.raises(ValueError):
        plan(study, [spec(targets=[target])])


def test_inputs_cannot_cross_studies_or_include_task_logs(study):
    other = study.parent / "other/input.txt"
    other.parent.mkdir()
    other.write_text("another private study")
    for input_path in [str(other), "workflow/tasks/ledger.json", "../other/input.txt"]:
        with pytest.raises(ValueError):
            plan(study, [spec(inputs=[input_path])])


def test_worker_cannot_submit_outside_allocated_outputs_or_other_actor(study):
    plan(study)
    active(study)
    with pytest.raises(ValueError, match="escapes"):
        tasks.task_submit(study, "first", "worker-one", [{"path": "../assignment.json"}], ["operation"])
    with pytest.raises(ValueError, match="assigned worker"):
        tasks.task_submit(study, "first", "wrong-worker", [{"path": "candidate.md"}], ["operation"])
    with pytest.raises(ValueError, match="not declared"):
        submit(study, target="undeclared.md")


@pytest.mark.parametrize("review_checks", [[], [{"criterion": "other", "passed": True, "evidence": "test"}],
    [{"criterion": "Source positions are verified", "passed": True, "evidence": ""}],
    [{"criterion": "Source positions are verified", "passed": "true", "evidence": "test"}],
    checks(False)])
def test_review_cannot_accept_without_substantive_complete_checks(study, review_checks):
    plan(study)
    active(study)
    submit(study)
    with pytest.raises(ValueError):
        tasks.task_review(study, "first", "independent", "accept", review_checks, coordinator="current_codex")


def test_routine_logs_leave_protocol_bytes_unchanged(study):
    before = {p.relative_to(study).as_posix(): p.read_bytes() for p in (study / "protocol").rglob("*") if p.is_file()}
    plan(study, [spec(targets=[])])
    active(study)
    submit(study, target=None)
    accept(study)
    after = {p.relative_to(study).as_posix(): p.read_bytes() for p in (study / "protocol").rglob("*") if p.is_file()}
    assert before == after
    assert not list((study / "workflow/tasks").rglob("*.tmp"))


def test_missing_input_refuses_start_without_leaving_running_task(study):
    plan(study, [spec(inputs=["missing.txt"])])
    with pytest.raises(ValueError, match="input is missing"):
        active(study)
    assert tasks.task_status(study)["tasks"]["first"]["state"] == "planned"


def test_corrupt_ledger_refused(study):
    plan(study)
    path = study / "workflow/tasks/ledger.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["schema_version"] = 999
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Unsupported"):
        tasks.task_status(study)


def test_separate_process_submissions_serialize_without_lost_events(study):
    plan(study, [spec("first", targets=[]), spec("second", targets=[])])
    for key in ["first", "second"]:
        attempt = active(study, key, key)
        (Path(attempt["output_dir"]) / "candidate.md").write_text(key)
    code = """import sys
from pathlib import Path
from epistat import core, tasks
study = Path(sys.argv[1])
core.ROOT = study.parents[1]
tasks.task_submit(study, sys.argv[2], sys.argv[2], [{\"path\": \"candidate.md\"}], [\"Actual worker audit\"])
"""
    env = os.environ.copy()
    source = str(Path(tasks.__file__).parents[1])
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    processes = [subprocess.Popen([sys.executable, "-c", code, str(study), key], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for key in ["first", "second"]]
    for process in processes:
        _, err = process.communicate(timeout=30)
        assert process.returncode == 0, err.decode("utf-8", errors="replace")
    ledger = tasks.task_status(study)
    assert {t["state"] for t in ledger["tasks"].values()} == {"submitted"}
    assert len([e for e in ledger["events"] if e["action"] == "submitted"]) == 2


def test_task_can_transform_own_input_without_invalidating_itself(study):
    plan(study, [spec(inputs=["protocol/plan.md"])])
    attempt = active(study)
    original_sha = core.digest(study / "protocol/plan.md")
    submit(study)
    accept(study)
    task = tasks.task_status(study)["tasks"]["first"]
    assert task["state"] == "accepted"
    assert task["attempts"][-1]["inputs_sha256"][str(study / "protocol/plan.md")] == original_sha
    assert task["attempts"][-1]["post_acceptance_inputs_sha256"][str(study / "protocol/plan.md")] != original_sha
    (study / "protocol/plan.md").write_text("later independent modification")
    assert tasks.task_status(study)["tasks"]["first"]["state"] == "stale"


def test_later_used_method_change_invalidates_submission(study):
    plan(study)
    active(study)
    source = study.parents[1] / "docs/shared_method.md"
    submit(study, skill_usage={"primary": "fixed-method", "read_sources": [
        {"path": str(source), "sha256": core.digest(source)}]})
    source.write_text("changed source method")
    with pytest.raises(tasks.TaskConflict, match="unchanged submitted"):
        accept(study)


def test_obsolete_local_skill_marks_only_affected_tasks_stale_without_touching_old_ledger(study):
    plan(study, [spec(), spec("second", deps=["first"], targets=[], inputs=[]),
                 spec("separate", targets=[], inputs=[])])
    active(study)
    submit(study)
    accept(study)
    active(study, "second", "second-worker")
    active(study, "separate", "third-worker")
    ledger_path = study / "workflow/tasks/ledger.json"
    ledger = json.loads(ledger_path.read_bytes())
    old_copy = study / "protocol/plan.md"
    item = {"path": str(old_copy), "sha256": core.digest(old_copy)}
    ledger["tasks"]["first"]["attempts"][-1]["skill_usage"] = {"read_sources": [item]}
    ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
    before = ledger_path.read_bytes()
    checked = tasks.task_status(study, refresh=False)["tasks"]
    assert checked["first"]["state"] == checked["second"]["state"] == "stale"
    assert checked["separate"]["state"] == "running"
    assert ledger_path.read_bytes() == before
    assert "skill:" + str(old_copy) in checked["first"]["stale_reason"]["changed_inputs_or_outputs"]


def test_ledger_copy_cannot_inherit_another_study_acceptance(study):
    plan(study)
    other = study.parent / "another"
    (other / "workflow/tasks").mkdir(parents=True)
    (other / "workflow/tasks/ledger.json").write_bytes((study / "workflow/tasks/ledger.json").read_bytes())
    with pytest.raises(ValueError, match="different study"):
        tasks.task_status(other)


def test_additional_read_metadata_becomes_a_checked_input_without_replacing_plan(study):
    plan(study)
    initial = active(study)
    metadata = study / "data_dictionary.csv"
    metadata.write_text("field,definition\nx,actual covariate\n", encoding="utf-8")
    result = submit(study, additional_inputs=[{"path": "data_dictionary.csv", "sha256": core.digest(metadata)}])
    attempt = result["tasks"]["first"]["attempts"][-1]
    assert attempt["planned_inputs_sha256"] == initial["inputs_sha256"]
    assert attempt["inputs_sha256"][str(metadata)] == core.digest(metadata)
    assert str(metadata) not in attempt["planned_inputs_sha256"]
    registration = attempt["additional_input_registrations"][0]
    assert registration["actor"] == "worker-one"
    assert registration["registered_at"] and not registration["already_registered"]
    assert result["events"][-2]["action"] == "additional_input_registered"
    metadata.write_text("changed authoritative definition", encoding="utf-8")
    with pytest.raises(tasks.TaskConflict, match="unchanged submitted"):
        accept(study)
    assert tasks.task_status(study)["tasks"]["first"]["state"] == "stale"


def test_accepted_additional_read_source_changes_invalidate_downstream(study):
    plan(study, [spec(), spec("second", deps=["first"], targets=[], inputs=[])])
    active(study)
    metadata = study / "download_manifest.json"
    metadata.write_text('{"actual_download": "official-source"}', encoding="utf-8")
    submit(study, additional_inputs=[{"path": str(metadata), "sha256": core.digest(metadata)}])
    accept(study)
    active(study, "second", "second-worker")
    metadata.write_text('{"actual_download": "changed-source"}', encoding="utf-8")
    result = tasks.task_status(study)
    assert result["tasks"]["first"]["state"] == "stale"
    assert result["tasks"]["second"]["state"] == "stale"


@pytest.mark.parametrize("registration", [
    {"path": "input.txt", "sha256": "wrong-sha"},
    {"path": "missing-metadata.txt", "sha256": "wrong-sha"},
    {"path": "../other-study/source.json", "sha256": "wrong-sha"},
    {"path": "workflow/tasks/ledger.json", "sha256": "wrong-sha"},
    {"path": "input.txt"},
])
def test_invalid_additional_read_input_refused_without_submission_or_baseline_change(study, registration):
    plan(study)
    initial = active(study)
    with pytest.raises(ValueError):
        submit(study, additional_inputs=[registration])
    task = tasks.task_status(study)["tasks"]["first"]
    assert task["state"] == "running"
    assert task["attempts"][-1]["inputs_sha256"] == initial["inputs_sha256"]
    assert task["attempts"][-1]["additional_input_registrations"] == []


def test_additional_registration_cannot_hide_changed_original_planned_input(study):
    plan(study)
    initial = active(study)
    original = study / "input.txt"
    original.write_text("new bytes cannot replace assignment baseline", encoding="utf-8")
    with pytest.raises(tasks.TaskConflict, match="state=stale"):
        submit(study, additional_inputs=[{"path": "input.txt", "sha256": core.digest(original)}])
    attempt = tasks.task_status(study)["tasks"]["first"]["attempts"][-1]
    assert attempt["inputs_sha256"] == initial["inputs_sha256"]
    assert attempt["planned_inputs_sha256"] == initial["planned_inputs_sha256"]
    assert attempt["additional_input_registrations"] == []


def test_additional_registration_of_unchanged_original_is_idempotent_and_audited(study):
    plan(study)
    initial = active(study)
    result = submit(study, additional_inputs=[{"path": "input.txt", "sha256": core.digest(study / "input.txt")}])
    attempt = result["tasks"]["first"]["attempts"][-1]
    assert attempt["inputs_sha256"] == initial["inputs_sha256"]
    assert attempt["planned_inputs_sha256"] == initial["planned_inputs_sha256"]
    assert attempt["additional_input_registrations"][0]["already_registered"]


def test_duplicate_additional_read_registration_refused(study):
    plan(study)
    active(study)
    item = {"path": "input.txt", "sha256": core.digest(study / "input.txt")}
    with pytest.raises(ValueError, match="Duplicate additional"):
        submit(study, additional_inputs=[item, item])


def test_readonly_status_computes_stale_downstream_without_writing_ledger(study):
    plan(study, [spec(), spec("second", deps=["first"], targets=[], inputs=[])])
    active(study)
    submit(study)
    accept(study)
    active(study, "second", "second-worker")
    ledger_path = study / "workflow/tasks/ledger.json"
    before = ledger_path.read_bytes()
    stored = json.loads(before)
    (study / "input.txt").write_text("changed actual input", encoding="utf-8")
    result = tasks.task_status(study, refresh=False)
    assert result["tasks"]["first"]["state"] == "stale"
    assert result["tasks"]["second"]["state"] == "stale"
    assert result["revision"] == stored["revision"]
    assert ledger_path.read_bytes() == before
    assert json.loads(ledger_path.read_bytes())["tasks"]["first"]["state"] == "accepted"
    persisted = tasks.task_status(study)
    assert persisted["revision"] == stored["revision"] + 1
    assert persisted["tasks"]["first"]["state"] == "stale"


def test_readonly_status_also_detects_newly_registered_metadata_change(study):
    plan(study)
    active(study)
    metadata = study / "dictionary.csv"
    metadata.write_text("actual source", encoding="utf-8")
    submit(study, additional_inputs=[{"path": "dictionary.csv", "sha256": core.digest(metadata)}])
    before = (study / "workflow/tasks/ledger.json").read_bytes()
    metadata.write_text("changed actual source", encoding="utf-8")
    assert tasks.task_status(study, refresh=False)["tasks"]["first"]["state"] == "stale"
    assert (study / "workflow/tasks/ledger.json").read_bytes() == before


@pytest.mark.parametrize("invalid", [{}, "dictionary.csv", False])
def test_additional_input_registration_requires_list_even_when_empty(study, invalid):
    plan(study)
    active(study)
    with pytest.raises(ValueError, match="additional_inputs must be"):
        submit(study, additional_inputs=invalid)


@pytest.mark.parametrize("relative", [
    ".codex/skills/statistics-review-skill/SKILL.md",
    ".codex/skills/.system/skill-creator/references/source.md",
    ".codex/plugins/cache/openai-primary-runtime/documents/26.909.12148/skills/documents/SKILL.md",
    ".codex/plugins/cache/openai-primary-runtime/presentations/26.909.12148/skills/presentations/references/implementation.md",
])
def test_native_codex_skill_files_can_be_actual_read_sources(study, tmp_path, monkeypatch, relative):
    user_home = tmp_path / "codex-user"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_home))
    source = user_home / relative
    source.parent.mkdir(parents=True)
    source.write_text("actual native skill instructions", encoding="utf-8")
    plan(study)
    active(study)
    result = submit(study, skill_usage={"primary": "native-review", "read_sources": [
        {"path": str(source), "sha256": core.digest(source)}]})
    assert result["tasks"]["first"]["state"] == "submitted"
    assert result["tasks"]["first"]["attempts"][-1]["skill_usage"]["read_sources"][0]["path"] == str(source)
    source.write_text("modified installed skill", encoding="utf-8")
    before = (study / "workflow/tasks/ledger.json").read_bytes()
    assert tasks.task_status(study, refresh=False)["tasks"]["first"]["state"] == "stale"
    assert (study / "workflow/tasks/ledger.json").read_bytes() == before


@pytest.mark.parametrize("relative", [
    "private_notes.txt",
    ".codex/config.toml",
    ".codex/plugins/cache/openai-primary-runtime/documents/26.909.12148/manifest.json",
    ".codex/plugins/cache/arbitrary_global.txt",
    "outside_codex/skills/review/SKILL.md",
])
def test_arbitrary_external_files_cannot_be_disguised_as_read_skill_sources(study, tmp_path, monkeypatch, relative):
    user_home = tmp_path / "codex-user"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_home))
    source = user_home / relative
    source.parent.mkdir(parents=True)
    source.write_text("unapproved external contents", encoding="utf-8")
    plan(study)
    initial = active(study)
    with pytest.raises(ValueError, match="approved Codex skill"):
        submit(study, skill_usage={"primary": "native-review", "read_sources": [
            {"path": str(source), "sha256": core.digest(source)}]})
    assert tasks.task_status(study)["tasks"]["first"]["state"] == "running"
    assert tasks.task_status(study)["tasks"]["first"]["attempts"][-1]["inputs_sha256"] == initial["inputs_sha256"]


def test_approved_native_skill_root_does_not_widen_additional_research_inputs(study, tmp_path, monkeypatch):
    user_home = tmp_path / "codex-user"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_home))
    source = user_home / ".codex/skills/native/SKILL.md"
    source.parent.mkdir(parents=True)
    source.write_text("approved skill only", encoding="utf-8")
    plan(study)
    active(study)
    with pytest.raises(ValueError, match="escapes this study and project"):
        submit(study, additional_inputs=[{"path": str(source), "sha256": core.digest(source)}])


def test_native_skill_still_requires_regular_file_and_actual_matching_sha(study, tmp_path, monkeypatch):
    user_home = tmp_path / "codex-user"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_home))
    source = user_home / ".codex/skills/native/SKILL.md"
    source.parent.mkdir(parents=True)
    source.write_text("approved actual content", encoding="utf-8")
    plan(study)
    active(study)
    with pytest.raises(tasks.TaskConflict, match="source fingerprint"):
        submit(study, skill_usage={"primary": "native-review", "read_sources": [
            {"path": str(source), "sha256": "incorrect"}]})
    with pytest.raises(ValueError, match="regular file"):
        submit(study, skill_usage={"primary": "native-review", "read_sources": [
            {"path": str(source.parent), "sha256": "incorrect"}]})
