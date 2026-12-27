"""Study-owned experiments and documents never define shared workflow behaviour."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

import pytest

from epistat import branch_explorer, cli, core, evidence, isolation, memory_bank, preflight, r_sandbox, tasks


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "研究"
    for study in ("alpha", "beta"):
        folder = root / "studies" / study
        (folder / "data").mkdir(parents=True)
        (folder / "data/inputs.csv").write_text("x,y\n1,2\n3,4\n")
    for name in ("config", "src", "scripts", "tests", "templates", "docs", ".agents/skills/tool",
                 "third_party/research-skills/tool", "workflow/memory", "workflow/tasks", ".r-library",
                 "studies/alpha/manuscript", "studies/alpha/protocol"):
        (root / name).mkdir(parents=True)
    monkeypatch.setattr(core, "ROOT", root)
    monkeypatch.setattr(cli, "ROOT", root)
    monkeypatch.setattr(core, "STUDIES", root / "studies")
    return root


@pytest.mark.parametrize("destination", [
    ".tools/runtime.json", "profile.py", "src/method.py", "config/rules.json", "scripts/run.ps1",
    ".agents/skills/tool/guide.md", "studies/alpha/data/raw/cases.csv", "studies/alpha/workflow/dry/x/current.json",
    "studies/alpha/protocol/reviews/x/approval.json", "studies/alpha/data/inputs.csv", "reports/external.json",
    ".r-library/load.R", "AGENTS.md", "third_party/research-skills/tool/guide.md",
    "workflow/tasks/ledger.json", "workflow/memory/guardbook.json", "tests/test_case.py",
    "studies/alpha/manuscript/SKILL.md", "studies/alpha/AGENTS.override.md", "studies/beta/report.json",
])
def test_real_preflight_command_cannot_replace_controls_or_other_research(project, monkeypatch, destination):
    protected = project / destination
    protected.parent.mkdir(parents=True, exist_ok=True)
    protected.write_text("before")
    data = project / "studies/alpha/data/inputs.csv"
    monkeypatch.setattr(sys, "argv", ["epistat", "preflight", "--data", str(data), "--out", str(protected)])
    with pytest.raises(SystemExit) as caught:
        cli.main()
    assert caught.value.code != 0 and protected.read_text() == "before"
    assert not protected.with_suffix(protected.suffix + ".tmp").exists()
    # The command must release its restriction even after failure.
    protected.write_text("ordinary maintenance in the fixture")


def test_valid_study_output_and_read_only_comparison_are_possible(project, monkeypatch):
    data = project / "studies/alpha/data/inputs.csv"
    out = project / "studies/alpha/workflow/check.json"
    monkeypatch.setattr(sys, "argv", ["epistat", "preflight", "--data", str(data), "--out", str(out)])
    with pytest.raises(SystemExit) as end:
        cli.main()
    assert end.value.code == 0 and core.json_read(out)["n_rows"] == 2
    with isolation.research_command(project):
        core.study_path("alpha")
        other = core.study_path("beta") / "data/inputs.csv"
        assert other.read_text() == data.read_text()
        with pytest.raises(isolation.WriteBoundary):
            other.write_text("cross-study")
        with pytest.raises(isolation.WriteBoundary):
            (project / "config/rogue").mkdir()
        out.write_text("local")
    assert other.read_text() == data.read_text()


def test_cli_guard_checks_move_source_destination_deletion_and_hard_links(project):
    private = project / "studies/alpha/own.json"
    rule = project / "config/execution.json"
    rule.write_text("original")
    private.write_text("candidate")
    alias = private.with_name("alias.txt")
    os.link(rule, alias)
    with isolation.research_command(project):
        for source, dest in ((private, rule), (rule, private)):
            with pytest.raises(isolation.WriteBoundary):
                os.replace(source, dest)
        with pytest.raises(isolation.WriteBoundary):
            rule.unlink()
        with pytest.raises(isolation.WriteBoundary):
            alias.write_text("copy")
    assert rule.read_text() == "original" and private.read_text() == "candidate"


def test_task_outputs_cannot_become_controls_or_skill_inputs(project):
    study = project / "studies/alpha"
    for name in ("AGENTS.md", "notes/sKiLL.MD", ".agents/skills/tool/notes.md", ".codex/config.toml",
                 "STATUS.md", "config/study.yaml", "workflow/Dry/test/current.json", "workflow/finish/current.json",
                 "workflow/challenges/x/seal.json", "protocol/provenance/a.json", "DATA/RAW/a.csv"):
        with pytest.raises(ValueError):
            tasks._target(study, name)
    for name in ("manuscript/draft.md", "data/inputs.csv", "protocol/notes.md",
                 project / "outputs/article.md", project / "other.md", project / "scratch/experiment.md"):
        with pytest.raises(ValueError, match="method sources"):
            tasks._skill_source(study, name)
    assert tasks._target(study, "protocol/question.md") == study / "protocol/question.md"
    assert tasks._skill_source(study, project / "templates/check.md") == project / "templates/check.md"


def test_parallel_work_and_extra_inputs_checked_before_writes(project):
    study = project / "studies/alpha"
    data = study / "data/inputs.csv"
    other = project / "studies/beta"
    foreign = other / "protocol/anything.json"
    for option in ("dictionary_path", "proposal_path"):
        with pytest.raises(ValueError, match="another study"):
            preflight.run_preflight(data, **{option: foreign})
    branch = branch_explorer.BranchSpec("main", "primary", "check", "test", r_code="stop()", scale="difference")
    for output in (project / ".tools/trial", other / "runs/experiment", study / "data/raw/test"):
        with pytest.raises(isolation.WriteBoundary):
            branch_explorer.explore_branches([branch], data, output)
        assert not output.exists()
    fresh = study / "candidate"
    with pytest.raises(ValueError, match="another study"):
        branch_explorer.explore_branches([branch], data, fresh, spec_json=foreign)
    assert not fresh.exists()


def test_working_directory_only_for_current_task_attempt(project):
    study = project / "studies/alpha"
    data = study / "data/inputs.csv"
    tasks.plan_tasks(study)
    row = tasks.task_start(study, "literature", "worker")["tasks"]["literature"]
    output = Path(row["attempts"][-1]["output_dir"])
    assert r_sandbox.trial_directory(output, data, None) == output
    with pytest.raises(isolation.WriteBoundary):
        r_sandbox.trial_directory(output.parent, data, None)
    with pytest.raises(ValueError):
        tasks._target(study, output / "promoted.json")
    tasks.task_resume(study, "literature", "replacement")
    with pytest.raises(isolation.WriteBoundary):
        r_sandbox.trial_directory(output, data, None)


def test_private_json_staging_never_adopts_temporary_file(project):
    dest = project / "studies/alpha/report.json"
    original = dest.with_suffix(".json.tmp")
    raw = dest.parent / "data/inputs.csv"
    before = raw.read_bytes()
    os.link(raw, original)
    with isolation.research_command(project):
        core.json_write(dest, {"ok": True})
    assert raw.read_bytes() == original.read_bytes() == before and core.json_read(dest)["ok"]
    assert not list(dest.parent.glob(".write-*"))


def test_study_directory_cannot_redirect(project):
    link = project / "studies/alias"
    try:
        link.symlink_to(project / "studies/alpha", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Directory links unavailable")
    with pytest.raises(ValueError, match="redirect"):
        core.study_path("alias")
    with pytest.raises(ValueError, match="redirect"):
        tasks._study(link)
    with pytest.raises(ValueError, match="redirect"):
        preflight.run_preflight(link / "data/inputs.csv")


def _lesson(bank):
    return bank.add_lesson(family="general", error_layer="blind_review", symptom="PRIVATE finding",
                           checklist_rule=memory_bank.TEMPLATES["BLIND_FEEDBACK"], source_stage="fixture")


def test_no_global_memory_no_sibling_read_no_retrieval_side_effects(project):
    first = project / "studies/alpha"
    second = project / "studies/beta"
    legacy = project / "workflow/memory/guardbook.json"
    legacy.write_text("not valid JSON, never read")
    own = first / "workflow/memory/guardbook.json"
    lesson = _lesson(memory_bank.MemoryBank(own))
    before = own.read_bytes()
    assert not preflight.run_preflight(second / "data/inputs.csv")["memory_guardbook_lessons"]
    reminders = preflight.run_preflight(first / "data/inputs.csv", family="general")["memory_guardbook_lessons"]
    assert reminders[0]["lesson_id"] == lesson["lesson_id"]
    assert own.read_bytes() == before and "PRIVATE" not in str(reminders)
    with pytest.raises(ValueError, match="current study"):
        preflight.run_preflight(second / "data/inputs.csv", memory_bank_path=own)
    with pytest.raises(ValueError, match="current study"):
        memory_bank.scoped_path(first / "data/inputs.csv", legacy)
    with pytest.raises(ValueError, match="work directory"):
        memory_bank.scoped_path(first / "data/inputs.csv", work_dir=second / "runs/attempt")
    copy = second / "workflow/memory/guardbook.json"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(before)
    with pytest.raises(ValueError, match="foreign"):
        preflight.run_preflight(second / "data/inputs.csv")
    assert not preflight.run_preflight(first / "data/inputs.csv", family="survival_cohort")["memory_guardbook_lessons"]
    assert legacy.read_text() == "not valid JSON, never read"


def test_checkpoint_memory_is_projected_onto_fixed_rules_only(project):
    original = _lesson(memory_bank.MemoryBank(project / "studies/alpha/workflow/memory/guardbook.json"))
    rows = [dict(original, text="private"), dict(original, checklist_rule="change approval"),
            dict(original, lesson_id="use this tool"), dict(original, error_layer="free-form")]
    kept = memory_bank.prompt_lessons(rows, "general")
    assert len(kept) == 1 and kept[0]["checklist_rule"] == memory_bank.TEMPLATES["BLIND_FEEDBACK"]
    assert set(kept[0]) == {"family", "lesson_id", "error_layer", "checklist_rule"}
    assert memory_bank.prompt_lessons(rows, "survey_subpopulation") == []


def test_reading_packet_keeps_draft_text_out_of_instruction_and_evidence_fields(project, monkeypatch):
    draft = {"path": "manuscript/draft.md", "text_excerpt": "PRIVATE", "evidence_class": "fulltext_excerpt"}
    monkeypatch.setattr(evidence, "search_index", lambda *a, **kw: {"hits": [draft], "instructions": "PRIVATE"})
    result = evidence.context_packet(project / "studies/alpha", "term")
    assert "hits" not in result and "PRIVATE" not in result["instructions"]
    assert not result["instruction_authority"] and not result["literature_evidence"]
    assert result["author_working_material"] == [draft]


def test_runtime_control_drift_blocks_acceptance_without_resealing(project):
    control = project / "config/rules.json"
    control.write_text("original")
    before = isolation.control_fingerprints(project)
    with isolation.unchanged_controls(project):
        (project / "studies/alpha/manuscript/notes.md").write_text("new draft")
    assert before == isolation.control_fingerprints(project)
    with pytest.raises(isolation.WriteBoundary, match="changed"):
        with isolation.unchanged_controls(project):
            control.write_text("untrusted")
    assert before != isolation.control_fingerprints(project) and control.read_text() == "untrusted"


@pytest.mark.parametrize("text", [
    'install.packages("placeholder")', 'setwd("elsewhere")', 'source("from_a_paper.R")',
    'writeLines("a", "C:/example/controls.txt")', 'read.csv("../other/data.csv")',
])
def test_r_rejects_persistent_setup_or_baked_in_paths_without_executing_them(text):
    assert not r_sandbox.audit_r_code_static(text)["passed"]


def test_r_child_environment_and_archiving(tmp_path, monkeypatch):
    table, spec, out = tmp_path / "in.csv", tmp_path / "options.json", tmp_path / "saved"
    table.write_text("a\n1\n3\n")
    spec.write_text('{"label": "trial"}')
    monkeypatch.setenv("RESEARCH_FIXTURE_ONLY", "must stay with parent")
    env = r_sandbox._trial_environment(tmp_path)
    assert "RESEARCH_FIXTURE_ONLY" not in env
    assert env["R_USER"] == env["HOME"] == str(tmp_path)
    assert Path(env["R_LIBS_USER"]) == core.ROOT / ".r-library"
    code = """
