"""Stage 2 regression tests: universal study entry, review invalidation, unified 4 environments, and blind loop."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from epistat import cli, core, environments, exports, tasks
from epistat.model_runner import CallableRunner, ModelConfig, ModelRequest, OpenAICompatibleRunner, SubprocessRunner


def _make_general_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str = "obs_fixture") -> Path:
    studies_root = tmp_path / "studies"
    studies_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(core, "STUDIES", studies_root)
    return core.new_general_study(name, title="Observational Cohort Fixture")


def _make_manifest_fixture(study: Path) -> tuple[Path, Path]:
    # Write a verified result JSON & bibliography inside the isolated observational study
    res_path = study / "results" / "summary.json"
    core.json_write(res_path, {"estimate": 0.3935, "p_value": 0.0251, "n_observed": 112})
    bib_path = study / "literature" / "combined_records.json"
    core.json_write(bib_path, [{
        "source_id": "SRC001",
        "title": "Complex survey subpopulation variance estimation",
        "authors": ["Lumley T"],
        "year": 2020,
        "journal": "Journal of Statistical Software",
        "doi": "10.18637/jss.v009.i08",
    }])
    manifest = {
        "schema_version": 1,
        "study_id": study.name,
        "title": "Observational Study Fixture",
        "evidence_class": "DEMONSTRATION",
        "bibliography": "literature/combined_records.json",
        "inputs": [
            {"path": "results/summary.json", "sha256": core.digest(res_path)},
            {"path": "literature/combined_records.json", "sha256": core.digest(bib_path)},
        ],
        "citations": ["SRC001"],
        "numbers": [
            {"id": "est", "path": "results/summary.json", "pointer": "/estimate", "expected": 0.3935, "format": ".2%"},
            {"id": "pval", "path": "results/summary.json", "pointer": "/p_value", "expected": 0.0251, "format": ".4f"},
            {"id": "nobs", "path": "results/summary.json", "pointer": "/n_observed", "expected": 112, "format": ".0f"},
        ],
        "document": {
            "sections": [{
                "heading": "Results",
                "paragraphs": [
                    "Among {{number:nobs}} observed women, weighted proportion was {{number:est}} (P={{number:pval}}) {{cite:SRC001}}.",
                    "Conclusion: cross-sectional association only; no causal claim.",
                ],
            }],
        },
        "slides": [
            {"title": f"Slide {i}", "paragraphs": ["Est {{number:est}}, P={{number:pval}}, n={{number:nobs}} {{cite:SRC001}}."]}
            for i in range(1, 9)
        ],
    }
    manifest_path = study / "manuscript" / "export_manifest.json"
    core.json_write(manifest_path, manifest)
    return manifest_path, res_path


def test_general_study_entry_works_without_simulation_config_and_keeps_simulation_strict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    obs = _make_general_fixture(tmp_path, monkeypatch, "obs_cohort_demo")
    resolved_path, cfg = core.resolve_study("obs_cohort_demo")
    assert resolved_path == obs
    assert cfg is None
    assert not (obs / "config/study.yaml").exists()

    # General study runs workflow snapshot, audit, and tasks cleanly
    from epistat import workflow
    snap = workflow.write_snapshot(obs, cfg)
    status = core.json_read(snap / "status.json")
    assert status["study_kind"] == "general"
    assert status["machine_audit"] == "pass"
    assert status["formal_review"]["status"] == "not_applicable_general_study"

    # Task ledger works on general study
    planned = tasks.plan_tasks(obs, [{
        "id": "t1",
        "role": "protocol",
        "goal": "Verify general study task loop",
        "inputs": [],
        "acceptance": ["Produce auditable output JSON"],
    }])
    assert planned["tasks"]["t1"]["state"] == "planned"

    # Simulation study STILL enforces strict load_config and formal plan review
    sim = core.new_study("sim_strict_demo")
    sim_path, sim_cfg = core.resolve_study("sim_strict_demo")
    assert sim_path == sim
    assert sim_cfg["study_id"] == "sim_strict_demo"
    sim_snap = workflow.write_snapshot(sim, sim_cfg)
    sim_status = core.json_read(sim_snap / "status.json")
    assert sim_status["study_kind"] == "simulation"
    assert sim_status["formal_review"]["status"] == "missing"


def test_review_invalidation_on_single_sentence_edit_and_reject_self_signed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    obs = _make_general_fixture(tmp_path, monkeypatch, "obs_review_gate")
    manifest_path, _ = _make_manifest_fixture(obs)

    # 1. Missing review -> preview cleanly reports missing_review without forging approval
    prev0 = exports.preview_manifest(obs, core.json_read(manifest_path), "all")
    assert prev0["preview_only"] is True
    assert prev0["ready_for_export"] is False
    assert prev0["review_status"] == "missing_review"
    assert prev0["binding_errors"] == []

    # 2. Self-signed / generator review is rejected by BOTH preview and validate_manifest
    bad_m = core.json_read(manifest_path)
    bad_m["review"] = {
        "status": "accepted",
        "decision": "accept",
        "reviewer": "generator_auto_stamp",
        "context": "independent",
        "content_sha256": exports.content_sha256(bad_m),
    }
    prev_self = exports.preview_manifest(obs, bad_m, "all")
    assert prev_self["review_status"] == "self_signed_rejected"
    with pytest.raises(ValueError, match="Self-signed"):
        exports.validate_manifest(obs, bad_m, "all")

    # 3. Separate independent review attestation passes validation
    exports.record_independent_review(manifest_path, reviewer="human_methodologist_chen", decision="accept")
    valid_m = core.json_read(manifest_path)
    resolved = exports.validate_manifest(obs, valid_m, "all")
    assert len(resolved["numbers"]) == 3

    # 4. Mutate ONE sentence of conclusion -> old review IMMEDIATELY becomes stale & rejected!
    valid_m["document"]["sections"][0]["paragraphs"][1] = "Conclusion: causal effect confirmed."
    prev_stale = exports.preview_manifest(obs, valid_m, "all")
    assert prev_stale["ready_for_export"] is False
    assert prev_stale["review_status"] == "stale_review"
    with pytest.raises(ValueError, match="independent content review"):
        exports.validate_manifest(obs, valid_m, "all")


def test_unified_four_environments_blind_loop_isolation_and_honest_early_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    obs = _make_general_fixture(tmp_path, monkeypatch, "obs_blind_loop")
    base = ModelConfig(provider="local_callable", model="frozen-base-v1", version="2026.11")
    envs = environments.default_environments(obs / "workflow" / "environments", base)
    assert tuple(envs.keys()) == environments.ENV_IDS
    # Each environment keeps independent state_dir and tools while sharing base model
    assert len({e.state_dir for e in envs.values()}) == 4
    assert envs["statistical_analysis"].model_config.model == "frozen-base-v1"

    # Case A: Round 1 fails (unweighted estimate), blind reviewer catches it, Round 2 fixes it -> accepted in 2 rounds
    def author_fn(req: ModelRequest, cfg: ModelConfig):
        if "allowed_feedback" not in req.user_payload:
            return {"estimate": 0.4732, "note": "initial draft"}
        return {"estimate": 0.3935, "note": "revised with survey weights"}

    def reviewer_fn(req: ModelRequest, cfg: ModelConfig):
        if req.role == "verify_repairs":
            return {"verified": {k: "fixture: checked revised output against the bound reference"
                                 for k in req.user_payload["findings"]}}
        # Verify strict blind isolation: no round, no author, no hidden reference in payload!
        assert "author" not in req.user_payload
        assert "round" not in req.user_payload
        assert "hidden_reference" not in req.user_payload
        sub = req.user_payload["anonymous_submission"]
        if abs(sub["estimate"] - 0.3935) > 1e-4:
            return {"decision": "revise", "actionable_comments": ["Estimate appears unweighted; apply MEC survey weights."]}
        return {"decision": "accept", "actionable_comments": []}

    def scorer(out):
        ok = isinstance(out, dict) and abs(out.get("estimate", 0) - 0.3935) < 1e-4
        return {"passed": ok, "estimate": out.get("estimate") if isinstance(out, dict) else None}

    summary = environments.run_blind_review_loop(
        obs,
        envs["statistical_analysis"],
        "stat-nhanes-dev",
        {"question": "NHANES BMI>=30 women 75-79", "round": 999},  # verify envelope strips forbidden keys too
        {"design_note": "Use MEC survey weights", "author_id": "should_be_stripped"},
        author_runner=CallableRunner(base, author_fn),
        reviewer_runner=CallableRunner(base, reviewer_fn),
        scorer=scorer,
        max_rounds=3,
    )
    assert summary["first_attempt_score"]["passed"] is False
    assert summary["final_revised_score"]["passed"] is True
    assert summary["rounds_executed"] == 2
    assert summary["stopped_reason"] == "blind_review_accepted_no_issues"
    assert summary["accounting"]["model_training"] is False
    assert summary["accounting"]["optimizer_steps"] == 0
    assert all(r["envelope_audit"]["passed"] for r in summary["rounds"])

    # Case B: Clean on Round 1 -> reviewer accepts with zero issues; MUST stop in 1 round (no fabricated edits!)
    summary_clean = environments.run_blind_review_loop(
        obs,
        envs["writing_defense"],
        "write-clean-stop",
        {"packet": "verified"},
        {"limits": "cross-sectional"},
        author_runner=CallableRunner(base, lambda req, cfg: {"estimate": 0.3935, "note": "clean"}),
        reviewer_runner=CallableRunner(base, reviewer_fn),
        scorer=scorer,
        max_rounds=3,
    )
    assert summary_clean["rounds_executed"] == 1
    assert summary_clean["first_attempt_score"]["passed"] is True
    assert summary_clean["final_revised_score"]["passed"] is True
    assert summary_clean["stopped_reason"] == "blind_review_accepted_no_issues"


def test_model_runner_blocks_network_by_default_and_supports_subprocess_runner(tmp_path: Path) -> None:
    net_cfg = ModelConfig(provider="openai_compatible", model="gpt-4o-mini", allow_network=False)
    net_runner = OpenAICompatibleRunner(net_cfg)
    rec = net_runner.invoke(ModelRequest(env_id="topic_protocol", role="author", system_prompt="sys", user_payload={"q": "x"}))
    assert rec.exit_status == "network_blocked"

    # SubprocessRunner works with a local Python worker script (model-agnostic adapter hook!)
    worker = tmp_path / "local_worker.py"
    worker.write_text(
        "import argparse, json\n"
        "p=argparse.ArgumentParser(); p.add_argument('--input'); p.add_argument('--output'); a=p.parse_args()\n"
        "req=json.load(open(a.input, encoding='utf-8'))\n"
        "json.dump({'output': {'echo': req['user_payload']['q'], 'adapter': req['model_config']['adapter_id']}}, open(a.output, 'w', encoding='utf-8'))\n",
        encoding="utf-8",
    )
    adapter_file = tmp_path / "lora_weights.bin"
    adapter_file.write_bytes(b"mock-adapter-bytes-for-hash-check")
    sub_cfg = ModelConfig(provider="local_subprocess", model="qwen-local", adapter_id="survey-lora-v1", adapter_path=str(adapter_file))
    sub_runner = SubprocessRunner(sub_cfg, [sys.executable, str(worker)])
    srec = sub_runner.invoke(ModelRequest(env_id="statistical_analysis", role="author", system_prompt="sys", user_payload={"q": "nhanes"}))
    assert srec.exit_status == "ok"
    assert srec.output == {"echo": "nhanes", "adapter": "survey-lora-v1"}
    assert srec.adapter_sha256 == core.digest(adapter_file)


def test_task_crash_recovery_and_env_cli(tmp_path: Path, monkeypatch) -> None:
    obs = _make_general_fixture(tmp_path, monkeypatch, "obs_recover")
    tasks.plan_tasks(
        obs,
        [{"id": "t-recover", "role": "experiment", "goal": "Recover after interruption", "acceptance": ["recomputed"]}],
        max_revision_rounds=2,
    )
    started = tasks.task_start(obs, "t-recover", "worker-1")
    attempt_id = started["tasks"]["t-recover"]["attempts"][-1]["attempt_id"]
    # Simulate process crash / restart: task was interrupted; task_resume spawns a new attempt linked via resumed_from
    resumed = tasks.task_resume(obs, "t-recover", "worker-2", actor_state="interrupted", reason="process killed")
    attempts = resumed["tasks"]["t-recover"]["attempts"]
    assert len(attempts) == 2
    assert attempts[0]["state"] == "interrupted"
    assert attempts[1]["resumed_from"] == attempt_id
    assert resumed["tasks"]["t-recover"]["state"] == "running"

    # CLI `epistat env list` and `epistat env freeze` work via official entry
    assert environments.main(["list", "--state-root", str(obs / "workflow" / "environments")]) == 0
    freeze_out = tmp_path / "env_freeze.json"
    assert environments.main(["freeze", "statistical_analysis", "--out", str(freeze_out)]) == 0
    frozen = json.loads(freeze_out.read_text(encoding="utf-8"))
    assert frozen["environment"]["env_id"] == "statistical_analysis"
    assert frozen["environment"]["frozen"] is True
    assert len(frozen["frozen_sha256"]) == 64

