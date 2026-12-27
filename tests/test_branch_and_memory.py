"""Tests for anti-P-hacking multi-branch explorer and zero-leakage cross-run memory bank."""
from __future__ import annotations

from pathlib import Path

import pytest

from epistat import benchmark, branch_explorer, memory_bank
from epistat.branch_explorer import BranchSpec


def _nhanes_survey_r(extra_filter: str = "domain == 1") -> str:
    return (
        "suppressPackageStartupMessages(library(survey))\n"
        "args <- commandArgs(trailingOnly=TRUE)\n"
        "df <- read.csv(args[1])\nstopifnot(nrow(df) > 0L, !all(is.na(df)))\n"
        "des <- svydesign(ids=~psu, strata=~stratum, weights=~wt, data=df, nest=TRUE)\n"
        f"sub <- subset(des, {extra_filter})\n"
        "m <- svymean(~value, sub, na.rm=TRUE)\n"
        "est <- as.numeric(coef(m)); se <- as.numeric(SE(m))\n"
        "obs <- df[df$domain == 1 & !is.na(df$value), ]\n"
        "df_deg <- max(1L, nrow(unique(obs[, c('stratum','psu')])) - length(unique(obs$stratum)))\n"
        "tc <- qt(0.975, df=df_deg)\n"
        "out <- sprintf('{\"n_observed\":%d,\"df\":%d,\"estimate\":%.10f,\"se\":%.10f,\"ci_low\":%.10f,\"ci_high\":%.10f}',"
        "nrow(obs), df_deg, est, se, est-tc*se, est+tc*se)\n"
        "writeLines(out, args[2])\n"
    )


def test_branch_explorer_blocks_p_hacking_and_evaluates_concordant_and_pivot_branches(tmp_path: Path) -> None:
    branches = [
        BranchSpec(
            branch_id="primary_weighted",
            role="primary",
            description="Primary MEC survey-weighted domain estimate",
            task_prompt="primary",
            r_code=_nhanes_survey_r("domain == 1"),
            design_family="survey_subpopulation",
            scale="proportion",
            metadata={"measure": "PROPORTION", "population": "Women 75-79", "outcome": "BMI >=30",
                      "contrast": "domain prevalence", "reference": "none", "time_window": "2015-16", "unit": "fraction", "adjustment": "none"},
        ),
        BranchSpec(
            branch_id="sens_trim_top_weight",
            role="sensitivity",
            description="Sensitivity: exclude extreme top 1% survey weights",
            task_prompt="sensitivity",
            r_code=_nhanes_survey_r("domain == 1 & wt < quantile(df$wt, 0.99)"),
            design_family="survey_subpopulation",
            scale="proportion",
            metadata={"measure": "PROPORTION", "population": "Women 75-79", "outcome": "BMI >=30",
                      "contrast": "domain prevalence", "reference": "none", "time_window": "2015-16", "unit": "fraction", "adjustment": "none"},
        ),
    ]

    # 1. Anti-P-hacking lock MUST reject select_by_min_pvalue=True!
    with pytest.raises(ValueError, match="Anti-P-hacking lock"):
        branch_explorer.explore_branches(
            branches, benchmark.DEV_DATA, tmp_path / "phack", select_by_min_pvalue=True
        )

    # 2. Primary + concordant sensitivity -> proceed cleanly!
    res = branch_explorer.explore_branches(branches, benchmark.DEV_DATA, tmp_path / "concordant")
    assert res["anti_p_hacking_lock"] is True
    assert res["selected_by_pvalue"] is False
    assert res["decision"] == "proceed"
    assert res["selected_branch_id"] == "primary_weighted"
    assert res["branches_passed"] == 2
    assert res["sensitivity_comparisons"][0]["concordant"] is True
    assert res["sensitivity_comparisons"][0]["ci_overlaps_primary"] is True

    # 3. Primary fails (runtime crash) + pre-specified narrowed fallback passes -> pivot_narrow with protocol amendment!
    pivot_branches = [
        BranchSpec(
            branch_id="primary_unconverged",
            role="primary",
            description="Over-parameterized primary failing convergence",
            task_prompt="primary_fail",
            r_code="stop('glm.fit: did not converge due to sparse stratum')",
            scale="proportion",
            metadata={"measure": "PROPORTION", "population": "Women 75-79", "outcome": "BMI >=30",
                      "contrast": "domain prevalence", "reference": "none", "time_window": "2015-16", "unit": "fraction", "adjustment": "none"},
        ),
        BranchSpec(
            branch_id="fallback_parsimonious",
            role="fallback_narrow",
            description="Pre-specified parsimonious survey-weighted fallback",
            task_prompt="fallback",
            r_code=_nhanes_survey_r("domain == 1"),
            design_family="survey_subpopulation",
            scale="proportion",
            metadata={"measure": "PROPORTION", "population": "Women 75-79", "outcome": "BMI >=30",
                      "contrast": "domain prevalence", "reference": "none", "time_window": "2015-16", "unit": "fraction", "adjustment": "none"},
        ),
    ]
    piv = branch_explorer.explore_branches(pivot_branches, benchmark.DEV_DATA, tmp_path / "pivot")
    assert piv["decision"] == "pivot_narrow"
    assert piv["selected_branch_id"] == "fallback_parsimonious"
    assert piv["protocol_amendment"]["amended"] is True
    assert piv["protocol_amendment"]["pivoted_to_branch"] == "fallback_parsimonious"


def test_memory_bank_sanitizes_ground_truth_numbers_and_retrieves_relevant_lessons(tmp_path: Path) -> None:
    bank = memory_bank.MemoryBank(tmp_path / "guardbook.json")
    # Distill from a synthetic heal trace containing dataset-specific numbers & record IDs
    fake_trace = {
        "design_family": "survey_subpopulation",
        "attempts": [
            {
                "round": 1,
                "sandbox_status": "blocked_static_guard",
                "errors": [{
                    "rule_id": "EPI_PREFILTER_SURVEY",
                    "message": "Pre-filtered SEQN-12345 yielding estimate 0.3934866 (39.35%) instead of full svydesign (95% CI).",
                }],
            },
            {"round": 2, "sandbox_status": "ok", "errors": []},
        ],
    }
    added = bank.distill_from_heal_trace(fake_trace)
    assert len(added) == 1
    # Verify ZERO answer leakage: 0.3934866, 39.35%, and SEQN-12345 MUST be stripped, while 95% stays!
    symptom = added[0]["symptom"]
    assert "0.3934866" not in symptom
    assert "39.35%" not in symptom
    assert "SEQN-12345" not in symptom
    assert "95%" in symptom
    assert "survey::subset()" in added[0]["checklist_rule"]

    # Retrieve on next run and record prevented recurrence
    lessons = bank.retrieve(family="survey_subpopulation", error_layer="statistical_analysis", limit=3)
    assert len(lessons) == 1
    assert lessons[0]["lesson_id"] == added[0]["lesson_id"]
    bank.record_prevented_recurrence([lessons[0]["lesson_id"]])
    persisted = bank.load()
    assert persisted["metrics"]["prevented_recurrences"] == 1
    assert persisted["metrics"]["total_retrievals"] == 1
