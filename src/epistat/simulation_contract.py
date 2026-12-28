"""Locked serial simulations. Count every scheduled method, including failures."""
from __future__ import annotations

import json
import math
from pathlib import Path

from .core import METHODS, ROOT, digest, json_read, seed_layout, validate_simulation_config


CONFIG_FIELDS = ("seed", "confidence", "estimand", "analysis_formula", "population", "missingness")


def check_result_grid(frame, config: dict, profile: str = "formal") -> dict:
    """Check all scheduled records, including baselines; no coverage conclusion."""
    import numpy as np
    import pandas as pd
    validate_simulation_config(config, profile)
    fields = {"scenario", "replicate", "sample_seed", "method", "status", "truth"}
    if not fields <= set(frame.columns):
        raise ValueError("Result grid lacks scheduled-record fields")
    if any(frame[name].map(lambda x: isinstance(x, (bool, np.bool_))).any() for name in ("replicate", "sample_seed", "truth")):
        raise ValueError("Booleans cannot represent repetition identifiers, seeds or truths")
    repetitions = config["profiles"][profile]["repetitions"]
    scenarios = [f"{m}_{round(r*100):02d}" for m in config["missingness"]["mechanisms"] for r in config["missingness"]["rates"]]
    expected = {(s, r, m) for s in scenarios for r in range(1, repetitions + 1) for m in METHODS}
    values = pd.to_numeric(frame["replicate"], errors="raise")
    if values.isna().any() or (values != values.round()).any():
        raise ValueError("Result grid repetition identifiers must be integers")
    keys = list(zip(frame.scenario, values.astype(int), frame.method))
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate scheduled method record")
    if set(keys) != expected:
        raise ValueError(f"Incomplete result grid: missing={len(expected-set(keys))}, unexpected={len(set(keys)-expected)}")
    if not frame.status.isin(["ok", "failed"]).all():
        raise ValueError("Result grid status must be ok or documented failed")
    seeds = pd.to_numeric(frame.sample_seed, errors="raise")
    stride, offset = seed_layout(len(scenarios), repetitions)
    if not (seeds == config["seed"] + values * stride).all():
        raise ValueError("Result grid seed mapping differs from the locked serial engine")
    if {"missing_seed", "mi_seed"} & set(frame.columns):
        missing = seeds + frame.scenario.map({s: i for i, s in enumerate(scenarios, 1)})
        for name, scheduled in (("missing_seed", missing), ("mi_seed", missing + offset)):
            if (name not in frame or frame[name].isna().any()
                    or frame[name].map(lambda x: isinstance(x, (bool, np.bool_))).any()
                    or not (pd.to_numeric(frame[name], errors="raise") == scheduled).all()):
                raise ValueError("Result grid missingness or imputation seed mapping differs")
    truth = pd.to_numeric(frame.truth, errors="raise")
    if truth.isna().any() or not truth.map(math.isfinite).all():
        raise ValueError("Result grid lacks finite population truths")
    # The serial engine regenerates each same finite population in every scenario.
    if (truth.groupby(values).nunique() != 1).any():
        raise ValueError("Population truth differs across shared-sample scenarios")
    return {"status": "pass", "profile": profile, "scenarios": scenarios,
            "records": len(keys), "repetitions_per_scenario": repetitions,
            "distinct_population_sample_seeds": int(seeds.nunique()),
            "documented_failed_records": int((frame.status == "failed").sum()),
            "scope": "Completeness/seed/truth checks; numeric estimates still require contextual and paired validation"}


