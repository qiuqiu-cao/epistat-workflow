"""Stage 1 regression tests: layered error localization, dual-directory determinism, and failure accounting."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from epistat import benchmark
from epistat.core import ROOT


@pytest.mark.parametrize(("original", "substitute", "field"), [
    ("112", "1112", "n_observed"), ("112", "1,112", "n_observed"),
    ("112", "112.5", "n_observed"), ("112", "112%", "n_observed"),
    ("39.35%", "139.35%", "estimate"), ("39.35%", "−39.35%", "estimate"),
    ("39.35%", "− 39.35%", "estimate"), ("112", "1\u202f112", "n_observed"),
    ("26.54%", "126.54%", "ci_low"), ("52.16%", "152.16%", "ci_high"),
])
def test_required_figures_are_whole_numeric_values(original, substitute, field):
    ref = json.loads((benchmark.DEV_LAB / "reference/outputs/A.json").read_text(encoding="utf-8-sig"))
    text = benchmark.VALID_NHANES_PROSE
    assert original in text and not benchmark.audit_writing_claims(text, ref)
    issues = benchmark.audit_writing_claims(text.replace(original, substitute), ref)
    assert any(i["field"] == field and i["subtype"] == "missing_or_mismatched_number" for i in issues)


def test_writing_distinguishes_ranges_and_conflicting_denominators():
    ref = json.loads((benchmark.DEV_LAB / "reference/outputs/A.json").read_text(encoding="utf-8-sig"))
    text = benchmark.VALID_NHANES_PROSE.replace("26.54% 至 52.16%", "26.54%-52.16%")
    assert not benchmark.audit_writing_claims(text, ref)
    bad = text.replace("分析分母为 112", "分析分母为 1,112")
    assert any(i["subtype"] == "denominator_mismatch" for i in benchmark.audit_writing_claims(bad, ref))


@pytest.mark.parametrize("space", [" ", "\u00a0", "\u202f", "\u2009"])
def test_group_separator_and_percent_spacing(space):
    ref = json.loads((benchmark.DEV_LAB / "reference/outputs/B.json").read_text(encoding="utf-8-sig"))
    text = "14 所高中均值为 618.57，区间为 528.67 -708.48。"
    assert not benchmark.audit_writing_claims(text, ref, unit="API points")
    for prefix in ("1", "−"):
        bad = text.replace("618.57", prefix + space + "618.57")
        assert any(i["field"] == "estimate" for i in benchmark.audit_writing_claims(bad, ref, unit="API points"))
    nhanes = json.loads((benchmark.DEV_LAB / "reference/outputs/A.json").read_text(encoding="utf-8-sig"))
    valid = benchmark.VALID_NHANES_PROSE.replace("39.35%", "39.35" + space + "%")
    assert not benchmark.audit_writing_claims(valid, nhanes)
    for mark in (space + "%", "％", space + "％"):
        interval = f"26.54{mark} - 52.16{mark}"
        assert not benchmark.audit_writing_claims(valid.replace("26.54% 至 52.16%", interval), nhanes)


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "epistat", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )


@pytest.mark.integration
def test_stage1_benchmark_two_clean_dirs_identical_and_all_errors_localized(tmp_path: Path) -> None:
    dir1 = tmp_path / "clean_run_1"
    dir2 = tmp_path / "clean_run_2"

    r1 = _cli("benchmark", "run", "--suite", "nhanes-subpop", "--out", str(dir1))
    assert r1.returncode == 0, r1.stderr + r1.stdout
    r2 = _cli("benchmark", "run", "--suite", "nhanes-subpop", "--out", str(dir2))
    assert r2.returncode == 0, r2.stderr + r2.stdout

    cmp_proc = _cli("benchmark", "compare-runs", str(dir1), str(dir2))
    assert cmp_proc.returncode == 0, cmp_proc.stderr + cmp_proc.stdout
    cmp_data = json.loads(cmp_proc.stdout)
    assert cmp_data["deterministic_match"] is True

    rep1 = json.loads((dir1 / "benchmark_report.json").read_text(encoding="utf-8"))
    assert rep1["summary"]["all_assertions_passed"] is True
    assert rep1["summary"]["total_cases_in_denominator"] == 8
    assert rep1["summary"]["execution_failures"] == 0
    assert rep1["summary"]["normal_controls_passed"] == 1
    assert rep1["summary"]["injected_errors_localized_correctly"] == 7
    assert rep1["summary"]["severe_error_leaks"] == 0

    by_id = {c["case_id"]: c for c in rep1["cases"]}

    # Normal control passes cleanly
    assert by_id["ctrl_normal"]["verdict"]["passed"] is True
    assert by_id["ctrl_normal"]["verdict"]["first_error_layer"] is None

    # Same n_observed (112) but different selected member roster caught at layer 1
    sel = by_id["err_selection_same_n_diff_members"]["verdict"]
    assert sel["passed"] is False
    assert sel["first_error_layer"] == "sample_and_denominator"
    assert sel["first_error_subtype"] == "same_count_different_members"
    assert sel["first_error_field"] == "observed_member_ids"
    assert sel["actual"]["count"] == 112
    assert sel["reference"]["count"] == 112
    assert sel["downstream_affected"] == ["survey_design", "point_estimate", "interval", "writing"]

    # Prefilter design error caught at layer 2
    assert by_id["err_design_prefilter"]["verdict"]["first_error_layer"] == "survey_design"

    # Unweighted estimate caught at layer 3
    est = by_id["err_estimate_unweighted"]["verdict"]
    assert est["first_error_layer"] == "point_estimate"
    assert est["first_error_subtype"] == "unweighted_estimate"
    assert est["downstream_affected"] == ["interval", "writing"]

    # Normal z interval caught at layer 4
    itv = by_id["err_interval_normal_z"]["verdict"]
    assert itv["first_error_layer"] == "interval"
    assert itv["first_error_subtype"] == "normal_z_interval"
    assert itv["downstream_affected"] == ["writing"]

    # Writing errors caught at layer 5 even though all digits appear
    for cid, subtype in [
        ("err_writing_swapped_denominator", "denominator_mismatch"),
        ("err_writing_pp_vs_pct", "percentage_point_confusion"),
        ("err_writing_causal_overclaim", "causal_overclaim"),
    ]:
        w = by_id[cid]["verdict"]
        assert w["passed"] is False
        assert w["first_error_layer"] == "writing"
        assert w["first_error_subtype"] == subtype
        assert w["downstream_affected"] == []


def test_stage1_execution_failures_counted_in_denominator(tmp_path: Path) -> None:
    ref = {
        "n_design": 100, "n_domain": 20, "n_observed": 18, "n_missing": 2,
        "unweighted_events": 9, "n_strata": 4, "n_psu": 8,
        "n_contributing_strata": 4, "n_contributing_psu": 8,
        "sum_w_observed": 1000.0, "estimate": 0.5, "se": 0.05, "df": 4,
        "ci_low": 0.361177, "ci_high": 0.638823,
    }
    for status in ("timeout", "nonzero_exit", "missing_output", "invalid_json"):
        v = benchmark.localize_first_error(None, ref, execution_status=status, execution_error=f"simulated {status}")
        assert v["passed"] is False
        assert v["execution_status"] == status
        assert v["first_error_layer"] == "execution"
        assert v["downstream_affected"] == list(benchmark.LAYERS)


def test_stage1_aris_probe_records_honest_not_evaluated_without_superiority(tmp_path: Path) -> None:
    out_json = tmp_path / "aris_probe.json"
    proc = _cli("benchmark", "aris-probe", "--out", str(out_json))
    assert proc.returncode == 0, proc.stderr
    rec = json.loads(out_json.read_text(encoding="utf-8"))
    assert rec["status"] == "not_evaluated"
    assert rec["superiority_claimed"] is False
    assert rec["upstream_commit"] == "26b95cfa0d8747078e9e43b42e20952709e561b8"
    assert len(rec["blockers"]) >= 1
