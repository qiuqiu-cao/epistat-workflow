"""End-to-end tests for zero-API-key Codex/Antigravity native workflow CLIs."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys

from epistat import benchmark, core


def _run_epistat(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", "-m", "epistat.cli", *args],
        cwd=core.ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )


def test_preflight_catches_sentinel_missing_codes_lonely_psu_and_profiles_nhanes(tmp_path: Path) -> None:
    # 1. Synthetic epidemiology trap CSV: sentinel code 999 / -9 + lonely PSU stratum S2 + zero weight row
    trap_csv = tmp_path / "trap_survey.csv"
    with trap_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["stratum", "psu", "wt", "bmi", "outcome"])
        w.writeheader()
        for i in range(40):
            w.writerow({
                "stratum": "S1" if i < 35 else "S2",
                "psu": (i % 2) + 1 if i < 35 else 1,  # S2 has only 1 PSU -> lonely PSU!
                "wt": 0.0 if i == 0 else 1200.0,
                "bmi": 999 if i == 5 else (-9 if i == 6 else round(24.0 + (i % 8), 1)),
                "outcome": i % 2,
            })

    out_trap = tmp_path / "trap_preflight.json"
    proc = _run_epistat(["preflight", "--data", str(trap_csv), "--out", str(out_trap)])
    assert proc.returncode == 0, proc.stderr
    res = core.json_read(out_trap)
    assert res["inferred_family"] == "survey_subpopulation"
    assert res["design_diagnostics"]["non_positive_or_missing_weights"] == 1
    assert "S2" in res["design_diagnostics"]["lonely_psu_strata"]
    assert any(w["column"] == "bmi" and 999.0 in w["suspicious_codes"] for w in res["sentinel_missing_code_warnings"])

    # 2. Real NHANES 2015-2016 CSV preflight in <1s
    out_nh = tmp_path / "nhanes_preflight.json"
    proc_nh = _run_epistat(["preflight", "--data", str(benchmark.DEV_DATA), "--out", str(out_nh)])
    assert proc_nh.returncode == 0, proc_nh.stderr
    nh = core.json_read(out_nh)
    assert nh["n_rows"] == 9544
    assert nh["inferred_family"] == "survey_subpopulation"
    assert nh["design_diagnostics"]["strata_count"] == 15
    assert nh["design_diagnostics"]["lonely_psu_strata"] == []


def test_native_cli_full_zero_api_loop_branch_blind_render_latex_visual_qa(tmp_path: Path) -> None:
    # 1. Write primary & sensitivity R scripts (zero-JSON CLI shorthand!)
    def make_r(cond: str) -> str:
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

    p_script = tmp_path / "primary_weighted.R"
    s_script = tmp_path / "sens_trim_top1pct.R"
    p_script.write_text(make_r("domain == 1"), encoding="utf-8")
    s_script.write_text(make_r("domain == 1 & wt < quantile(df$wt, 0.99)"), encoding="utf-8")

    # 2. Run parallel `epistat branch-explore` -> executes both R scripts + renders 300-DPI forest plot + runs visual QA!
    br_dir = tmp_path / "branches"
    target = tmp_path / "estimand.json"
    core.json_write(target, dict(measure="PROPORTION", population="Women 75-79", outcome="BMI >= 30",
                                 contrast="domain", reference="none", unit="fraction",
                                 adjustment="none", time_window="2015-16"))
    proc_br = _run_epistat([
        "branch-explore",
        "--data", str(benchmark.DEV_DATA),
        "--primary", str(p_script),
        "--sens", str(s_script),
        "--family", "survey_subpopulation",
        "--scale", "proportion", "--estimand", str(target),
        "--plot-title", "NHANES Primary vs Trimmed-Weight Sensitivity",
        "--out-dir", str(br_dir),
    ])
    assert proc_br.returncode == 0, proc_br.stderr
    br_out = json.loads(proc_br.stdout)
    assert br_out["decision"] == "proceed"
    assert br_out["branches_passed"] == 2
    assert br_out["anti_p_hacking_lock"] is True
    assert br_out["visual_qa_passed"] is True
    fig_path = Path(br_out["figure_path"])
    assert fig_path.is_file()

    # 3. Build & audit zero-leakage blind envelope for fresh-context native subagent
    cand_json = tmp_path / "candidate_submission.json"
    core.json_write(cand_json, {"estimate": 0.3935, "round": 2, "author_id": "should_be_stripped", "n_observed": 112})
    env_dir = tmp_path / "blind_r1"
    proc_be = _run_epistat([
        "blind-envelope", "build",
        "--env", "statistical_analysis",
        "--submission", str(cand_json),
        "--out-dir", str(env_dir),
    ])
    assert proc_be.returncode == 0, proc_be.stderr
    be_out = json.loads(proc_be.stdout)
    assert be_out["audit"]["passed"] is True
    assert "native_subagent_instruction" in be_out
    env_json = core.json_read(Path(be_out["envelope_path"]))
    assert "round" not in env_json["anonymous_submission"]
    assert "author_id" not in env_json["anonymous_submission"]

    proc_aud = _run_epistat(["blind-envelope", "audit", "--envelope", be_out["envelope_path"]])
    assert proc_aud.returncode == 0

    # 4. Single-command 7-deliverable publication render (MD + Table + Speech + DOCX + PPTX + STROBE LaTeX + PDF!)
    pkt_path = tmp_path / "packet.json"
    core.json_write(pkt_path, {
        "facts": {
            "n_obs": {"display": "112", "meaning": "Observed domain denominator"},
            "est": {"display": "39.35%", "meaning": "Weighted prevalence"},
            "ci_lo": {"display": "26.54%", "meaning": "Lower 95% CI"},
            "ci_hi": {"display": "52.16%", "meaning": "Upper 95% CI"},
        },
        "required": {
            "results": ["n_obs", "est", "ci_lo", "ci_hi"],
            "table": ["n_obs", "est", "ci_lo", "ci_hi"],
            "speech": ["n_obs", "est", "ci_lo", "ci_hi"],
        },
    })
    drafts_dir = tmp_path / "drafts"
    drafts_dir.mkdir()
    (drafts_dir / "results.md").write_text(
        "Among n={{number:n_obs}} observed women, weighted prevalence was {{number:est}} (CI {{number:ci_lo}} to {{number:ci_hi}}).\n",
        encoding="utf-8",
    )
    (drafts_dir / "table.md").write_text(
        "| Metric | Value |\n|---|---|\n| n | {{number:n_obs}} |\n| Est | {{number:est}} |\n| CI | {{number:ci_lo}}-{{number:ci_hi}} |\n",
        encoding="utf-8",
    )
    (drafts_dir / "speech.md").write_text(
        "Across n={{number:n_obs}} respondents, prevalence was {{number:est}} (CI {{number:ci_lo}} to {{number:ci_hi}}); non-causal.\n",
        encoding="utf-8",
    )
    pub_dir = tmp_path / "published"
    render_args = [
        "writing-render", "render",
        "--packet", str(pkt_path),
        "--drafts", str(drafts_dir),
        "--out", str(pub_dir),
        "--title", "NHANES Native Agent Research Brief",
        "--figure", str(fig_path),
        "--latex",
    ]
    if shutil.which("pdflatex"):
        render_args.append("--compile-pdf")
    proc_ren = _run_epistat(render_args)
    assert proc_ren.returncode == 0, proc_ren.stderr
    ren_audit = json.loads(proc_ren.stdout)
    assert ren_audit["numeric_binding"] == "passed"
    for fname in ("results.md", "table.md", "speech.md", "brief.docx", "slides.pptx", "manuscript.tex"):
        assert (pub_dir / fname).is_file()
    if shutil.which("pdflatex"):
        assert ren_audit["pdflatex_status"] == "compiled_ok"
        assert (pub_dir / "manuscript.pdf").is_file()

    # 5. Batch `epistat visual-qa --dir` audit on published PNGs
    proc_vqa = _run_epistat(["visual-qa", "--dir", str(pub_dir), "--glob", "*.png"])
    assert proc_vqa.returncode == 0, proc_vqa.stderr
    vqa_out = json.loads(proc_vqa.stdout)
    assert vqa_out["all_passed"] is True
    assert vqa_out["images_checked"] == 1
