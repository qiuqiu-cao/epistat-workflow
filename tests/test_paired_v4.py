import hashlib
import importlib.util
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from epistat import core, paired, reporting


def record(rep, method, status="ok", estimate=1.1, lower=.9, upper=1.3):
    return dict(scenario="MAR_30", replicate=rep, sample_seed=2000+rep, method=method,
                status=status, estimate=estimate if status == "ok" else np.nan,
                lower=lower if status == "ok" else np.nan, upper=upper if status == "ok" else np.nan,
                truth=1., covered=lower <= 1 <= upper if status == "ok" else np.nan)


@pytest.fixture
def frame():
    return pd.DataFrame([record(1, "mi_design"), record(1, "mi_simple", estimate=.25, lower=.1, upper=.4),
                         record(2, "mi_design", status="failed"), record(2, "mi_simple"),
                         record(3, "mi_design"), record(3, "complete_case"),
                         record(4, "mi_design", estimate=1.2, lower=.7, upper=1.7),
                         record(4, "mi_simple", estimate=1.1, lower=.8, upper=1.6)])


def test_paired_failures_missing_records_and_conditional_denominators(frame):
    summary, pairs = paired.compare_replicates(frame, expected_repetitions=5)
    row = summary.iloc[0]
    difference = np.array([1, -1, 1, 0, 0], float)
    assert row.attempts == 5 and row.both_records_present == 3
    assert row.both_successful == 2 and row.conditional_pairs_excluded == 3
    assert row.missing_first_records == 1 and row.missing_second_records == 2
    assert row.missing_both_records == 1 and row.failed_first == 1 and row.failed_second == 0
    assert not row.input_complete and row.comparison_status == "not_estimable_missing_records"
    assert math.isnan(row.operational_coverage_difference)
    assert math.isnan(row.operational_coverage_difference_mcse)
    assert row.operational_coverage_difference_missing_lower_bound == pytest.approx(-.2)
    assert row.operational_coverage_difference_missing_upper_bound == pytest.approx(.4)
    assert row.paired_both_success_bias_difference == pytest.approx(np.mean([.85, .1]))
    assert row.paired_both_success_width_difference == pytest.approx(np.mean([.1, .2]))
    assert pairs.loc[pairs.replicate == 5, "sample_seed"].isna().all()


def test_complete_pairs_primary_mcse_includes_documented_failures(frame):
    data = pd.concat([frame, pd.DataFrame([record(3, "mi_simple", status="failed"),
                                          record(5, "mi_design", status="failed"),
                                          record(5, "mi_simple", status="failed")])])
    summary, _ = paired.compare_replicates(data, expected_repetitions=5)
    row = summary.iloc[0]
    difference = np.array([1, -1, 1, 0, 0], float)
    assert row.input_complete and row.comparison_status == "ok"
    assert row.operational_coverage_difference == pytest.approx(difference.mean())
    assert row.operational_coverage_difference_mcse == pytest.approx(difference.std(ddof=1) / math.sqrt(5))
    assert row.failed_first == 2 and row.failed_second == 2 and row.attempts == 5


def test_without_declared_count_uses_observed_universe(frame):
    summary, _ = paired.compare_replicates(frame)
    assert summary.iloc[0].attempts == 4


@pytest.mark.parametrize("mutation", ["duplicate", "seed", "truth", "covered", "reverse", "nonfinite", "status", "replicate", "metadata", "reused_seed"])
def test_malformed_pairs_rejected(frame, mutation):
    data = frame.copy()
    if mutation == "duplicate": data = pd.concat([data, data.iloc[:1]])
    if mutation == "seed": data.loc[0, "sample_seed"] += 100
    if mutation == "truth": data.loc[0, "truth"] = .98
    if mutation == "covered": data.loc[0, "covered"] = False
    if mutation == "reverse": data.loc[0, "upper"] = .1
    if mutation == "nonfinite": data.loc[0, "estimate"] = np.inf
    if mutation == "status": data.loc[0, "status"] = "skipped"
    if mutation == "replicate":
        data["replicate"] = data.replicate.astype(float)
        data.loc[0, "replicate"] = 1.5
    if mutation == "metadata":
        data["sample_n"] = 100
        data.loc[0, "sample_n"] = 101
    if mutation == "reused_seed": data.loc[data.replicate == 2, "sample_seed"] = 2001
    with pytest.raises(ValueError): paired.compare_replicates(data)


def test_no_success_and_one_attempt_mcse_is_undefined():
    data = pd.DataFrame([record(1, "mi_design", status="failed"), record(1, "mi_simple", status="failed")])
    summary, _ = paired.compare_replicates(data)
    row = summary.iloc[0]
    assert row.both_successful == 0 and row.operational_coverage_difference == 0
    assert math.isnan(row.operational_coverage_difference_mcse)
    assert math.isnan(row.paired_both_success_bias_difference)