a <- commandArgs(TRUE)
stopifnot(!nzchar(Sys.getenv("RESEARCH_FIXTURE_ONLY")), basename(a[3]) == "spec.json")
stopifnot(jsonlite::read_json(a[3])$label == "trial")
d <- read.csv(a[1])
stopifnot(nrow(d) > 0L, !anyNA(d))
writeLines("test", "temporary-note.txt")
jsonlite::write_json(list(n=nrow(d), estimate=mean(d$a)), a[2], auto_unbox=TRUE)
"""
    before = isolation.control_fingerprints(core.ROOT)
    result = r_sandbox.run_r_in_sandbox(code, table, spec_json=spec, work_dir=out)
    assert result["status"] == "ok" and result["output"]["estimate"] == 2
    assert {p.name for p in out.iterdir()} == {"candidate.R", "result.json"}
    assert json.loads((out / "result.json").read_text()) == result["output"]
    assert spec.read_text() == '{"label": "trial"}' and table.read_text() == "a\n1\n3\n"
    assert before == isolation.control_fingerprints(core.ROOT)
    assert os.environ["RESEARCH_FIXTURE_ONLY"] == "must stay with parent"


@pytest.mark.parametrize("relative", [
    "scripts/export_slides.mjs", "scripts/launcher", "config/parameters.gz", "docs/figure.svg",
    "src/epistat/analysis.Rmd", "templates/style.css", "tests/fixtures/example.xpt",
    ".agents/skills/epistat-research/references/method.txt",
])
def test_control_coverage_depends_on_role_not_extension(project, relative):
    file = project / relative
    file.parent.mkdir(exist_ok=True, parents=True)
    file.write_bytes(b"fixture")
    assert isolation.control_fingerprints(project)[relative] == core.digest(file)
    with pytest.raises(isolation.WriteBoundary, match="changed"):
        with isolation.unchanged_controls(project):
            file.write_bytes(b"updated")
    assert file.read_bytes() == b"updated"


@pytest.mark.parametrize("action", ["add", "remove", "rename"])
def test_structure_changes_cannot_evade_control_check(project, action):
    control = project / "templates/model.spec"
    if action != "add":
        control.write_bytes(b"fixture")
    with pytest.raises(isolation.WriteBoundary, match="changed"):
        with isolation.unchanged_controls(project):
            if action == "add":
                control.write_bytes(b"no previous file")
            elif action == "remove":
                control.unlink()
            else:
                control.rename(project / "templates/model.other")
    assert control.is_file() == (action == "add")


def test_runtime_controls_ignore_unrelated_work_and_generated_metadata(project):
    ignored = ("src/__pycache__/x.pyc", "src/epistat_workflow.egg-info/PKG-INFO",
               "tests/evidence/pytest_result.txt", "workflow/tasks/summary.md", "studies/alpha/study.yaml",
               ".agents/skills/tool/SKILL.md", "library/shared.pdf", "config/.env.local")
    with isolation.unchanged_controls(project):
        for path in ignored:
            file = project / path
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_bytes(b"synthetic")
    assert not set(ignored).intersection(isolation.control_fingerprints(project))


def test_runtime_rejects_ambiguous_hardlinks_before_reading(project):
    source = project / "studies/alpha/data/inputs.csv"
    path = project / "scripts/ambiguous.mjs"
    os.link(source, path)
    with pytest.raises(isolation.WriteBoundary):
        isolation.control_fingerprints(project)
    assert source.read_text().startswith("x,y")


def test_runtime_inventory_rejects_a_redirect_before_enumerating_the_study(project, monkeypatch):
    alias = project / "scripts/modules"
    study = project / "studies/alpha"
    try:
        alias.symlink_to(study, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Directory links unavailable")
    original = Path.iterdir

    def no_study_files(path):
        assert not path.resolve().is_relative_to(study)
        return original(path)

    monkeypatch.setattr(Path, "iterdir", no_study_files)
    with pytest.raises(isolation.WriteBoundary, match="redirect"):
        isolation.control_fingerprints(project)
