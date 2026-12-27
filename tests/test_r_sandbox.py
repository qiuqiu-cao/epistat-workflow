"""Tests for restricted R sandbox, statistical diagnostics sentinel, and self-healing repair loop."""
from __future__ import annotations

from pathlib import Path

from epistat import benchmark, r_sandbox
from epistat.model_runner import CallableRunner, ModelConfig, ModelRequest


def test_static_guard_blocks_shell_network_raw_write_and_survey_prefilter() -> None:
    res_shell = r_sandbox.audit_r_code_static("system('whoami')")
    assert res_shell["passed"] is False
    assert res_shell["security_violations"][0]["rule_id"] == "SANDBOX_SHELL"

    res_net = r_sandbox.audit_r_code_static("download.file('https://evil.test/x', 'x.csv')")
    assert res_net["passed"] is False
    assert res_net["security_violations"][0]["rule_id"] == "SANDBOX_NET"

    res_raw = r_sandbox.audit_r_code_static("write.csv(df, 'data/raw/nhanes.csv')")
    assert res_raw["passed"] is False
    assert res_raw["security_violations"][0]["rule_id"] == "SANDBOX_RAW_WRITE"

    bad_survey = (
        "sub <- subset(df, domain == 1)\n"
        "des <- survey::svydesign(ids=~psu, strata=~stratum, weights=~wt, data=sub, nest=TRUE)\n"
    )
    res_prefilter = r_sandbox.audit_r_code_static(bad_survey, design_family="survey_subpopulation")
    assert res_prefilter["passed"] is False
    assert res_prefilter["statistical_antipatterns"][0]["rule_id"] == "EPI_PREFILTER_SURVEY"


def test_statistical_health_sentinel_catches_nan_separation_and_bad_ci() -> None:
    h_nan = r_sandbox.audit_statistical_health(
        {"estimate": float("nan"), "se": 0.05, "ci_low": 0.1, "ci_high": 0.3, "n_observed": 50}
    )
    assert h_nan["passed"] is False
    assert any(e["rule_id"] == "NON_FINITE_NUMBER" for e in h_nan["errors"])

    h_sep = r_sandbox.audit_statistical_health(
        {"estimate": 1.5, "se": 0.2, "ci_low": 1.1, "ci_high": 2.0, "n_observed": 50},
        stderr_text="Warning message: glm.fit: fitted probabilities numerically 0 or 1 occurred",
    )
    assert h_sep["passed"] is False
    assert any(e["rule_id"] == "QUASI_SEPARATION" for e in h_sep["errors"])

    h_ci = r_sandbox.audit_statistical_health(
        {"estimate": 0.80, "se": 0.05, "ci_low": 0.20, "ci_high": 0.50, "n_observed": 50}
    )
    assert h_ci["passed"] is False
    assert any(e["rule_id"] == "ESTIMATE_OUTSIDE_CI" for e in h_ci["errors"])

    # Proportional hazards warning flagged without crashing valid run
    h_ph = r_sandbox.audit_statistical_health(
        {"estimate": 1.4, "se_log": 0.12, "ci_low": 1.1, "ci_high": 1.8, "n_total": 300, "n_events": 90, "ph_global_p": 0.012}
    )
    assert h_ph["passed"] is True
    assert any(w["rule_id"] == "PH_ASSUMPTION_VIOLATION" for w in h_ph["warnings"])


def test_r_self_heal_loop_recovers_from_syntax_and_design_errors_on_real_nhanes(tmp_path: Path) -> None:
    """Round 1 hits R syntax/column bug -> Round 2 hits inverted CI health check -> Round 3 heals cleanly!"""
    valid_r = (
        "suppressPackageStartupMessages(library(survey))\n"
        "args <- commandArgs(trailingOnly=TRUE)\n"
        "df <- read.csv(args[1])\nstopifnot(nrow(df) > 0L, !all(is.na(df)))\n"
        "des <- svydesign(ids=~psu, strata=~stratum, weights=~wt, data=df, nest=TRUE)\n"
        "sub <- subset(des, domain == 1)\n"
        "m <- svymean(~value, sub, na.rm=TRUE)\n"
        "est <- as.numeric(coef(m)); se <- as.numeric(SE(m))\n"
        "obs <- df[df$domain == 1 & !is.na(df$value), ]\n"
        "df_deg <- nrow(unique(obs[, c('stratum','psu')])) - length(unique(obs$stratum))\n"
        "tc <- qt(0.975, df=df_deg)\n"
        "out <- sprintf('{\"n_observed\":%d,\"df\":%d,\"estimate\":%.10f,\"se\":%.10f,\"ci_low\":%.10f,\"ci_high\":%.10f}',"
        "nrow(obs), df_deg, est, se, est-tc*se, est+tc*se)\n"
        "writeLines(out, args[2])\n"
    )

    def flaky_author(req: ModelRequest, cfg: ModelConfig) -> dict:
        r_idx = req.user_payload["heal_round"]
        if r_idx == 1:
            # Round 1: column typo runtime crash
            return {"r_code": "args <- commandArgs(TRUE); df <- read.csv(args[1]); stop('missing column bmi_typo')"}
        if r_idx == 2:
            # Round 2: runs cleanly in R, but writes inverted CI -> caught by statistical health sentinel!
            assert "missing column bmi_typo" in req.user_payload["sandbox_diagnostics_to_fix"]["stderr_excerpt"]
            return {
                "r_code": (
                    "args <- commandArgs(TRUE); "
                    "writeLines('{\"n_observed\":112,\"estimate\":0.39,\"se\":0.05,\"ci_low\":0.60,\"ci_high\":0.20}', args[2])"
                )
            }
        # Round 3: reads health sentinel feedback and writes proper survey::subset R analysis!
        errs = req.user_payload["sandbox_diagnostics_to_fix"]["errors"]
        assert any(e["rule_id"] == "INVALID_CI_ORDER" for e in errs)
        return {"r_code": valid_r}

    runner = CallableRunner(ModelConfig(model="self-heal-author-v1"), flaky_author)
    trace = r_sandbox.run_r_self_heal_loop(
        runner,
        task_prompt="Estimate NHANES 2015-2016 BMI>=30 weighted proportion for domain==1 preserving full survey design.",
        data_csv=benchmark.DEV_DATA,
        work_dir=tmp_path / "heal_nhanes",
        design_family="survey_subpopulation",
        max_heal_rounds=3,
    )
    assert trace["passed"] is True
    assert trace["first_round_passed"] is False
    assert trace["recovered_via_self_heal"] is True
    assert trace["rounds_attempted"] == 3
    assert trace["final_output"]["n_observed"] == 112
    assert abs(trace["final_output"]["estimate"] - 0.3934866) < 1e-4
    assert (tmp_path / "heal_nhanes" / "heal_trace.json").is_file()