def test_whole_missing_scenario_is_not_estimable_with_declared_denominator(frame):
    summary, pairs = paired.compare_replicates(frame, expected_repetitions=5, expected_scenarios=["MAR_30", "MCAR_30"])
    missing = summary[summary.scenario == "MCAR_30"].iloc[0]
    assert missing.attempts == 5 and missing.missing_both_records == 5
    assert missing.comparison_status == "not_estimable_missing_records" and not missing.input_complete
    assert math.isnan(missing.operational_coverage_difference)
    assert missing.operational_coverage_difference_missing_lower_bound == -1
    assert missing.operational_coverage_difference_missing_upper_bound == 1
    assert len(pairs) == 10
    with pytest.raises(ValueError): paired.compare_replicates(frame, expected_scenarios=["MAR_30", "MCAR_30"])
    with pytest.raises(ValueError): paired.compare_replicates(frame, expected_repetitions=5, expected_scenarios=["MCAR_30"])


def test_shuffling_preserves_pairing(frame):
    summary, pairs = paired.compare_replicates(frame)
    shuffled, shuffled_pairs = paired.compare_replicates(frame.sample(frac=1, random_state=77))
    pd.testing.assert_frame_equal(summary, shuffled)
    pd.testing.assert_frame_equal(pairs, shuffled_pairs)


def test_csv_source_binding_and_no_overwrite(frame, tmp_path):
    source = tmp_path / "replicates.csv"
    output = tmp_path / "paired"
    frame.to_csv(source, index=False)
    before = source.read_bytes()
    paired.compare_csv(source, output, expected_repetitions=5)
    manifest = json.loads((output / "paired_manifest.json").read_text(encoding="utf-8"))
    assert manifest["source_sha256"] == hashlib.sha256(before).hexdigest()
    for name, sha in manifest["files"].items():
        assert hashlib.sha256((output / name).read_bytes()).hexdigest() == sha
    assert source.read_bytes() == before
    with pytest.raises(ValueError): paired.compare_csv(source, output)
    with pytest.raises(ValueError): paired.compare_csv(source, tmp_path)


def test_reporting_keeps_pooling_support_and_all_method_denominators(tmp_path):
    run = tmp_path / "run"
    checkpoint_dir = run / "checkpoints"
    checkpoint_dir.mkdir(parents=True)
    # A self-contained serialization fixture; R fixtures separately verify inference.
    records = [dict(method=method, status="ok", estimate=1., truth=1., variance=.24,
                    df=9., lower=0., upper=2., covered=True, elapsed_seconds=0.)
               for method in ["complete_reference", "complete_case", "mean_imputation", "mi_simple"]]
    from scipy.stats import t
    half = t.ppf(.975, 9) * math.sqrt(.24)
    for item in records:
        item.update(n=135, se=math.sqrt(.24), lower=1.-half, upper=1.+half)
    records[-1]["imputation_diagnostics"] = {"pooling": {"within_variance": .2, "total_variance": .24, "min_complete_df": 9.}}
    records.append(dict(method="mi_design", status="failed", truth=1., elapsed_seconds=0.,
                        imputation_basis={"support": {"unsupported_psus_n": 1}}))
    checkpoint = dict(scenario="MAR_30", mechanism="MAR", rate=.3, replicate=1, sample_seed=1,
                      sample_n=135, population_n=297, missing_fraction=.3, records=records)
    cfg = core.default_config("fixture")
    cfg["profiles"]["smoke"]["repetitions"] = 1
    cfg["missingness"] = {"mechanisms": ["MAR"], "rates": [.3]}
    core.json_write(run / "manifest.json", dict(signature=dict(config=cfg, profile="smoke")))
    checkpoint.update(truth=1., sample_seed=cfg["seed"] + 100)
    records[-1]["error"] = "Synthetic failure for denominator check"
    (checkpoint_dir / "MAR_30_r0001.json").write_text(json.dumps(checkpoint), encoding="utf-8")
    data = reporting.flatten_checkpoints(run)
    summary = reporting.summarize(data)
    assert len(data) == len(summary) == 5
    fail = data[data.method == "mi_design"].iloc[0]
    assert fail.status == "failed" and fail.imputation_unsupported_psus_n == 1
    simple = data[data.method == "mi_simple"].iloc[0]
    assert simple.mi_within_variance > 0 and simple.mi_min_complete_df > 0
    assert json.loads(simple.imputation_diagnostics)["pooling"]["total_variance"] == simple.variance
    assert summary.loc[summary.method == "mi_design", "coverage_all_attempts"].iloc[0] == 0
    failed = summary[summary.method == "mi_design"].iloc[0]
    assert failed.coverage_all_attempts_mcse == 0
    assert failed.coverage_all_attempts_wilson_upper > 0
    assert failed.failure_rate_mcse == 0
    assert failed.failure_rate_wilson_lower < 1


def test_all_attempt_uncertainty_uses_failure_denominator():
    data = pd.DataFrame([record(1, "mi_design"), record(2, "mi_design", status="failed"),
                         record(3, "mi_design"), record(4, "mi_design", status="failed")])
    data["elapsed_seconds"] = 0.
    data["missing_fraction"] = .3
    row = reporting.summarize(data).iloc[0]
    assert row.attempts == 4 and row.successful == 2
    assert row.coverage_successful == 1. and row.coverage_all_attempts == .5
    assert row.coverage_all_attempts_mcse == .25 and row.failure_rate_mcse == .25
    assert 0 < row.coverage_all_attempts_wilson_lower < .5 < row.coverage_all_attempts_wilson_upper < 1
