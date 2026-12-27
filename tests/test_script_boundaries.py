"""Exercise the script entry points with disposable, synthetic files only."""
import importlib.util
import tempfile
from pathlib import Path
import sys

import pytest

from epistat import autopilot, core, evidence_snapshot, github_tools, idea_radar, isolation, memory_bank
from epistat.branch_explorer import BranchSpec
from epistat.model_runner import CallableRunner, ModelConfig


def script(name, root):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = root
    return module


def invoke(module, monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", [module.__name__, *map(str, args)])
    return module.main()


@pytest.fixture
def pair(tmp_path, monkeypatch):
    # Cap Windows filename retries even if a regression reaches tempfile.
    monkeypatch.setattr(tempfile, "TMP_MAX", 8)
    monkeypatch.setattr(core, "ROOT", tmp_path)
    monkeypatch.setattr(core, "STUDIES", tmp_path / "studies")
    a, b = [core.STUDIES / name for name in ("alpha", "beta")]
    for folder in (a, b):
        (folder / "protocol").mkdir(parents=True)
        core.json_write(folder / "protocol/cycle.json", {})
    return a, b


def reject(call):
    with pytest.raises((ValueError, PermissionError, SystemExit)) as stopped:
        call()
    if isinstance(stopped.value, SystemExit):
        assert stopped.value.code == 2


@pytest.mark.parametrize("target", ["config/research_skills.json", "scripts/research_ideas.py",
    "studies/beta/workflow/dry/x/current.json", "studies/alpha/data/raw/a.xpt", "studies/alpha/protocol/cycle.json",
    "studies/alpha/workflow/evidence_snapshots/id/receipt.json", "studies/alpha/protocol/reviews/id/review.json",
    "studies/alpha/protocol/idea_cycles/run/bindings/research_skills.json", "studies/alpha/notes.json",
    "studies/alpha/workflow/memory/guardbook.json", "studies/alpha/AGENTS.md"])
def test_validation_cannot_replace_files_even_on_failure(pair, tmp_path, monkeypatch, target):
    a, _ = pair
    api = script("research_ideas", tmp_path)
    dest = tmp_path / target
    core.json_write(dest, {"synthetic": True})
    original = dest.read_bytes()
    reject(lambda: invoke(api, monkeypatch, "validate", "--study", "alpha",
                          "--input", a / "protocol/cycle.json", "--output", dest, "--overwrite"))
    assert dest.read_bytes() == original


@pytest.mark.parametrize("field", ["--input", "--baseline"])
def test_validation_checks_cycle_and_baseline_before_reading(pair, tmp_path, monkeypatch, field):
    a, b = pair
    api = script("research_ideas", tmp_path)
    protected = b / "protocol/cycle.json"
    original = api.read_json

    def guarded(path):
        if Path(path) == protected:
            pytest.fail("read sibling cycle")
        return original(path)

    monkeypatch.setattr(api, "read_json", guarded)
    args = ["--input", protected] if field == "--input" else ["--input", a / "protocol/cycle.json", field, protected]
    reject(lambda: invoke(api, monkeypatch, "validate", "--study", "alpha", *args))


def test_own_validation_report_regenerates_only_with_overwrite(pair, tmp_path, monkeypatch):
    a, _ = pair
    api = script("research_ideas", tmp_path)
    report = a / "protocol/idea_cycles/this/validation.json"
    call = ["validate", "--study", "alpha", "--input", a / "protocol/cycle.json", "--output", report]
    assert invoke(api, monkeypatch, *call) == 1
    assert core.json_read(report)["ok"] is False
    reject(lambda: invoke(api, monkeypatch, *call))
    assert invoke(api, monkeypatch, *call, "--overwrite") == 1
    assert core.json_read(report)["scientific_approval"] == "none"


def test_prepare_redirect_rejected_before_any_input(pair, tmp_path, monkeypatch):
    a, b = pair
    api = script("research_ideas", tmp_path)
    target = a / "protocol/idea_cycles"
    old = Path.resolve

    def redirected(path, *args, **kwargs):
        if path.is_relative_to(target):
            return b / "protocol/idea_cycles" / path.relative_to(target)
        return old(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", redirected)
    monkeypatch.setattr(api, "read_json", lambda p: pytest.fail("opened a method before checking output"))
    reject(lambda: api.prepare(tmp_path, "alpha", "round", "2026-11-01"))
    assert not target.exists()


@pytest.mark.parametrize("status,expected", [("absent", "UNKNOWN"), ("UNVERIFIED", "UNVERIFIED"),
    (None, "UNKNOWN"), ("invalid", "UNKNOWN"), ("VERIFIED", "VERIFIED")])
def test_cached_radar_metadata_never_upgraded(pair, status, expected):
    a, _ = pair
    record = {"title": "Synthetic publication only", "record_id": "ex", "lane": "peer_reviewed",
              "sources": ["pubmed"], "url": "https://example.invalid/record"}
    if status != "absent":
        record["metadata_status"] = status
    exported = export_cache(a, [record])
    assert len(exported) == 1 and exported[0]["metadata_status"] == expected
    assert not exported[0]["supported_claim"] and not exported[0]["fulltext_read"]


def export_cache(study, records):
    scan = study / "literature/scan"
    core.json_write(scan / "records.json", records)
    core.json_write(scan / "summary.json", {"source_reports": [
        {"source": "pubmed", "status": "complete", "lane": "peer_reviewed", "query": "synthetic"}]})
    artifacts = [{"path": p, "sha256": core.digest(scan / p)} for p in ("summary.json", "records.json")]
    core.json_write(scan / "manifest.json", {"kind": "idea_radar_scan", "artifacts": artifacts})
    return idea_radar.export_evidence_draft([scan], study / "draft")["evidence"]


@pytest.mark.parametrize("tag", ["internal_study", "internal_prior_studies"])
def test_legacy_mixed_lanes_cannot_be_credited_as_external(pair, tag):
    a, _ = pair
    row = {"record_id": "fixture", "lane": "peer_reviewed", "lanes": ["peer_reviewed", tag],
           "sources": ["pubmed"], "title": "PRIVATE_FIXTURE", "metadata_status": "VERIFIED"}
    assert export_cache(a, [row]) == []
    assert idea_radar._internal_record(row)


@pytest.mark.parametrize("with_reminder", [True, False])
@pytest.mark.parametrize("family", ["survey_subpopulation", "general"])
def test_study_autopilot_cannot_mutate_memory_on_read_or_failure(pair, tmp_path, monkeypatch, with_reminder, family):
    a, _ = pair
    csv = a / "example.csv"
    csv.write_text("x\n1\n", encoding="utf-8")
    bank_path = a / "workflow/memory/guardbook.json"
    if with_reminder:
        memory_bank.MemoryBank(bank_path).add_lesson(family=family, error_layer="topic_protocol",
            symptom="private", checklist_rule="private", source_stage=autopilot.STAGES[0])
    before = bank_path.read_bytes() if with_reminder else None
    cfg = autopilot.AutopilotConfig(a.name, "synthetic", {}, csv, [
        BranchSpec("primary", "primary", "local", "test", scale="proportion")], design_family=family)
    runner = CallableRunner(ModelConfig(), lambda *args: pytest.fail("should not reach a model"))
    monkeypatch.setattr(autopilot.feasibility, "check_topic_feasibility", lambda *args, **kw:
                        {"decision": "abandon", "sample_audit": {"n_intersection": 1}, "blockers": ["sparse"]})
    with isolation.research_command(tmp_path, generic=True):
        info = autopilot.run_autopilot(cfg, a / "reports/autopilot", author_runner=runner, reviewer_runner=runner)
    assert info["status"] == "abandoned_at_feasibility"
    reminders = info["stage_outputs"][autopilot.STAGES[0]]["retrieved_lessons"]
    assert bool(reminders) == with_reminder
    if with_reminder:
        default_cfg = autopilot.AutopilotConfig(a.name, "synthetic", {}, csv, cfg.branches)
        with isolation.research_command(tmp_path, generic=True):
            neutral = autopilot.run_autopilot(default_cfg, a / "reports/default", author_runner=runner, reviewer_runner=runner)
        rows = neutral["stage_outputs"][autopilot.STAGES[0]]["retrieved_lessons"]
        assert bool(rows) == (family == "general")
        assert "private" not in str(rows)
    assert (bank_path.read_bytes() if bank_path.exists() else None) == before


def test_claim_inputs_checked_before_any_claim_file(pair, tmp_path, monkeypatch):
    a, b = pair
    csv = a / "test.csv"
    csv.write_text("x\n1\n", encoding="utf-8")
    cfg = autopilot.AutopilotConfig(a.name, "synthetic", {}, csv, [
        BranchSpec("primary", "primary", "local", "test", scale="proportion")],
        claims_to_verify=[{"source_path": str(b / "protocol/cycle.json")}])
    runner = CallableRunner(ModelConfig(), lambda *args: pytest.fail("no model use"))
    monkeypatch.setattr(autopilot, "_verify_inline_claims", lambda *args: pytest.fail("cross-study claim read"))
    with isolation.research_command(tmp_path, generic=True):
        reject(lambda: autopilot.run_autopilot(cfg, a / "reports/run", author_runner=runner, reviewer_runner=runner))
    assert not (a / "reports/run").exists()


@pytest.mark.parametrize("module", ["evidence_snapshot", "export_reviewed_document_v2", "verify_delivery"])
def test_standalone_adapters_check_ownership_before_read(pair, tmp_path, monkeypatch, module):
    a, b = pair
    api = script(module, tmp_path)
    other = b / "protocol/cycle.json"
    original = Path.read_text

    def read(path, *args, **kwargs):
        if path.is_relative_to(b):
            pytest.fail("started a cross-study read")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    if module == "evidence_snapshot":
        args = ["create", "--study", "alpha", "--selection", other]
    elif module == "export_reviewed_document_v2":
        args = ["--study", "alpha", "--runtime", other, "--input", a / "protocol/cycle.json"]
    else:
        args = ["--first", b / "runs/test", "--second", a / "runs/test", "--output", a / "ok.json"]
    reject(lambda: invoke(api, monkeypatch, *args))


@pytest.mark.parametrize("target", ["workflow/evidence_snapshots", "workflow/dry", "workflow/memory",
                                    "workflow/finish", "workflow/skills", "workflow/tasks"])
def test_tool_output_cannot_be_written_under_a_controlled_path(pair, target):
    a, _ = pair
    with pytest.raises((PermissionError, ValueError)):
        github_tools.fresh_output(a, target + "/derived")
    assert not (a / target / "derived").exists()


def test_snapshot_sources_cannot_be_multi_link_aliases(pair):
    a, b = pair
    alias = a / "alias.json"
    alias.hardlink_to(b / "protocol/cycle.json")
    with pytest.raises((ValueError, PermissionError)):
        evidence_snapshot._relative(a, "alias.json")


def test_permissions_fail_before_windows_can_retry(pair, tmp_path, monkeypatch):
    a, _ = pair
    (a / "workflow/memory").mkdir(parents=True)

    def fail(*args, **kwargs):
        pytest.fail("temporary allocation must never begin")

    monkeypatch.setattr(tempfile, "mkstemp", fail)
    with isolation.research_command(tmp_path, generic=True):
        with pytest.raises(isolation.WriteBoundary, match="study controls"):
            core.json_write(a / "workflow/memory/guardbook.json", {})


def test_windows_extended_file_names_cannot_change_role(pair, tmp_path):
    import os
    if os.name == "nt":
        a, b = pair
        for path in (b / "result.json", tmp_path / "config/methods.json", a / "data/raw/x"):
            with pytest.raises(isolation.WriteBoundary):
                isolation.require_result(Path("\\\\?\\" + str(path)), tmp_path, owner=a)


def test_closure_validates_actual_search_date_not_publication_cutoff():
    assert idea_radar._search_date({"started_at": "2026-11-12T22:45:00+08:00",
                                    "as_of": "2012-01-01"}) == "2026-11-12"
    assert idea_radar._search_date({"as_of": "2012-01-01"}) is None
    assert idea_radar._search_date({"started_at": "bad"}) is None
    row = idea_radar._make_record(source="pubmed", lane="peer_reviewed", title="fixture", year=None,
                                  abstract="example", published_date="", updated_date="", url="")
    assert row["metadata_status"] == "UNVERIFIED"


def test_raw_artifact_must_have_a_verified_binding(pair):
    a, _ = pair
    row = {"record_id": "fixture", "sources": ["pubmed"], "lane": "peer_reviewed", "title": "Test",
           "raw_artifacts": [{"raw_path": "unlisted.json", "source": "pubmed", "sha256": "0" * 64}]}
    core.json_write(a / "literature/scan/unlisted.json", {})
    with pytest.raises(ValueError, match="bound|manifest"):
        export_cache(a, [row])
    assert not (a / "draft").exists()


def test_existing_source_file_is_not_an_export_report(pair, tmp_path, monkeypatch):
    a, _ = pair
    api = script("verify_delivery", tmp_path)
    saved = a / "protocol/cycle.json"
    before = saved.read_bytes()
    for name in [a / "data/raw/source.json", tmp_path / "config/policy.json", saved]:
        reject(lambda: invoke(api, monkeypatch, "--first", a / "runs/origin", "--second",
                              a / "runs/repeat", "--output", name))
    assert saved.read_bytes() == before


def test_evidence_snapshot_uses_only_owned_source_and_records(pair, tmp_path, monkeypatch):
    api = script("evidence_snapshot", tmp_path)
    a, _ = pair
    selection = a / "protocol/selection.json"
    core.json_write(selection, {"selections": [{"path": "protocol/cycle.json",
        "sha256": core.digest(a / "protocol/cycle.json"), "evidence_role": "protocol",
        "location": "synthetic fixture"}]})
    invoke(api, monkeypatch, "create", "--study", "alpha", "--selection", selection)
    receipts = list((a / evidence_snapshot.PREFIX).glob("*/*.json"))
    assert len(receipts) == 1
    invoke(api, monkeypatch, "validate", "--study", "alpha", "--snapshot", receipts[0].relative_to(a).as_posix())
    with pytest.raises(isolation.WriteBoundary):
        isolation.require_result(receipts[0], tmp_path, owner=a)


def test_checkpoint_cannot_rebind_summary_to_another_run(pair):
    a, b = pair
    f = b / "protocol/cycle.json"
    bound = {"summary_path": str(f), "summary_sha256": core.digest(f)}
    with pytest.raises(ValueError, match="own run"):
        autopilot._read_stage_summary(bound, a)
    assert autopilot._read_stage_summary(bound, b) == {}


def test_hardlinked_study_content_is_never_a_method(pair, tmp_path):
    a, _ = pair
    api = script("research_skills", tmp_path)
    source = tmp_path / "templates/pinned.json"
    source.parent.mkdir()
    source.hardlink_to(a / "protocol/cycle.json")
    refs = {"local_references": [{"path": "templates/pinned.json", "sha256": core.digest(source)}]}
    with pytest.raises(ValueError):
        api.local_method_references(tmp_path, refs)


@pytest.mark.parametrize("reason", ["catalog", "study", "alias"])
def test_capabilities_require_independent_installed_resources(pair, tmp_path, monkeypatch, reason):
    a, _ = pair
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    api = script("research_capabilities", tmp_path)
    item = {"stage": "idea", "conditions": [], "title": "demo", "commands": [], "purpose": "test",
            "boundary": "fixture", "templates": [], "workflow_reference": "templates/current.md"}
    proposed = {"capabilities": {"demo": item}}
    ref = tmp_path / "templates/current.md"
    ref.parent.mkdir()
    if reason == "alias":
        ref.hardlink_to(a / "protocol/cycle.json")
    elif reason == "study":
        item["workflow_reference"] = "studies/alpha/protocol/cycle.json"
    else:
        ref.write_text("# synthetic", encoding="utf-8")
    core.json_write(tmp_path / "config/research_capabilities.json", proposed)
    core.json_write(tmp_path / "config/research_tools.json", {})
    if reason == "catalog":
        item["commands"] = ["unregistered instruction"]
    monkeypatch.setattr(api, "route", lambda *args: pytest.fail("must reject before building packet"))
    with pytest.raises(ValueError):
        api.capability_route(tmp_path, {}, proposed, "demo", "alpha")


def test_optional_skill_recommendation_cannot_promote_a_study_alias(pair, tmp_path):
    a, _ = pair
    api = script("research_skill_advisor", tmp_path)
    registry = core.json_read(Path(__file__).parents[1] / api.REGISTRY)
    row = registry["skills"][0]
    registry["skills"] = [row]
    row["expected_sha256"] = core.digest(a / "protocol/cycle.json")
    core.json_write(tmp_path / api.REGISTRY, registry)
    root = tmp_path / "explicit_skills"
    dest = root / row["relative_skill_path"]
    dest.parent.mkdir(parents=True)
    dest.hardlink_to(a / "protocol/cycle.json")
    result = api.recommend(tmp_path, row["stages"][0], [row["fact"]], root=root)
    assert result["suggestions"][0]["status"] == "unsafe_path"


def test_capability_evidence_is_scoped_to_source_study(pair, tmp_path, monkeypatch):
    a, b = pair
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    api = script("research_capabilities", tmp_path)
    binding = {"location": "test", "sha256": core.digest(b / "protocol/cycle.json"),
               "path": str(b / "protocol/cycle.json")}
    row = {"criterion": "test", "consequence": "test", "verdict": "supported",
           "unresolved": [], "evidence": [binding]}
    artifact = {"evaluations": [row]}
    owner = a / "quality.json"
    result = api.check_capability(tmp_path, "paper-quality", artifact, source_path=owner)
    assert not result["structure_valid"] and not result["checked_file_bindings"]
    binding["path"] = str(a / "protocol/cycle.json")
    result = api.check_capability(tmp_path, "paper-quality", artifact, source_path=owner)
    assert result["structure_valid"] and result["scientific_review_status"] == "UNVERIFIED"


def test_legacy_resume_at_pause_and_branch_failure_is_read_only(pair, tmp_path, monkeypatch):
    a, _ = pair
    csv = a / "rows.csv"
    csv.write_text("x\n1\n2\n", encoding="utf-8")
    bank_path = a / "workflow/memory/guardbook.json"
    memory_bank.MemoryBank(bank_path).add_lesson(family="survey_subpopulation", error_layer="topic_protocol",
        symptom="private", checklist_rule="private", source_stage=autopilot.STAGES[0])
    before = core.digest(bank_path)
    cfg = autopilot.AutopilotConfig(a.name, "fixture", {}, csv, [
        BranchSpec("primary", "primary", "local", "test", scale="proportion")],
        checkpoint_mode="checkpoint_after_feasibility", memory_bank_path=bank_path, design_family="survey_subpopulation")
    runner = CallableRunner(ModelConfig(), lambda *args: pytest.fail("no model use"))
    monkeypatch.setattr(autopilot.feasibility, "check_topic_feasibility", lambda *a, **kw:
                        {"decision": "proceed", "sample_audit": {"n_intersection": 2}, "blockers": []})

    def aborted(branches, data, output, **kwargs):
        assert kwargs["memory_lessons"]
        row = {"decision": "abandon", "selected_branch_id": None, "branches_passed": 0, "branches_total": 1,
               "anti_p_hacking_lock": True, "protocol_amendment": None, "mandatory_manuscript_caveats": []}
        core.json_write(output / "branch_exploration_summary.json", row)
        return row

    monkeypatch.setattr(autopilot.branch_explorer, "explore_branches", aborted)
    monkeypatch.setattr(memory_bank.MemoryBank, "distill_from_branch_summary",
                        lambda *args, **kw: pytest.fail("attempted to distill study memory"))
    work = a / "reports/legacy"
    for resume, expected in [(False, "paused_for_human_checkpoint"), (True, "abandoned_at_analysis")]:
        with isolation.research_command(tmp_path, generic=True):
            if resume:
                checkpoint = work / "checkpoint.json"
                original = core.digest(checkpoint)
                wrong = autopilot.AutopilotConfig(a.name, "fixture", {}, csv, cfg.branches, memory_bank_path=bank_path)
                with pytest.raises(ValueError, match="configuration_sha256"):
                    autopilot.run_autopilot(wrong, work, author_runner=runner, reviewer_runner=runner, resume=True)
                assert core.digest(checkpoint) == original
            result = autopilot.run_autopilot(cfg, work, author_runner=runner, reviewer_runner=runner, resume=resume)
        assert result["status"] == expected and core.digest(bank_path) == before
        cfg.checkpoint_mode = "autonomous"
