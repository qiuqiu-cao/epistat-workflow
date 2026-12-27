import math

import numpy as np
import pandas as pd
import pytest

from epistat.reporting import summarize
from epistat.reporting import report_run
from epistat.core import METHODS, default_config, json_write


def attempts():
    return pd.DataFrame([
        {"scenario": "MAR_30", "method": "baseline", "status": "ok", "estimate": 2.0,
         "truth": 1.0, "covered": True, "lower": 0.5, "upper": 3.5, "elapsed_seconds": 1, "missing_fraction": 0.3},
        {"scenario": "MAR_30", "method": "baseline", "status": "ok", "estimate": 0.0,
         "truth": 2.0, "covered": False, "lower": -0.5, "upper": 0.5, "elapsed_seconds": 3, "missing_fraction": 0.3},
        {"scenario": "MAR_30", "method": "baseline", "status": "failed", "elapsed_seconds": 8,
         "missing_fraction": 0.3},
    ])


def test_summary_uses_each_population_truth_and_retains_failed_attempts():
    row = summarize(attempts()).iloc[0]
    assert row.attempts == 3
    assert row.successful == 2
    assert row.failure_rate == pytest.approx(1 / 3)
    assert row.coverage_successful == pytest.approx(1 / 2)
    assert row.coverage_all_attempts == pytest.approx(1 / 3)
    assert row.bias == pytest.approx(-0.5)  # errors [1, -2], each own finite-population truth
    assert row.rmse == pytest.approx(math.sqrt(2.5))
    assert row.mean_interval_width == pytest.approx(2)
    assert row.mean_elapsed_seconds == pytest.approx(4)  # failed fits retain runtime
    assert row.coverage_mcse == pytest.approx(math.sqrt(0.25 / 2))
    assert row.bias_mcse == pytest.approx(1.5)
    assert row.rmse_mcse == pytest.approx(1.5 / (2 * math.sqrt(2.5)))
    assert row.coverage_wilson_lower < 0.5 < row.coverage_wilson_upper
    assert 0 <= row.coverage_wilson_lower < row.coverage_wilson_upper <= 1


def test_all_failed_method_has_zero_all_attempt_coverage_and_na_estimates():
    frame = attempts().iloc[[2]].copy()
    result = summarize(frame).iloc[0]
    assert result.failure_rate == 1
    assert result.successful == 0
    assert result.coverage_all_attempts == 0
    assert np.isnan(result.coverage_successful)
    assert np.isnan(result.bias)
    assert np.isnan(result.rmse)


def test_single_success_marks_bias_mcse_undefined():
    row = summarize(attempts().iloc[[0]]).iloc[0]
    assert np.isnan(row.bias_mcse)
    assert np.isnan(row.rmse_mcse)


def test_all_failed_simulation_generates_a_reviewable_report(tmp_path):
    config = default_config("example")
    config["profiles"]["smoke"]["repetitions"] = 1
    config["missingness"] = {"mechanisms": ["MAR"], "rates": [0.3]}
    json_write(tmp_path / "manifest.json", {
        "status": "complete", "created_at": "2026-10-07T12:00:00+08:00",
        "signature": {"kind": "simulate", "profile": "smoke", "code_sha256": "fixture",
                      "config": config}})
    json_write(tmp_path / "checkpoints/MAR_30_r0001.json", {
        "scenario": "MAR_30", "mechanism": "MAR", "rate": 0.3, "replicate": 1,
        "sample_seed": config["seed"] + 100, "truth": .123, "sample_n": 10, "population_n": 100, "missing_fraction": 0.3,
        "records": [{"method": method, "truth": .123, "status": "failed", "error": "Singular model",
                    "elapsed_seconds": 0.5} for method in METHODS]})
    from epistat import core
    meta = core.json_read(tmp_path / "manifest.json")
    meta.update(schema_version=2, execution_files=core._execution_files(tmp_path, "simulate"))
    json_write(tmp_path / "manifest.json", meta)
    output = report_run(tmp_path)
    summary = pd.read_csv(output / "simulation_summary.csv").iloc[0]
    assert summary.failure_rate == 1
    assert summary.coverage_all_attempts == 0
    assert (output / "report.html").is_file()
    assert "coverage_all_attempts" in (output / "report.md").read_text(encoding="utf-8")
    raw = pd.read_csv(output / "replicate_results.csv")
    assert raw.error.iloc[0] == "Singular model"
