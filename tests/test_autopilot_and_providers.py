"""Integration tests for multi-provider HTTP runner, budget/egress guards, and 7-stage autopilot."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import threading
from typing import Any

import pytest

from epistat import autopilot, benchmark, core, memory_bank, writing_render
from epistat.autopilot import AutopilotConfig
from epistat.branch_explorer import BranchSpec
from epistat.model_runner import (
    BudgetTracker,
    CallableRunner,
    ModelConfig,
    ModelRequest,
    OpenAICompatibleRunner,
    build_provider_config,
)


def test_legacy_handoff_does_not_assign_a_design_by_default():
    from epistat import writing_audit

    assert AutopilotConfig.design_family == "general"
    for family in ("general", "unknown", "not_a_survey"):
        assert writing_audit.design_for_family(family) == "general"
    for name in ("observational", "simulation", "survey"):
        assert writing_audit.design_for_family(name) == name
    assert writing_audit.design_for_family("survey_subpopulation") == "survey"


def test_http_provider_runner_wire_retry_multimodal_budget_and_egress_guards() -> None:
    """Exercise real urllib HTTP wire path over 127.0.0.1 without touching external networks."""
    state = {"calls": 0, "saw_image_url": False}

    class MockHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:
            state["calls"] += 1
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            user_msg = body["messages"][1]["content"]
            if isinstance(user_msg, list) and any(p.get("type") == "image_url" for p in user_msg):
                state["saw_image_url"] = True

            # First call simulates transient HTTP 429 to prove automatic retry works!
            if state["calls"] == 1:
                self.send_response(429)
                self.end_headers()
                self.wfile.write(b'{"error":"rate_limited"}')
                return

            resp = {
                "model": body["model"],
                "choices": [{"message": {"content": "```json\n{\"decision\": \"accept\", \"issues\": []}\n```"}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 30},
            }
            payload = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = HTTPServer(("127.0.0.1", 0), MockHandler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        budget = BudgetTracker(max_calls=1, max_cost_usd=0.10)
        cfg = build_provider_config(
            "local_http",
            model="qwen-vl-local",
            allow_network=True,
            base_url=f"http://127.0.0.1:{port}/v1",
        )
        runner = OpenAICompatibleRunner(cfg, budget=budget, max_retries=2)
        rec = runner.invoke(ModelRequest(
            env_id="writing_defense",
            role="vlm_visual_reviewer",
            system_prompt="Review chart",
            user_payload={"caption": "Test", "image_data_uri": "data:image/png;base64,iVBORw0KGgo="},
        ))
        assert rec.exit_status == "ok"
        assert rec.output == {"decision": "accept", "issues": []}
        assert state["calls"] == 2  # 1st was 429, 2nd succeeded!
        assert state["saw_image_url"] is True
        assert budget.calls == 1

        # Second call MUST hit max_calls budget cap without hitting server!
        rec2 = runner.invoke(ModelRequest(
            env_id="writing_defense",
            role="vlm_visual_reviewer",
            system_prompt="Review chart",
            user_payload={"caption": "Test2"},
        ))
        assert rec2.exit_status == "budget_exhausted"
        assert state["calls"] == 2  # server never touched!
    finally:
        server.shutdown()
        server.server_close()

    # External host MUST block private data_visibility even if allow_network=True!
    ext_cfg = build_provider_config("deepseek", allow_network=True)
    ext_runner = OpenAICompatibleRunner(ext_cfg)
    priv_rec = ext_runner.invoke(ModelRequest(
        env_id="topic_protocol",
        role="author",
        system_prompt="sys",
        user_payload={"secret": "patient_data"},
        metadata={"data_visibility": "private"},
    ))
    assert priv_rec.exit_status == "private_egress_blocked"


def _valid_nhanes_r(cond: str = "domain == 1") -> str:
    return (
        "suppressPackageStartupMessages(library(survey))\n"
        "args <- commandArgs(trailingOnly=TRUE)\n"
        "df <- read.csv(args[1])\nstopifnot(nrow(df) > 0L, !all(is.na(df)))\n"
        "des <- svydesign(ids=~psu, strata=~stratum, weights=~wt, data=df, nest=TRUE)\n"
        f"sub <- subset(des, {cond})\n"
        "m <- svymean(~value, sub, na.rm=TRUE)\n"
        "est <- as.numeric(coef(m)); se <- as.numeric(SE(m))\n"
        "obs <- df[df$domain == 1 & !is.na(df$value), ]\n"
        "df_deg <- max(1L, nrow(unique(obs[, c('stratum','psu')])) - length(unique(obs$stratum)))\n"
        "tc <- qt(0.975, df=df_deg)\n"
        "out <- sprintf('{\"n_observed\":%d,\"df\":%d,\"estimate\":%.10f,\"se\":%.10f,\"ci_low\":%.10f,\"ci_high\":%.10f}',"
        "nrow(obs), df_deg, est, se, est-tc*se, est+tc*se)\n"
        "writeLines(out, args[2])\n"
    )


def _make_nhanes_autopilot_config(tmp_path: Path, checkpoint_mode: str = "autonomous", bank_path: Path | None = None) -> AutopilotConfig:
    dict_path = tmp_path / "dict.json"
    core.json_write(dict_path, {
        "variables": {
            "stratum": "SDMVSTRA",
            "psu": "SDMVPSU",
            "wt": "WTMEC2YR",
            "domain": "Women 75-79",
            "value": "BMI >= 30",
        }
    })
    proposal = {
        "proposal_id": "nhanes-auto-001",
        "public_health_question": "What is the design-weighted cross-sectional prevalence of BMI>=30 among women aged 75-79?",
        "target_population": "US civilian non-institutionalized women aged 75-79 (NHANES 2015-2016)",
        "estimand": "Survey-weighted cross-sectional prevalence proportion (non-causal)",
        "exposure_field": "domain",
        "outcome_field": "value",
        "temporal_order_requirement": "cross_sectional_descriptive",
        "sampling_design": {"strata": "stratum", "psu": "psu", "weight": "wt"},
        "alternative_explanations": ["Non-response bias in MEC examination"],
        "stop_conditions": ["Abandon if complex survey design variables are absent"],
        "null_effect_plausible": True,
        "min_intersection_n": 100,
    }
    branches = [
        BranchSpec(
            branch_id="primary_weighted",
            role="primary",
            description="Primary MEC survey-weighted domain proportion",
            task_prompt="Write R code for primary NHANES weighted subpopulation proportion.",
            design_family="survey_subpopulation",
            scale="proportion",
            metadata={"measure": "PROPORTION", "population": "Women 75-79", "outcome": "BMI >=30",
                      "contrast": "domain prevalence", "reference": "none", "time_window": "2015-16", "unit": "fraction", "adjustment": "none"},
        ),
        BranchSpec(
            branch_id="sens_trim_top1pct",
            role="sensitivity",
            description="Sensitivity excluding extreme top 1% MEC weights",
            task_prompt="Write R code for trimmed-weight sensitivity proportion.",
            r_code=_valid_nhanes_r("domain == 1 & wt < quantile(df$wt, 0.99)"),
            design_family="survey_subpopulation",
            scale="proportion",
            metadata={"measure": "PROPORTION", "population": "Women 75-79", "outcome": "BMI >=30",
                      "contrast": "domain prevalence", "reference": "none", "time_window": "2015-16", "unit": "fraction", "adjustment": "none"},
        ),
    ]
    return AutopilotConfig(
        study_id="nhanes_autopilot_e2e",
        title="NHANES 2015-2016 Complex Survey Prevalence and Sensitivity Analysis",
        proposal=proposal,
        data_csv=benchmark.DEV_DATA,
        branches=branches,
        dictionary_path=dict_path,
        design_family="survey_subpopulation",
        checkpoint_mode=checkpoint_mode,
        review_tier="adversarial_peer",
        scale_percent=True,
        x_label="Weighted Prevalence Proportion (95% CI)",
        claims_to_verify=[{
            "claim_id": "C1",
            "source_id": "LUMLEY-2020",
            "quote": "domain estimation must retain the full survey design",
            "source_text": "In complex surveys, domain estimation must retain the full survey design to keep variance unbiased.",
        }],
        memory_bank_path=bank_path,
    )


def test_full_seven_stage_autopilot_self_heal_cross_model_review_vlm_and_memory_evolution(tmp_path: Path) -> None:
    bank_path = tmp_path / "shared_guardbook.json"
    cfg = _make_nhanes_autopilot_config(tmp_path, bank_path=bank_path)

    # Cross-model adversarial runners (distinct provider & model!)
    author_cfg = ModelConfig(provider="deepseek", model="deepseek-author-sim")
    reviewer_cfg = ModelConfig(provider="openai", model="openai-reviewer-sim")
    vlm_cfg = ModelConfig(provider="openai", model="gpt4o-vlm-sim")

    vlm_calls = {"n": 0}

    def author_handler(req: ModelRequest, c: ModelConfig) -> dict:
        if req.role == "r_sandbox_author":
            # Round 1 hits deliberate survey pre-filter antipattern -> blocked by r_sandbox static guard -> Round 2 heals!
            if req.user_payload["heal_round"] == 1:
                return {"r_code": "sub <- subset(df, domain == 1); des <- survey::svydesign(ids=~psu, strata=~stratum, weights=~wt, data=sub)"}
            return {"r_code": _valid_nhanes_r("domain == 1")}
        # Writing environment: Round 1 leaks hardcoded digit -> blind reviewer catches -> Round 2 uses clean {{number:...}}!
        defaults = req.user_payload["task_input"]["default_bound_drafts"]
        if "allowed_feedback" not in req.user_payload:
            return {**defaults, "results.md": defaults["results.md"] + "Hardcoded 99.9% leak.\n"}
        return defaults

    def reviewer_handler(req: ModelRequest, c: ModelConfig) -> dict:
        if req.role == "verify_repairs":
            return {"verified": {k: "fixture: checked revised output against the bound reference"
                                 for k in req.user_payload["findings"]}}
        sub = req.user_payload["anonymous_submission"]
        allowed = req.user_payload["allowed_evidence"]
        assert allowed["selected_estimand"]["fields"]["population"] == "Women 75-79"
        assert allowed["selected_estimand"]["fields"]["time_window"] == "2015-16"
        assert allowed["proposed_estimand"] == cfg.proposal["estimand"]
        assert allowed["proposed_population"] == cfg.proposal["target_population"]
        assert allowed["proposed_question"] == cfg.proposal["public_health_question"]
        assert "alternatives" not in allowed["selected_estimand"]
        issues = writing_render.check_unbound_digits(sub["results.md"].encode("utf-8"), label="results.md")
        if issues:
            return {"decision": "revise", "actionable_comments": ["Remove unbound hardcoded digit; bind every numeric value via {{number:...}}."]}
        return {"decision": "accept", "actionable_comments": []}

    def vlm_handler(req: ModelRequest, c: ModelConfig) -> dict:
        vlm_calls["n"] += 1
        # Simulate VLM requesting wider padding on 1st pass -> triggers auto re-render -> accepts on 2nd pass!
        if vlm_calls["n"] == 1:
            return {"decision": "revise", "issues": ["Increase figure outer margin padding for projection clarity."]}
        return {"decision": "accept", "issues": []}

    manifest = autopilot.run_autopilot(
        cfg,
        tmp_path / "run_1",
        author_runner=CallableRunner(author_cfg, author_handler),
        reviewer_runner=CallableRunner(reviewer_cfg, reviewer_handler),
        vlm_runner=CallableRunner(vlm_cfg, vlm_handler),
    )
    assert manifest["status"] == "completed"
    assert len(manifest["completed_stages"]) == 7
    assert manifest["cross_model_pairing"]["cross_model_adversarial"] is True
    assert manifest["accounting"]["model_training"] is False
    assert manifest["accounting"]["optimizer_steps"] == 0
    assert manifest["accounting"]["human_visual_signoff"] == "pending"

    # Verify Stage 2 self-heal & anti-P-hacking lock
    s2 = manifest["stage_outputs"]["S2_MULTI_BRANCH_SANDBOX"]
    assert s2["anti_p_hacking_lock"] is True
    assert s2["decision"] == "proceed"
    assert s2["branches_passed"] == 2

    # Verify Stage 3 verbatim quote grounding
    assert manifest["stage_outputs"]["S3_EVIDENCE_GROUNDING"]["all_verbatim_matched"] is True

    # Verify Stage 4 blind review caught unbound digit on R1 and accepted clean draft on R2
    s4 = manifest["stage_outputs"]["S4_CROSS_MODEL_BLIND_REVIEW"]
    assert s4["first_attempt_score"]["passed"] is False
    assert s4["final_revised_score"]["passed"] is True
    assert s4["rounds_executed"] == 2

    # Verify Stage 5 emitted ALL 7 data-chained deliverables with bound 39.35%
    pub = Path(manifest["stage_outputs"]["S5_DATA_CHAINED_PUBLICATION"]["published_dir"])
    for fname in ("results.md", "table.md", "speech.md", "manuscript.tex", "sensitivity_forest.png", "brief.docx", "slides.pptx"):
        assert (pub / fname).is_file()
    assert "39.35%" in (pub / "results.md").read_text(encoding="utf-8")
    assert "39.35\\%" in (pub / "manuscript.tex").read_text(encoding="utf-8")
    assert "39.35%" in writing_render.read_ooxml_text(pub / "brief.docx")
    assert "39.35%" in writing_render.read_ooxml_text(pub / "slides.pptx")

    s5 = manifest["stage_outputs"]["S5_DATA_CHAINED_PUBLICATION"]
    assert s5["used_reviewed_author_drafts"] and s5["writing_scope"] == "results_brief_only"
    assert "Oral Presentation" not in (pub / "manuscript.tex").read_text(encoding="utf-8")
    assert "UNVERIFIED" in (pub / "writing_brief.md").read_text(encoding="utf-8")
    packet = core.json_read(pub.parent / "s5_fact_packet.json")
    assert s5["estimand_check"]["review"] == "independent_review_required"
    selected = packet["analysis_scope"]["selected"]
    brief = (pub / "writing_brief.md").read_text(encoding="utf-8")
    assert selected["source"] in brief and selected["source_sha256"] in brief and "Women 75-79" in brief
    for item in packet["facts"].values():
        name, pointer = item["source"].split("#")
        assert core.digest(pub.parent / name) == item["source_sha256"]
        assert writing_render.resolve_json_pointer(core.json_read(pub.parent / name), pointer) is not None

    # Verify Stage 6 VLM visual auto-repair succeeded
    s6 = manifest["stage_outputs"]["S6_VISUAL_AND_INTEGRITY_QA"]
    assert s6["automated_visual_qa_passed"] is True
    assert s6["visual_repaired_automatically"] is True
    assert s5["deliverables"]["sensitivity_forest.png"] == core.digest(pub / "sensitivity_forest.png")
    assert manifest["resolution"]["state"] == "needs_work"
    assert "evidence:C1" in manifest["resolution"]["pending"]
    assert vlm_calls["n"] == 2
    manifest_hash = core.digest(tmp_path / "run_1" / "autopilot_manifest.json")
    assert autopilot.run_autopilot(
        cfg, tmp_path / "run_1",
        author_runner=CallableRunner(author_cfg, author_handler),
        reviewer_runner=CallableRunner(reviewer_cfg, reviewer_handler),
        vlm_runner=CallableRunner(vlm_cfg, vlm_handler),
        resume=True,
    ) == manifest
    assert vlm_calls["n"] == 2
    assert core.digest(tmp_path / "run_1" / "autopilot_manifest.json") == manifest_hash

    # Verify Stage 7 distilled lessons into shared zero-leakage guardbook!
    bank = memory_bank.MemoryBank(bank_path)
    lessons = bank.retrieve(family="survey_subpopulation", limit=5)
    assert len(lessons) >= 2
    assert any("survey::subset()" in l["checklist_rule"] for l in lessons)


def test_autopilot_human_checkpoint_pause_and_resume_skips_completed_stages(tmp_path: Path) -> None:
    cfg_pause = _make_nhanes_autopilot_config(tmp_path, checkpoint_mode="checkpoint_after_analysis")
    cfg_pause.branches[0] = BranchSpec(
        branch_id="primary_weighted",
        role="primary",
        description="Static primary",
        task_prompt="primary",
        r_code=_valid_nhanes_r("domain == 1"),
        design_family="survey_subpopulation",
        scale="proportion",
    )
    author = CallableRunner(ModelConfig(provider="deepseek", model="m-author"), lambda req, c: req.user_payload["task_input"]["default_bound_drafts"])
    reviewer = CallableRunner(ModelConfig(provider="openai", model="m-reviewer"), lambda req, c: {"decision": "accept", "actionable_comments": []})

    run_dir = tmp_path / "run_ckpt"
    paused = autopilot.run_autopilot(cfg_pause, run_dir, author_runner=author, reviewer_runner=reviewer)
    assert paused["status"] == "paused_for_human_checkpoint"
    assert paused["paused_after"] == "S2_MULTI_BRANCH_SANDBOX"
    assert paused["completed_stages"] == ["S1_FEASIBILITY_AND_MEMORY", "S2_MULTI_BRANCH_SANDBOX"]

    # Resume seamlessly in autonomous mode from checkpoint.json!
    cfg_resume = replace(cfg_pause, checkpoint_mode="autonomous")
    checkpoint_hash = core.digest(run_dir / "checkpoint.json")
    with pytest.raises(ValueError, match="configuration_sha256"):
        autopilot.run_autopilot(replace(cfg_resume, title="Changed plan"), run_dir,
                                author_runner=author, reviewer_runner=reviewer, resume=True)
    different_model = CallableRunner(replace(author.config, model="changed-author"), lambda req, config: {})
    with pytest.raises(ValueError, match="author_sha256"):
        autopilot.run_autopilot(cfg_resume, run_dir, author_runner=different_model,
                                reviewer_runner=reviewer, resume=True)
    summary = Path(paused["stage_outputs"][autopilot.STAGES[1]]["summary_path"])
    original = summary.read_bytes()
    summary.write_bytes(original + b"\n")
    with pytest.raises(ValueError, match="Checkpoint stage output changed"):
        autopilot.run_autopilot(cfg_resume, run_dir, author_runner=author, reviewer_runner=reviewer, resume=True)
    summary.write_bytes(original)
    assert core.digest(run_dir / "checkpoint.json") == checkpoint_hash

    resumed = autopilot.run_autopilot(cfg_resume, run_dir, author_runner=author, reviewer_runner=reviewer, resume=True)
    assert resumed["status"] == "completed"
    assert len(resumed["completed_stages"]) == 7
    assert resumed["human_interventions"] == 1


def test_interrupted_analysis_preserves_partial_files_and_rebinds_results(tmp_path):
    cfg = _make_nhanes_autopilot_config(tmp_path, checkpoint_mode="checkpoint_after_feasibility")
    cfg.branches[0] = replace(cfg.branches[0], r_code=_valid_nhanes_r())
    runner = CallableRunner(ModelConfig(), lambda req, c: req.user_payload["task_input"]["default_bound_drafts"])
    reviewer = CallableRunner(ModelConfig(), lambda *_: {"decision": "accept", "actionable_comments": []})
    dest = tmp_path / "interrupted"
    autopilot.run_autopilot(cfg, dest, author_runner=runner, reviewer_runner=reviewer)
    old = dest / "s2_branches/branch_exploration_summary.json"
    old.parent.mkdir()
    old.write_text("incomplete", encoding="utf8")
    manifest = autopilot.run_autopilot(replace(cfg, checkpoint_mode="autonomous"), dest,
                                       author_runner=runner, reviewer_runner=reviewer, resume=True)
    assert old.read_text(encoding="utf8") == "incomplete"
    assert manifest["status"] == "completed"
    for fact in core.json_read(dest / "s5_fact_packet.json")["facts"].values():
        name = fact["source"].split("#")[0]
        assert name.startswith("s2_recovery_") and core.digest(dest / name) == fact["source_sha256"]


def test_resume_before_visual_qa_rejects_changed_figure(tmp_path, monkeypatch):
    cfg = _make_nhanes_autopilot_config(tmp_path)
    cfg.branches[0] = replace(cfg.branches[0], r_code=_valid_nhanes_r())
    author = CallableRunner(ModelConfig(), lambda req, c: req.user_payload["task_input"]["default_bound_drafts"])
    reviewer = CallableRunner(ModelConfig(), lambda *_: {"decision": "accept", "actionable_comments": []})
    dest = tmp_path / "interrupted"

    def stop(*args, **kwargs):
        raise RuntimeError("interrupted at visual QA")

    monkeypatch.setattr(autopilot.visual_qa, "run_visual_qa", stop)
    with pytest.raises(RuntimeError, match="interrupted at visual"):
        autopilot.run_autopilot(cfg, dest, author_runner=author, reviewer_runner=reviewer)
    figure = dest / "s5_published/sensitivity_forest.png"
    figure.write_bytes(b"unreviewed replacement")
    with pytest.raises(ValueError, match="Changed output"):
        autopilot.run_autopilot(cfg, dest, author_runner=author, reviewer_runner=reviewer, resume=True)


def test_autopilot_serializes_writers_and_keeps_abandoned_run_terminal(tmp_path: Path, monkeypatch) -> None:
    cfg = _make_nhanes_autopilot_config(tmp_path)
    csv_path = tmp_path / "input.csv"
    csv_path.write_text("domain,value\n1,0\n", encoding="utf-8")
    cfg = replace(cfg, data_csv=csv_path)

    feasibility_started = threading.Event()
    finish_feasibility = threading.Event()
    challenger_started = threading.Event()

    def abandon(*args, **kwargs):
        assert not feasibility_started.is_set()
        feasibility_started.set()
        assert finish_feasibility.wait(5)
        return {"decision": "abandon", "sample_audit": {"n_intersection": 1}, "blockers": ["Too few rows"]}

    def unexpected(*args, **kwargs):
        pytest.fail("An abandoned run reached a later stage")

    monkeypatch.setattr(autopilot.feasibility, "check_topic_feasibility", abandon)
    monkeypatch.setattr(autopilot.branch_explorer, "explore_branches", unexpected)
    runner = CallableRunner(ModelConfig(), unexpected)
    work_dir = tmp_path / "run"

    def run(**kwargs):
        return autopilot.run_autopilot(cfg, work_dir, author_runner=runner, reviewer_runner=runner, **kwargs)

    def challenge():
        challenger_started.set()
        return run()

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(run)
        try:
            assert feasibility_started.wait(5)
            second = executor.submit(challenge)
            assert challenger_started.wait(5)
        finally:
            finish_feasibility.set()
        terminal = first.result(timeout=10)
        with pytest.raises(ValueError, match="empty output directory"):
            second.result(timeout=10)

    assert terminal["status"] == "abandoned_at_feasibility"
    assert terminal["completed_stages"] == [autopilot.STAGES[0]]
    assert run(resume=True) == terminal

    csv_path.write_text("domain,value\n1,1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="data_sha256"):
        run(resume=True)