def contract_diagnostics(config: dict, contract: dict, root: Path = ROOT) -> list[str]:
    issues = []
    if not isinstance(contract, dict):
        return ["Implementation contract must be a JSON object"]
    if type(contract.get("schema_version")) is not int or contract.get("schema_version") != 1 or contract.get("study_id") != config.get("study_id"):
        issues.append("Implementation contract schema/study identity mismatch")
    expected = contract.get("config", {})
    if not isinstance(expected, dict):
        expected = {}
        issues.append("Implementation config contract must be an object")
    def typed_equal(first, second):
        return json.dumps(first, sort_keys=True, allow_nan=False) == json.dumps(second, sort_keys=True, allow_nan=False)

    try:
        validate_simulation_config(config, "formal")
        for key in CONFIG_FIELDS:
            if key not in expected or not typed_equal(expected[key], config.get(key)):
                issues.append(f"Implementation contract/config mismatch: {key}")
        if not typed_equal(expected.get("formal_profile"), config.get("profiles", {}).get("formal")):
            issues.append("Implementation contract/config mismatch: formal_profile")
    except (TypeError, ValueError) as exc:
        return [*issues, f"Invalid implementation configuration: {exc}"]
    if contract.get("methods") != METHODS:
        issues.append("Declared comparators differ from the implemented five methods")
    hashes = contract.get("implementation_files_sha256")
    if not isinstance(hashes, dict) or not hashes:
        issues.append("Implementation contract has no source fingerprints")
    else:
        required = {"src/epistat/r/engine.R", "src/epistat/paired.py"}
        if not required <= hashes.keys():
            issues.append("Implementation contract lacks engine/paired source fingerprints")
        for relative, expected_sha in hashes.items():
            if not isinstance(relative, str):
                issues.append("Implementation source path must be a string")
                continue
            path = (root / relative).resolve()
            if not path.is_relative_to(root.resolve()) or not path.is_file() or digest(path) != expected_sha:
                issues.append(f"Implementation source missing or changed: {relative}")
    rates = config.get("missingness", {}).get("rates", [])
    mechanisms = config.get("missingness", {}).get("mechanisms", [])
    scenarios = [f"{m}_{round(r * 100):02d}" for m in mechanisms for r in rates]
    if contract.get("scenarios") != scenarios:
        issues.append("Declared scenario grid differs from executable missingness grid")
    primary = contract.get("primary_comparison", {})
    if not isinstance(primary, dict):
        primary = {}
    if (primary.get("scenario") not in scenarios or primary.get("first") != "mi_design"
            or primary.get("second") != "mi_simple" or primary.get("metric") != "operational_coverage_difference"):
        issues.append("Primary comparison is outside the implemented paired comparison contract")
    if contract.get("extensions_in_current_run") != []:
        issues.append("Stage A cannot activate unimplemented factorial or alternative-model extensions")
    return issues


def _finite(value):
    return type(value) in (float, int) and math.isfinite(value)


