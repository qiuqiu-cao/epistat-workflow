"""Paired Monte Carlo summaries for existing, source-bound replicate CSV files.

Operational coverage is a returned, successful interval covering finite truth.
A documented failed fit contributes zero. An absent record has unknown execution
state and makes the official all-attempt contrast not estimable.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

KEYS = ["scenario", "replicate", "sample_seed"]
REQUIRED = KEYS + ["method", "status", "estimate", "truth", "lower", "upper", "covered"]


def _mean_mcse(values):
    values = np.asarray(values, dtype=float)
    if not len(values):
        return math.nan, math.nan
    return float(values.mean()), float(values.std(ddof=1) / math.sqrt(len(values))) if len(values) > 1 else math.nan


def _coverage(value):
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, str) and value.lower() in {"true", "false"}:
        return value.lower() == "true"
    raise ValueError("Successful fits require a Boolean covered value")


def _validate(frame, first, second, expected_repetitions, expected_scenarios):
    if first == second or not first or not second:
        raise ValueError("Pair must name two distinct methods")
    missing = set(REQUIRED) - set(frame.columns)
    if missing:
        raise ValueError(f"Missing replicate columns: {sorted(missing)}")
    if frame.empty:
        raise ValueError("Empty replicate input")
    if expected_repetitions is not None and (isinstance(expected_repetitions, bool) or
            not isinstance(expected_repetitions, int) or expected_repetitions < 1):
        raise ValueError("Expected repetitions must be a positive integer")
    data = frame.copy()
    for name in ["scenario", "method", "status"]:
        if data[name].isna().any() or not data[name].map(lambda x: isinstance(x, str) and bool(x.strip())).all():
            raise ValueError(f"Missing or invalid {name}")
    if not data.status.isin(["ok", "failed"]).all():
        raise ValueError("Status must be ok or failed")
    if expected_scenarios is not None:
        if (not isinstance(expected_scenarios, (tuple, list)) or not expected_scenarios or
                any(not isinstance(s, str) or not s.strip() for s in expected_scenarios) or
                len(set(expected_scenarios)) != len(expected_scenarios)):
            raise ValueError("Expected scenarios must be a nonempty list/tuple of distinct names")
        if set(data.scenario) - set(expected_scenarios):
            raise ValueError("Observed scenario outside the declared contract")
        if set(expected_scenarios) - set(data.scenario) and expected_repetitions is None:
            raise ValueError("Missing whole scenarios require declared repetitions for their denominator")
    for name in ["replicate", "sample_seed"]:
        values = pd.to_numeric(data[name], errors="raise").to_numpy(float)
        if not np.isfinite(values).all() or not np.equal(values, np.floor(values)).all():
            raise ValueError(f"Non-integer or nonfinite {name}")
        if (values < (1 if name == "replicate" else 0)).any():
            raise ValueError(f"Invalid {name}")
        data[name] = values.astype(np.int64)
    if expected_repetitions is not None and (data.replicate > expected_repetitions).any():
        raise ValueError("Observed repetition exceeds the declared repetition count")
    # A method cannot create a different draw under the same repetition label.
    if (data.groupby(["scenario", "replicate"]).sample_seed.nunique() != 1).any():
        raise ValueError("Mismatched sample seeds within scenario/repetition")
    if (data.groupby(["scenario", "sample_seed"]).replicate.nunique() != 1).any():
        raise ValueError("Reused sample seed at distinct repetitions within a scenario")
    if data.duplicated(KEYS + ["method"]).any():
        raise ValueError("Duplicate scenario/repetition/sample-seed/method record")
    data["truth"] = pd.to_numeric(data.truth, errors="raise")
    if not np.isfinite(data.truth.to_numpy(float)).all():
        raise ValueError("Every attempted replicate requires finite finite-population truth")
    if (data.groupby(KEYS).truth.nunique() != 1).any():
        raise ValueError("Mismatched finite-population truths in a pair")
    for name in ["mechanism", "rate", "sample_n", "population_n", "missing_fraction"]:
        if name in data and (data.groupby(KEYS)[name].nunique(dropna=False) != 1).any():
            raise ValueError(f"Mismatched replicate metadata: {name}")
    for name in ["mechanism", "rate"]:
        if name in data and (data.groupby("scenario")[name].nunique(dropna=False) != 1).any():
            raise ValueError(f"Inconsistent scenario metadata: {name}")
    good = data.status == "ok"
    for name in ["estimate", "lower", "upper"]:
        data[name] = pd.to_numeric(data[name], errors="raise")
        if not np.isfinite(data.loc[good, name].to_numpy(float)).all():
            raise ValueError(f"Successful fits require finite {name}")
    if (data.loc[good, "upper"] < data.loc[good, "lower"]).any():
        raise ValueError("Reversed successful interval")
    # Do not trust a stale covered column whose interval or truth has changed.
    parsed = data.loc[good, "covered"].map(_coverage)
    computed = (data.loc[good, "lower"] <= data.loc[good, "truth"]) & (data.loc[good, "truth"] <= data.loc[good, "upper"])
    if not np.array_equal(parsed.to_numpy(), computed.to_numpy()):
        raise ValueError("Covered flag disagrees with interval and finite truth")
    data.loc[good, "covered"] = parsed
    return data


def compare_replicates(frame, first="mi_design", second="mi_simple", expected_repetitions=None, expected_scenarios=None):
    """Return (summary_frame, pair_frame), direction first minus second.

    All method records establish the repetition universe. A declared repetition
    count also represents entirely absent repetitions, with unknown sample seed.
    A supplied scenario list represents entirely absent scenarios when repetitions
    are declared. Missing method records remain unknown, rather than failures.
    Without that count, wholly absent repetitions cannot be discovered from CSV.
    Both-success bias/width summaries have their own conditional denominator.
    """
    data = _validate(frame, first, second, expected_repetitions, expected_scenarios)
    rows = []
    scenarios = sorted(expected_scenarios) if expected_scenarios is not None else sorted(data.scenario.unique())
    for scenario in scenarios:
        scenario_data = data[data.scenario == scenario]
        samples = scenario_data[KEYS + ["truth"]].drop_duplicates().set_index("replicate")
        repetitions = range(1, expected_repetitions + 1) if expected_repetitions is not None else sorted(samples.index)
        selected = scenario_data[scenario_data.method.isin([first, second])].set_index(["replicate", "method"])
        for repetition in repetitions:
            sample = samples.loc[repetition] if repetition in samples.index else None
            row = {"scenario": scenario, "replicate": repetition,
                   "sample_seed": int(sample.sample_seed) if sample is not None else None,
                   "truth": float(sample.truth) if sample is not None else math.nan,
                   "first_method": first, "second_method": second}
            for side, method in [("first", first), ("second", second)]:
                record = selected.loc[(repetition, method)] if (repetition, method) in selected.index else None
                present = record is not None
                success = present and record.status == "ok"
                row.update({f"{side}_present": present, f"{side}_status": record.status if present else "missing_record",
                            f"{side}_operational_covered": bool(record.covered) if success else (False if present else math.nan),
                            f"{side}_error": float(record.estimate - record.truth) if success else math.nan,
                            f"{side}_width": float(record.upper - record.lower) if success else math.nan})
            row["both_records_present"] = row["first_present"] and row["second_present"]
            row["both_successful"] = row["first_status"] == "ok" and row["second_status"] == "ok"
            row["operational_coverage_difference"] = (int(row["first_operational_covered"]) - int(row["second_operational_covered"])) if row["both_records_present"] else math.nan
            a = int(row["first_operational_covered"]) if row["first_present"] else 0
            b = int(row["second_operational_covered"]) if row["second_present"] else 0
            row["missing_score_difference_lower_bound"] = a - (b if row["second_present"] else 1)
            row["missing_score_difference_upper_bound"] = (a if row["first_present"] else 1) - b
            row["bias_difference"] = row["first_error"] - row["second_error"] if row["both_successful"] else math.nan
            row["width_difference"] = row["first_width"] - row["second_width"] if row["both_successful"] else math.nan
            rows.append(row)
    pairs = pd.DataFrame(rows)
    summary = []
    for scenario, group in pairs.groupby("scenario", sort=True):
        both = group[group.both_successful]
        coverage, coverage_mcse = _mean_mcse(group.operational_coverage_difference)
        bias, bias_mcse = _mean_mcse(both.bias_difference)
        width, width_mcse = _mean_mcse(both.width_difference)
        n = len(group)
        input_complete = bool(group.both_records_present.all())
        summary.append({"scenario": scenario, "first_method": first, "second_method": second,
                        "attempts": n, "input_complete": input_complete,
                        "comparison_status": "ok" if input_complete else "not_estimable_missing_records",
                        "both_records_present": int(group.both_records_present.sum()),
                        "missing_first_records": int((~group.first_present).sum()),
                        "missing_second_records": int((~group.second_present).sum()),
                        "missing_both_records": int((~group.first_present & ~group.second_present).sum()),
                        "failed_first": int((group.first_status == "failed").sum()),
                        "failed_second": int((group.second_status == "failed").sum()),
                        "successful_first": int((group.first_status == "ok").sum()),
                        "successful_second": int((group.second_status == "ok").sum()),
                        "both_successful": len(both), "conditional_pairs_excluded": n - len(both),
                        "coverage_all_attempts_first": float(group.first_operational_covered.mean()) if group.first_present.all() else math.nan,
                        "coverage_all_attempts_second": float(group.second_operational_covered.mean()) if group.second_present.all() else math.nan,
                        "operational_coverage_difference": coverage, "operational_coverage_difference_mcse": coverage_mcse,
                        "operational_coverage_difference_missing_lower_bound": float(group.missing_score_difference_lower_bound.mean()),
                        "operational_coverage_difference_missing_upper_bound": float(group.missing_score_difference_upper_bound.mean()),
                        "paired_both_success_bias_first": _mean_mcse(both.first_error)[0],
                        "paired_both_success_bias_second": _mean_mcse(both.second_error)[0],
                        "paired_both_success_bias_difference": bias, "paired_both_success_bias_difference_mcse": bias_mcse,
                        "paired_both_success_width_first": _mean_mcse(both.first_width)[0],
                        "paired_both_success_width_second": _mean_mcse(both.second_width)[0],
                        "paired_both_success_width_difference": width, "paired_both_success_width_difference_mcse": width_mcse})
    return pd.DataFrame(summary), pairs


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def compare_csv(source_csv, output_dir, first="mi_design", second="mi_simple", expected_repetitions=None, expected_scenarios=None):
    """Analyze one immutable byte snapshot; refuse to overwrite existing output."""
    source = Path(source_csv).resolve()
    output = Path(output_dir).resolve()
    if source.is_relative_to(output):
        raise ValueError("Output directory must not contain the source CSV")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Paired comparison requires a fresh or empty output directory")
    source_bytes = source.read_bytes()
    summary, pairs = compare_replicates(pd.read_csv(io.BytesIO(source_bytes)), first, second, expected_repetitions, expected_scenarios)
    output.mkdir(parents=True, exist_ok=True)
    summary.to_csv(output / "paired_summary.csv", index=False, encoding="utf-8")
    pairs.to_csv(output / "paired_replicates.csv", index=False, encoding="utf-8")
    manifest = {"schema_version": 1, "generated_at": datetime.now(timezone.utc).isoformat(),
                "source_csv": str(source), "source_sha256": hashlib.sha256(source_bytes).hexdigest(),
                "source_bytes": len(source_bytes), "module_sha256": _digest(__file__),
                "first_method": first, "second_method": second, "direction": "first minus second",
                "expected_repetitions": expected_repetitions,
                "expected_scenarios": expected_scenarios,
                "primary_estimand": "Difference in operational interval coverage over all declared or observed attempts",
                "conditional_estimands": "Paired bias and interval-width differences among repetitions where both methods succeeded",
                "mcse_formula": "sample SD of within-repetition differences / sqrt(number of contributing repetitions); NA for n < 2",
                "missing_record_policy": "Documented failed fits score zero; absent method records are unknown and make official operational all-attempt coverage/contrast not estimable. Separate bounds allow unknown operational scores from zero to one",
                "scope_limit": "Wholly absent repetitions/scenarios require expected_repetitions/expected_scenarios for detection; no causal or formal-study approval is conferred",
                "files": {name: _digest(output / name) for name in ["paired_summary.csv", "paired_replicates.csv"]}}
    (output / "paired_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_csv", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--first", default="mi_design")
    parser.add_argument("--second", default="mi_simple")
    parser.add_argument("--expected-repetitions", type=int)
    parser.add_argument("--expected-scenarios", nargs="+")
    args = parser.parse_args()
    print(compare_csv(args.source_csv, args.output_dir, args.first, args.second, args.expected_repetitions, args.expected_scenarios))


if __name__ == "__main__":
    main()
