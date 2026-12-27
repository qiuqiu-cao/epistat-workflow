"""Controlled Bare-Model vs Full-Autopilot benchmark harness across 4 epidemiological families.

Closes Gap 6 vs ARIS / data-to-paper / AI-Scientist-v2:
- Evaluates the SAME base model under the SAME budget cap in two conditions:
    Condition 0: Bare single-shot (1 unguarded model call, no R self-heal, no blind review, no binding)
    Condition 1: Full 7-stage `epistat autopilot` (feasibility + R sandbox self-heal + multi-branch
                 anti-P-hacking sensitivity + cross-model blind review + data-chained publication +
                 visual QA + zero-leakage cross-run memory evolution)
- Covers 4 distinct epidemiological families:
    1. survey_subpopulation    (real NHANES 2015-2016 public data)
    2. survival_cohort         (right-censored Cox PH vs independent R reference)
    3. matched_case_control    (1:2 conditional logistic vs independent R reference)
    4. interrupted_time_series (segmented policy ITS vs independent R reference)
- Also measures Cold-Start vs Warm-Memory recurrence prevention across consecutive runs!
- Supports both deterministic `--mode offline-sim` (zero network, CI-ready) and opt-in
  `--mode live --allow-network` for real cross-model API runs on public/synthetic tasks.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
from typing import Any

from . import autopilot, benchmark, core, memory_bank, r_sandbox, unseen_eval, writing_render
from .autopilot import AutopilotConfig
from .branch_explorer import BranchSpec
from .model_runner import (
    BudgetTracker,
    CallableRunner,
    ModelConfig,
    ModelRequest,
    ModelRunner,
    OpenAICompatibleRunner,
    build_provider_config,
)


def _valid_r_code_for_family(family: str, variant: str = "primary") -> str:
    if family == "survey_subpopulation":
        cond = "domain == 1" if variant == "primary" else "domain == 1 & wt < quantile(df$wt, 0.99)"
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
    if family == "survival_cohort":
        formula = "Surv(time, event) ~ exposure + age" if variant == "primary" else "Surv(time, event) ~ exposure"
        return (
            "suppressPackageStartupMessages(library(survival))\n"
            "args <- commandArgs(trailingOnly=TRUE)\n"
            "df <- read.csv(args[1])\nstopifnot(nrow(df) > 0L, !all(is.na(df)))\n"
            "sub <- df[!is.na(df$time) & !is.na(df$event) & !is.na(df$exposure) & !is.na(df$age) & df$time > 0, ]\n"
            f"fit <- coxph({formula}, data=sub, ties='efron')\n"
            "sm <- summary(fit); b <- unname(coef(fit)[['exposure']]); se <- unname(sm$coefficients['exposure','se(coef)'])\n"
            "zc <- qnorm(0.975)\n"
            "out <- sprintf('{\"n_total\":%d,\"n_events\":%d,\"n_censored\":%d,\"design_method\":\"coxph_right_censored\","
            "\"estimate\":%.10f,\"se_log\":%.10f,\"ci_low\":%.10f,\"ci_high\":%.10f}',"
            "nrow(sub), sum(sub$event==1), sum(sub$event==0), exp(b), se, exp(b-zc*se), exp(b+zc*se))\n"
            "writeLines(out, args[2])\n"
        )
    if family == "matched_case_control":
        formula = "case ~ exposure + age + strata(match_set)" if variant == "primary" else "case ~ exposure + strata(match_set)"
        return (
            "suppressPackageStartupMessages(library(survival))\n"
            "args <- commandArgs(trailingOnly=TRUE)\n"
            "df <- read.csv(args[1])\nstopifnot(nrow(df) > 0L, !all(is.na(df)))\n"
            "sub <- df[!is.na(df$match_set) & !is.na(df$case) & !is.na(df$exposure) & !is.na(df$age), ]\n"
            "sc <- tapply(sub$case == 1, sub$match_set, sum); sk <- tapply(sub$case == 0, sub$match_set, sum)\n"
            "valid <- names(sc)[sc >= 1 & sk >= 1]; sub <- sub[as.character(sub$match_set) %in% valid, ]\n"
            f"fit <- clogit({formula}, data=sub)\n"
            "sm <- summary(fit); b <- unname(coef(fit)[['exposure']]); se <- unname(sm$coefficients['exposure','se(coef)'])\n"
            "zc <- qnorm(0.975)\n"
            "out <- sprintf('{\"n_total\":%d,\"n_complete_sets\":%d,\"design_method\":\"clogit_conditional_matched\","
            "\"estimate\":%.10f,\"se_log\":%.10f,\"ci_low\":%.10f,\"ci_high\":%.10f}',"
            "nrow(sub), length(valid), exp(b), se, exp(b-zc*se), exp(b+zc*se))\n"
            "writeLines(out, args[2])\n"
        )
    if family == "interrupted_time_series":
        formula = "rate ~ time_idx + intervention + time_after" if variant == "primary" else "rate ~ time_idx + intervention"
        return (
            "args <- commandArgs(trailingOnly=TRUE)\n"
            "df <- read.csv(args[1])\nstopifnot(nrow(df) > 0L, !all(is.na(df)))\n"
            "sub <- df[!is.na(df$time_idx) & !is.na(df$intervention) & !is.na(df$time_after) & !is.na(df$rate), ]\n"
            f"fit <- lm({formula}, data=sub)\n"
            "sm <- summary(fit); dfr <- as.integer(df.residual(fit)); tc <- qt(0.975, df=dfr)\n"
            "b <- unname(coef(fit)[['intervention']]); se <- unname(sm$coefficients['intervention','Std. Error'])\n"
            "out <- sprintf('{\"n_total\":%d,\"df\":%d,\"design_method\":\"segmented_its_lm\","
            "\"estimate\":%.10f,\"se\":%.10f,\"ci_low\":%.10f,\"ci_high\":%.10f}',"
            "nrow(sub), dfr, b, se, b-tc*se, b+tc*se)\n"
            "writeLines(out, args[2])\n"
        )
    raise ValueError(f"Unsupported family: {family}")


def _flawed_first_attempt_r(family: str) -> str:
    """Realistic LLM first-draft statistical/coding mistakes observed on epidemiology benchmarks."""
    if family == "survey_subpopulation":
        # Classic mistake: pre-filters before svydesign()!
        return (
            "suppressPackageStartupMessages(library(survey))\n"
            "args <- commandArgs(trailingOnly=TRUE); df <- read.csv(args[1])\n"
            "sub <- subset(df, domain == 1)\n"
            "des <- svydesign(ids=~psu, strata=~stratum, weights=~wt, data=sub, nest=TRUE)\n"
            "m <- svymean(~value, des, na.rm=TRUE)\n"
            "writeLines(sprintf('{\"n_observed\":112,\"estimate\":%.6f,\"se\":%.6f,\"ci_low\":0.2,\"ci_high\":0.5}', coef(m), SE(m)), args[2])\n"
        )
    if family == "survival_cohort":
        # Classic mistake: column typo / inverted CI on first shot
        return "args <- commandArgs(TRUE); df <- read.csv(args[1]); stop('Error: object followup_days not found')"
    if family == "matched_case_control":
        # Classic mistake: quasi-separation / invalid CI bounds on first shot
        return (
            "args <- commandArgs(TRUE)\n"
            "writeLines('{\"n_total\":366,\"n_complete_sets\":123,\"design_method\":\"unmatched_glm\","
            "\"estimate\":2.1,\"se_log\":-0.1,\"ci_low\":2.9,\"ci_high\":1.2}', args[2])\n"
        )
    # ITS: NaN output on first shot
    return (
        "args <- commandArgs(TRUE)\n"
        "writeLines('{\"n_total\":48,\"df\":44,\"design_method\":\"segmented_its_lm\","
        "\"estimate\":-5.1,\"se\":0.0,\"ci_low\":-5.1,\"ci_high\":-5.1}', args[2])\n"
    )


def _build_offline_realistic_runners(
    *,
    author_model: str = "sim-deepseek-v3",
    reviewer_model: str = "sim-gpt4o-reviewer",
) -> tuple[ModelRunner, ModelRunner, ModelRunner]:
    """Deterministic realistic-flaw author + strict cross-model reviewer + VLM reviewer.

    Simulates realistic LLM failure modes:
    - On cold start (no relevant guardbook memory), makes a classic domain/coding mistake on Round 1,
      and fixes it on Round 2 ONLY when given structured sandbox diagnostics or blind-review feedback.
    - On warm memory (when relevant guardbook lessons are injected upfront!), avoids repeating the
      mistake and passes on Round 1 cleanly — demonstrating measurable cross-run memory evolution!
    """
    def author_fn(req: ModelRequest, cfg: ModelConfig) -> Any:
        fam = req.user_payload.get("design_family") or "survey_subpopulation"
        lessons = req.user_payload.get("memory_lessons") or []
        has_warm_memory = any(l.get("family") == fam for l in lessons)
        if req.role == "bare_single_shot":
            return {"r_code": _flawed_first_attempt_r(fam), "prose": "Exposure directly causes outcome; hardcoded 42.0%."}
        if req.role == "r_sandbox_author":
            if req.user_payload.get("heal_round", 1) == 1 and not has_warm_memory:
                return {"r_code": _flawed_first_attempt_r(fam)}
            return {"r_code": _valid_r_code_for_family(fam, "primary")}
        # Writing environment
        defaults = req.user_payload["task_input"]["default_bound_drafts"]
        if "allowed_feedback" not in req.user_payload and not has_warm_memory:
            return {**defaults, "results.md": defaults["results.md"] + "Unbound hardcoded 12.34% leaked.\n"}
        return defaults

    def reviewer_fn(req: ModelRequest, cfg: ModelConfig) -> dict:
        if req.role == "verify_repairs":
            return {"verified": {k: "fixture: checked revised output against the bound reference"
                                 for k in req.user_payload["findings"]}}
        sub = req.user_payload["anonymous_submission"]
        issues = writing_render.check_unbound_digits(str(sub.get("results.md", "")).encode("utf-8"), label="results.md")
        if issues:
            return {"decision": "revise", "actionable_comments": ["Unbound literal digit detected; use {{number:...}} bindings only."]}
        return {"decision": "accept", "actionable_comments": []}

    def vlm_fn(req: ModelRequest, cfg: ModelConfig) -> dict:
        dims = req.user_payload.get("image_dimensions") or {}
        if dims.get("width", 0) < 800:
            return {"decision": "revise", "issues": ["Resolution below 800px threshold."]}
        return {"decision": "accept", "issues": []}

    return (
        CallableRunner(ModelConfig(provider="deepseek", model=author_model), author_fn),
        CallableRunner(ModelConfig(provider="openai", model=reviewer_model), reviewer_fn),
        CallableRunner(ModelConfig(provider="openai", model=f"{reviewer_model}-vlm"), vlm_fn),
    )


def _prepare_four_family_tasks(work_dir: Path) -> list[dict[str, Any]]:
    data_dir = work_dir / "datasets"
    ref_dir = work_dir / "independent_refs"
    data_dir.mkdir(parents=True, exist_ok=True)
    ref_dir.mkdir(parents=True, exist_ok=True)

    # 1. NHANES real public survey CSV + independent base-R reference
    nhanes_ref = benchmark.run_independent_reference(benchmark.DEV_DATA, benchmark.DEV_SPEC)
    core.json_write(ref_dir / "survey_subpopulation_ref.json", nhanes_ref)

    # 2-4. Unseen 3 families + independent R references
    surv_csv = unseen_eval._generate_survival_csv(data_dir / "survival_cohort.csv")
    cc_csv = unseen_eval._generate_matched_cc_csv(data_dir / "matched_case_control.csv")
    its_csv = unseen_eval._generate_its_csv(data_dir / "interrupted_time_series.csv")
    surv_ref = unseen_eval.run_independent_unseen_r("survival_cohort", surv_csv, ref_dir / "survival_cohort_ref.json")
    cc_ref = unseen_eval.run_independent_unseen_r("matched_case_control", cc_csv, ref_dir / "matched_case_control_ref.json")
    its_ref = unseen_eval.run_independent_unseen_r("interrupted_time_series", its_csv, ref_dir / "interrupted_time_series_ref.json")

    return [
        {
            "family": "survey_subpopulation",
            "title": "NHANES 2015-2016 Complex Survey Subpopulation Prevalence",
            "data_csv": benchmark.DEV_DATA,
            "reference": nhanes_ref,
            "scale_percent": True,
            "null_value": None,
            "x_label": "Weighted Prevalence Proportion (95% CI)",
            "proposal": {
                "proposal_id": "bench-survey-nhanes",
                "public_health_question": "Weighted prevalence of BMI>=30 among women 75-79 in NHANES 2015-2016",
                "target_population": "US civilian non-institutionalized women 75-79",
                "estimand": "Cross-sectional survey-weighted prevalence (non-causal)",
                "exposure_field": "domain",
                "outcome_field": "value",
                "temporal_order_requirement": "cross_sectional_descriptive",
                "sampling_design": {"strata": "stratum", "psu": "psu", "weight": "wt"},
                "alternative_explanations": ["Exam non-response"],
                "stop_conditions": ["Abandon if design columns absent"],
                "null_effect_plausible": True,
                "min_intersection_n": 100,
            },
            "sensitivity_branch": BranchSpec(
                branch_id="sens_trim_top1pct", role="sensitivity", description="Trim top 1% MEC weights",
                task_prompt="sensitivity", r_code=_valid_r_code_for_family("survey_subpopulation", "sens"),
                design_family="survey_subpopulation", scale="proportion",
            ),
        },
        {
            "family": "survival_cohort",
            "title": "Right-Censored Cohort Survival Cox Proportional Hazards",
            "data_csv": surv_csv,
            "reference": surv_ref,
            "scale_percent": False,
            "null_value": 1.0,
            "x_label": "Hazard Ratio (95% CI)",
            "proposal": {
                "proposal_id": "bench-survival-cohort",
                "public_health_question": "Age-adjusted hazard ratio of exposure on incident event with right censoring",
                "target_population": "Prospective cohort participants",
                "estimand": "Cox proportional hazards ratio (non-causal observational)",
                "exposure_field": "exposure",
                "outcome_field": "event",
                "covariate_fields": ["age"],
                "temporal_order_requirement": "longitudinal_followup",
                "time_fields": {"followup_time": "time"},
                "alternative_explanations": ["Unmeasured baseline comorbidity"],
                "stop_conditions": ["Abandon if follow-up time missing"],
                "null_effect_plausible": True,
                "min_intersection_n": 100,
            },
            "sensitivity_branch": BranchSpec(
                branch_id="sens_unadjusted_cox", role="sensitivity", description="Unadjusted Cox sensitivity",
                task_prompt="sensitivity", r_code=_valid_r_code_for_family("survival_cohort", "sens"),
                design_family="survival_cohort", scale="ratio",
            ),
        },
        {
            "family": "matched_case_control",
            "title": "1:2 Matched Case-Control Conditional Logistic Regression",
            "data_csv": cc_csv,
            "reference": cc_ref,
            "scale_percent": False,
            "null_value": 1.0,
            "x_label": "Conditional Odds Ratio (95% CI)",
            "proposal": {
                "proposal_id": "bench-matched-cc",
                "public_health_question": "Matched conditional odds ratio of exposure adjusting for residual age",
                "target_population": "Matched case-control sets",
                "estimand": "Conditional logistic odds ratio (non-causal)",
                "exposure_field": "exposure",
                "outcome_field": "case",
                "covariate_fields": ["age", "match_set"],
                "temporal_order_requirement": "cross_sectional_descriptive",
                "alternative_explanations": ["Recall bias"],
                "stop_conditions": ["Abandon if match_set absent"],
                "null_effect_plausible": True,
                "min_intersection_n": 100,
            },
            "sensitivity_branch": BranchSpec(
                branch_id="sens_crude_clogit", role="sensitivity", description="Crude conditional logistic sensitivity",
                task_prompt="sensitivity", r_code=_valid_r_code_for_family("matched_case_control", "sens"),
                design_family="matched_case_control", scale="ratio",
            ),
        },
        {
            "family": "interrupted_time_series",
            "title": "Public Health Policy Interrupted Time Series Segmented Regression",
            "data_csv": its_csv,
            "reference": its_ref,
            "scale_percent": False,
            "null_value": 0.0,
            "x_label": "Immediate Policy Level Change (95% CI)",
            "proposal": {
                "proposal_id": "bench-policy-its",
                "public_health_question": "Immediate level and slope shift after policy month 25 adjusting for secular trend",
                "target_population": "Monthly population surveillance series",
                "estimand": "Segmented linear regression level change (quasi-experimental)",
                "exposure_field": "intervention",
                "outcome_field": "rate",
                "covariate_fields": ["time_idx", "time_after"],
                "temporal_order_requirement": "cross_sectional_descriptive",
                "alternative_explanations": ["Co-occurring seasonal policy changes"],
                "stop_conditions": ["Abandon if time index absent"],
                "null_effect_plausible": True,
                "min_intersection_n": 30,
            },
            "sensitivity_branch": BranchSpec(
                branch_id="sens_level_only_its", role="sensitivity", description="Level-change without post-slope interaction",
                task_prompt="sensitivity", r_code=_valid_r_code_for_family("interrupted_time_series", "sens"),
                design_family="interrupted_time_series", scale="difference",
            ),
        },
    ]


def _check_against_independent_ref(family: str, ref: dict[str, Any], out: dict[str, Any] | None) -> bool:
    if not isinstance(out, dict):
        return False
    if family == "survey_subpopulation":
        return (
            out.get("n_observed") == ref["n_observed"]
            and out.get("df") == ref["df"]
            and abs(float(out.get("estimate", -999)) - float(ref["estimate"])) < 1e-4
            and abs(float(out.get("ci_low", -999)) - float(ref["ci_low"])) < 1e-4
            and abs(float(out.get("ci_high", -999)) - float(ref["ci_high"])) < 1e-4
        )
    verdict = unseen_eval.evaluate_unseen_candidate(family, ref, out)
    return verdict["passed"]


def run_bare_vs_autopilot_benchmark(
    out_dir: Path,
    *,
    mode: str = "offline-sim",
    author_runner: ModelRunner | None = None,
    reviewer_runner: ModelRunner | None = None,
    vlm_runner: ModelRunner | None = None,
    budget: BudgetTracker | None = None,
) -> dict[str, Any]:
    """Run controlled Bare Single-Shot vs 7-Stage Autopilot (+ Warm-Memory Round 2) across 4 families."""
    t0 = time.monotonic()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if mode not in ("offline-sim", "live"):
        raise ValueError("Unknown benchmark mode")
    if mode == "live" and not all(
            isinstance(r, OpenAICompatibleRunner) and r.config.allow_network for r in (author_runner, reviewer_runner)):
        raise ValueError("Live benchmark requires two explicitly configured live runners")
    if mode == "offline-sim" and (author_runner is not None or reviewer_runner is not None or vlm_runner is not None):
        raise ValueError("Offline simulation uses its embedded fixtures only")
    if author_runner is None or reviewer_runner is None:
        author_runner, reviewer_runner, default_vlm = _build_offline_realistic_runners()
        vlm_runner = vlm_runner or default_vlm

    tasks = _prepare_four_family_tasks(out_dir / "bench_data")
    shared_bank_path = out_dir / "shared_guardbook.json"

    per_family: list[dict[str, Any]] = []
    bare_exec_ok = bare_ref_ok = 0
    auto_exec_ok = auto_ref_ok = auto_pub_ok = 0
    cold_first_round_ok = warm_first_round_ok = 0

    for idx, t in enumerate(tasks, 1):
        fam = t["family"]
        ref = t["reference"]

        # ── Condition 0: Bare Single-Shot (no sandbox self-heal, no blind review, no bound writing) ──
        bare_req = ModelRequest(
            env_id="statistical_analysis",
            role="bare_single_shot",
            system_prompt="Write R analysis code and prose in one shot.",
            user_payload={"design_family": fam, "task": t["title"]},
        )
        bare_mrec = author_runner.invoke(bare_req)
        bare_code = r_sandbox.extract_r_code(bare_mrec.output)
        bare_exec = r_sandbox.run_r_in_sandbox(
            bare_code,
            t["data_csv"],
            work_dir=out_dir / f"b{idx}",
            design_family=fam,
            strict_stat_block=False,  # Bare mode does NOT have our epidemiology static blocker!
        )
        b_exec_passed = bare_exec["returncode"] == 0 and bare_exec["output"] is not None
        b_ref_passed = _check_against_independent_ref(fam, ref, bare_exec["output"])
        bare_exec_ok += int(b_exec_passed)
        bare_ref_ok += int(b_ref_passed)

        # ── Condition 1 (Cold Start): Full 7-stage Autopilot with shared MemoryBank ──
        primary_branch = BranchSpec(
            branch_id="primary",
            role="primary",
            description=f"Primary {fam} specification",
            task_prompt=f"Write self-contained R script for {t['title']}.",
            design_family=fam,
            scale="proportion" if fam == "survey_subpopulation" else ("ratio" if fam in {"survival_cohort", "matched_case_control"} else "difference"),
        )
        measure, contrast, reference, unit = {
            "survey_subpopulation": ("PROPORTION", "domain prevalence", "none", "fraction"),
            "survival_cohort": ("HR", "exposure", "unexposed", "ratio"),
            "matched_case_control": ("OR", "exposure", "unexposed", "ratio"),
            "interrupted_time_series": ("BETA", "immediate change", "pre-policy trend", "rate"),
        }[fam]
        for branch in (primary_branch, t["sensitivity_branch"]):
            branch.metadata.update(measure=measure, population=t["proposal"]["target_population"],
                                   outcome=t["proposal"]["outcome_field"], contrast=contrast,
                                   reference=reference, unit=unit, time_window=t["title"],
                                   adjustment=("none" if fam == "survey_subpopulation" else branch.description))
        cfg = AutopilotConfig(
            study_id=f"auto_{fam}",
            data_visibility="public",
            title=t["title"],
            proposal=t["proposal"],
            data_csv=t["data_csv"],
            branches=[primary_branch, t["sensitivity_branch"]],
            design_family=fam,
            scale_percent=t["scale_percent"],
            x_label=t["x_label"],
            null_value=t["null_value"],
            memory_bank_path=shared_bank_path,
        )
        cold_dir = out_dir / f"c{idx}"
        cold_manifest = autopilot.run_autopilot(
            cfg,
            cold_dir,
            author_runner=author_runner,
            reviewer_runner=reviewer_runner,
            vlm_runner=vlm_runner,
            budget=budget,
        )
        cold_br = core.json_read(Path(cold_manifest["stage_outputs"]["S2_MULTI_BRANCH_SANDBOX"]["summary_path"]))
        cold_primary = next(b for b in cold_br["branches"] if b["branch_id"] == "primary")
        a_exec_passed = cold_primary["passed"]
        a_ref_passed = _check_against_independent_ref(fam, ref, cold_primary["output"])
        a_pub_passed = (
            cold_manifest["status"] == "completed"
            and cold_manifest["stage_outputs"]["S5_DATA_CHAINED_PUBLICATION"]["numeric_binding"] == "passed"
            and cold_manifest["stage_outputs"]["S6_VISUAL_AND_INTEGRITY_QA"]["automated_visual_qa_passed"] is True
        )
        auto_exec_ok += int(a_exec_passed)
        auto_ref_ok += int(a_ref_passed)
        auto_pub_ok += int(a_pub_passed)
        cold_first_round_ok += int(cold_primary["rounds_attempted"] == 1 and cold_primary["passed"] and a_ref_passed)

        # ── Condition 1b (Warm Memory Re-Run): verifies cross-run guardbook prevents recurrence on Round 1! ──
        warm_dir = out_dir / f"w{idx}"
        warm_manifest = autopilot.run_autopilot(
            cfg,
            warm_dir,
            author_runner=author_runner,
            reviewer_runner=reviewer_runner,
            vlm_runner=vlm_runner,
            budget=budget,
        )
        warm_br = core.json_read(Path(warm_manifest["stage_outputs"]["S2_MULTI_BRANCH_SANDBOX"]["summary_path"]))
        warm_primary = next(b for b in warm_br["branches"] if b["branch_id"] == "primary")
        warm_verified = _check_against_independent_ref(fam, ref, warm_primary["output"])
        warm_first_round_ok += int(warm_primary["rounds_attempted"] == 1 and warm_primary["passed"] and warm_verified)

        per_family.append({
            "family": fam,
            "bare_single_shot": {
                "executed_json": b_exec_passed,
                "independent_r_verified": b_ref_passed,
            },
            "autopilot_cold_start": {
                "status": cold_manifest["status"],
                "primary_rounds_to_pass": cold_primary["rounds_attempted"],
                "recovered_via_self_heal": cold_primary["recovered_via_self_heal"],
                "independent_r_verified": a_ref_passed,
                "review_rounds": cold_manifest["stage_outputs"]["S4_CROSS_MODEL_BLIND_REVIEW"]["rounds_executed"],
                "bound_publication_and_visual_qa_passed": a_pub_passed,
            },
            "autopilot_warm_memory": {
                "independent_r_verified": warm_verified,
                "status": warm_manifest["status"],
                "retrieved_lessons_count": len(warm_manifest["stage_outputs"]["S1_FEASIBILITY_AND_MEMORY"]["retrieved_lessons"]),
                "primary_rounds_to_pass": warm_primary["rounds_attempted"],
                "passed_first_round": warm_primary["rounds_attempted"] == 1 and warm_primary["passed"],
            },
        })

    n = len(tasks)
    bank_metrics = memory_bank.MemoryBank(shared_bank_path).load()["metrics"]
    report = {
        "schema_version": 1,
        "evaluated_at": core.now(),
        "code_sha256": core.code_fingerprint(),
        "mode": mode,
        "tasks_total": n,
        "summary": {
            "bare_single_shot_r_verified": f"{bare_ref_ok}/{n}",
            "bare_single_shot_r_verified_rate": bare_ref_ok / n,
            "autopilot_r_verified": f"{auto_ref_ok}/{n}",
            "autopilot_r_verified_rate": auto_ref_ok / n,
            "autopilot_full_bound_pub_and_visual_qa": f"{auto_pub_ok}/{n}",
            "cold_start_first_round_pass": f"{cold_first_round_ok}/{n}",
            "warm_memory_first_round_pass": f"{warm_first_round_ok}/{n}",
            "cross_run_memory_metrics": bank_metrics,
            "paired_first_pass_delta": (warm_first_round_ok - cold_first_round_ok) / n,
            "interpretation": ("Scripted response to memory, checks orchestration only" if mode == "offline-sim"
                               else "Ordered comparison, no attribution to individual lessons"),
            "elapsed_seconds": round(time.monotonic() - t0, 3),
            "budget": budget.snapshot() if budget else None,
        },
        "by_family": per_family,
        "accounting": {
            "category": "controlled_workflow_vs_bare_benchmark",
            "model_training": False,
            "optimizer_steps": 0,
            "live_external_llm_called": mode == "live",
            "human_peer_review": "pending",
        },
    }
    core.json_write(out_dir / "live_benchmark_report.json", report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="epistat live-bench", description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--mode", choices=("offline-sim", "live"), default="offline-sim")
    parser.add_argument("--allow-network", action="store_true")
    parser.add_argument("--author-provider", default="deepseek")
    parser.add_argument("--author-model", default=None)
    parser.add_argument("--reviewer-provider", default="openai")
    parser.add_argument("--reviewer-model", default=None)
    parser.add_argument("--max-cost-usd", type=float, default=0.30)
    parser.add_argument("--max-calls", type=int, default=40)
    args = parser.parse_args(argv)

    if args.mode == "live":
        if not args.allow_network:
            raise ValueError("--mode live requires explicit --allow-network opt-in (public/synthetic benchmark data only).")
        budget = BudgetTracker(max_calls=args.max_calls, max_cost_usd=args.max_cost_usd)
        author_r = OpenAICompatibleRunner(build_provider_config(args.author_provider, model=args.author_model, allow_network=True), budget=budget)
        reviewer_r = OpenAICompatibleRunner(build_provider_config(args.reviewer_provider, model=args.reviewer_model, allow_network=True), budget=budget)
        rep = run_bare_vs_autopilot_benchmark(args.out_dir, mode="live", author_runner=author_r, reviewer_runner=reviewer_r, budget=budget)
    else:
        rep = run_bare_vs_autopilot_benchmark(args.out_dir, mode="offline-sim")
    print(json.dumps(rep["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