def checkpoints(run, config, profile, *, partial=False):
    """Validate before reuse. A partial resume may lack files, never records in a file."""
    from scipy.special import stdtrit

    validate_simulation_config(config, profile)
    root = run / "checkpoints"
    if root.resolve() != run.resolve() / "checkpoints":
        raise ValueError("Unexpected checkpoint directory link")
    available = {p.name: p for p in root.glob("*.json")}
    rates = config["missingness"]["rates"]
    scenarios = {f"{m}_{round(r*100):02d}": (m, r) for m in config["missingness"]["mechanisms"] for r in rates}
    repetitions = config["profiles"][profile]["repetitions"]
    stride, offset = seed_layout(len(scenarios), repetitions)
    indices = {s: i for i, s in enumerate(scenarios, 1)}
    engine = run / "engine_snapshot.R"
    # Historical default runs did not record the two derived seeds. Do not silently
    # bless an old, overlapping layout as current or edit a historic receipt.
    streams = ((stride, offset) != (100, 500000)
               or (engine.is_file() and b"simulation_seeds <-" in engine.read_bytes()))
    planned = {f"{s}_r{i:04d}.json": (s, i) for s in scenarios for i in range(1, repetitions + 1)}
    if available.keys() - planned.keys() or (not partial and available.keys() != planned.keys()):
        raise ValueError(f"Incomplete result grid: missing={len(planned.keys()-available.keys())}, "
                         f"unexpected={len(available.keys()-planned.keys())}")
    truths = {}
    for name, path in sorted(available.items()):
        if path.resolve() != root.resolve() / name or not path.is_file():
            raise ValueError("Unexpected checkpoint link")
        item = json_read(path)
        scenario, rep = planned[name]
        sample_seed = config["seed"] + rep * stride
        missing_seed = sample_seed + indices[scenario]
        if (not isinstance(item, dict) or item.get("scenario") != scenario
                or type(item.get("replicate")) is not int or item["replicate"] != rep
                or type(item.get("sample_seed")) is not int or item["sample_seed"] != sample_seed
                or (item.get("mechanism"), item.get("rate")) != scenarios[scenario]):
            raise ValueError(f"Invalid checkpoint identity or seed: {name}")
        if streams or "missing_seed" in item or "mi_seed" in item:
            for field, expected in (("missing_seed", missing_seed), ("mi_seed", missing_seed + offset)):
                if type(item.get(field)) is not int or item[field] != expected:
                    raise ValueError(f"Invalid checkpoint {field}: {name}")
        truth = item.get("truth")
        if not _finite(truth) or truths.setdefault(rep, truth) != truth:
            raise ValueError(f"Population truth differs or is missing: {name}")
        size = item.get("sample_n")
        pop = item.get("population_n")
        missing = item.get("missing_fraction")
        if (type(size) is not int or type(pop) is not int or not 0 < size <= pop
                or not _finite(missing) or not 0 <= missing <= 1):
            raise ValueError(f"Invalid checkpoint population, sample or missingness: {name}")
        rows = item.get("records")
        if (not isinstance(rows, list) or len(rows) != len(METHODS)
                or not all(isinstance(row, dict) and isinstance(row.get("method"), str) for row in rows)
                or {r["method"] for r in rows} != set(METHODS)):
            raise ValueError(f"Duplicate or missing scheduled methods: {name}")
        for row in rows:
            if (not _finite(row.get("truth")) or row["truth"] != truth
                    or row.get("status") not in ("ok", "failed")
                    or any(k in row for k in ("scenario", "replicate", "sample_seed", "missing_seed", "mi_seed", "mechanism", "rate",
                                               "sample_n", "population_n", "missing_fraction"))):
                raise ValueError(f"Invalid result identity or status: {name}")
            if row["status"] == "failed":
                if (not isinstance(row.get("error"), str) or not row["error"].strip()
                        or any(row.get(k) is not None for k in ("estimate", "lower", "upper", "covered"))):
                    raise ValueError(f"Undocumented method failure: {name}")
                continue
            if (not all(_finite(row.get(k)) for k in ("estimate", "lower", "upper"))
                    or not row["lower"] <= row["estimate"] <= row["upper"]
                    or row.get("covered") is not (row["lower"] <= truth <= row["upper"])):
                raise ValueError(f"Invalid estimate or coverage: {name}")
            if (type(row.get("n")) is not int or not 0 < row["n"] <= size
                    or any(not _finite(row.get(k)) or row[k] <= 0 for k in ("se", "variance", "df"))):
                raise ValueError(f"Invalid sample or uncertainty: {name}")
            width = row["se"] * stdtrit(row["df"], (1 + config["confidence"]) / 2)
            if (not math.isclose(row["variance"], row["se"] * row["se"], rel_tol=1e-9)
                    or not math.isclose(row["estimate"] - width, row["lower"], abs_tol=1e-10)
                    or not math.isclose(row["estimate"] + width, row["upper"], abs_tol=1e-10)):
                raise ValueError(f"Interval or variance does not reproduce: {name}")
        yield path, item


def validate_run_grid(run, signature, *, partial=False):
    for _ in checkpoints(run, signature["config"], signature["profile"], partial=partial):
        pass


def verify_implementation(study, config):
    path = study / "protocol/implementation_contract_v4.json"
    if path.exists():
        issues = contract_diagnostics(config, json_read(path))
        if issues:
            raise ValueError("Implementation contract mismatch: " + ", ".join(issues))
