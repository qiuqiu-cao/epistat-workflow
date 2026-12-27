"""Compare retained simulation runs and inspect a completed smoke run read-only.

Example: python scripts/verify_delivery.py --first PATH --second PATH
         --smoke PATH --output studies/STUDY/reports/reproducibility.json
Only elapsed_seconds is excluded from comparison. Numerical checkpoints are preserved.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from epistat import core, isolation, simulation_contract

ROOT = Path(__file__).resolve().parents[1]


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate field in retained simulation JSON")
    return result


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_fields)


def encoded(value):
    # The exact same typed representation is used both for comparison and digesting.
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def comparable(value):
    if isinstance(value, dict):
        return {key: comparable(item) for key, item in value.items() if key != "elapsed_seconds"}
    if isinstance(value, list):
        return [comparable(item) for item in value]
    return value


def checkpoints(path):
    return {file.name: file for file in sorted((path / "checkpoints").glob("*.json"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", type=Path, required=True)
    parser.add_argument("--second", type=Path, required=True)
    parser.add_argument("--smoke", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with isolation.research_command(ROOT, generic=True):
        isolation.check_io(ROOT, args.first, args.second, args.smoke, output=args.output)
        return _compare(args)


def _compare(args):
    first, second = args.first.resolve(), args.second.resolve()
    if first == second:
        raise ValueError("A run cannot serve as its own reproduction")
    smoke_check = None
    if args.smoke is not None:
        owner = second.parent.parent
        if second.parent.name != "runs" or owner.parent != ROOT / "studies":
            raise ValueError("A smoke check requires a canonical study run as --second")
        smoke_check = core.inspect_completed_smoke(owner, args.smoke)
    for folder in (first, second, args.smoke):
        if folder is None:
            continue
        if folder.resolve() != folder.absolute() or (folder / "checkpoints").resolve() != (folder / "checkpoints").absolute():
            raise ValueError("Run directories cannot be redirected")
        isolation.check_io(ROOT, folder / "manifest.json", folder / "engine_snapshot.R",
                           *checkpoints(folder).values(), output=args.output)
    if args.output.exists():
        previous = read(args.output)
        if not (isinstance(previous, dict) and previous.get("canonical_run") == str(second.relative_to(ROOT))
                and "normalized_second_sha256" in previous and "all_core_results_equal" in previous):
            raise ValueError("Only refresh this run's own reproducibility report")
    first_meta, second_meta = read(first / "manifest.json"), read(second / "manifest.json")
    if first_meta.get("run_id") and first_meta["run_id"] == second_meta.get("run_id"):
        raise ValueError("Duplicate run identity is not a separate reproduction")
    for folder, meta in ((first, first_meta), (second, second_meta)):
        if meta["status"] != "complete" or meta["signature"]["kind"] != "simulate":
            raise RuntimeError("Both inputs must be completed simulation runs")
        if meta.get("run_id", folder.name) != folder.name:
            raise ValueError("Manifest run ID differs from its directory")
        if folder.parent.parent.parent == ROOT / "studies":
            if folder.parent.name != "runs" or meta["signature"]["config"].get("study_id") != folder.parent.parent.name:
                raise ValueError("Run configuration belongs to another study")
        core.verify_execution(folder, meta)
        simulation_contract.validate_run_grid(folder, meta["signature"])
    if (encoded(first_meta["signature"]["config"]) != encoded(second_meta["signature"]["config"])
            or first_meta["signature"]["profile"] != second_meta["signature"]["profile"]):
        raise RuntimeError("Runs have different configurations or profiles")
    config = second_meta["signature"]["config"]
    expected = config["profiles"][second_meta["signature"]["profile"]]["repetitions"] * len(config["missingness"]["mechanisms"]) * len(config["missingness"]["rates"])
    left, right = checkpoints(first), checkpoints(second)
    if type(expected) is not int or expected <= 0 or len(left) != expected or left.keys() != right.keys():
        raise RuntimeError("Missing checkpoints or different checkpoint names")
    mismatches = []
    matched_records = failed_records = 0
    first_digest, second_digest = hashlib.sha256(), hashlib.sha256()
    for name in left:
        a, b = comparable(read(left[name])), comparable(read(right[name]))
        one, two = encoded(a), encoded(b)
        if one != two:
            mismatches.append(name)
        matched_records += len(b["records"])
        failed_records += sum(row["status"] == "failed" for row in b["records"])
        for digest, value in ((first_digest, one), (second_digest, two)):
            digest.update(encoded(name) + b"\n" + value + b"\n")
    if mismatches or first_digest.digest() != second_digest.digest():
        raise RuntimeError(f"Core results differ: {mismatches[:10]}")
    meta = second_meta
    snapshot = second / "engine_snapshot.R"
    current = ROOT / "src/epistat/r/engine.R"
    snapshot_valid = snapshot.exists() and sha(snapshot) == meta.get("engine_sha256")
    current_matches = snapshot_valid and sha(snapshot) == sha(current)
    if not snapshot_valid:
        raise RuntimeError("Canonical run's statistical engine snapshot is missing or changed")
    evidence = {
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "first_run": str(first.relative_to(ROOT)),
        "canonical_run": str(second.relative_to(ROOT)),
        "checkpoints_compared": len(left),
        "records_compared": matched_records, "failed_records": failed_records,
        "successful_records": matched_records - failed_records,
        "comparison": "Exact typed JSON equality; only elapsed_seconds excluded",
        "receipt_present": {"first": "execution_files" in first_meta, "second": "execution_files" in second_meta},
        "execution_receipts_checked": all("execution_files" in item for item in (first_meta, second_meta)),
        "excluded_fields": ["elapsed_seconds"],
        "normalized_first_sha256": first_digest.hexdigest(),
        "normalized_second_sha256": second_digest.hexdigest(),
        "all_core_results_equal": True,
        "engine_snapshot_sha256": sha(snapshot),
        "snapshot_matches_recorded_sha256": snapshot_valid,
        "snapshot_matches_current_statistical_engine": current_matches,
        "first_manifest_sha256": sha(first / "manifest.json"),
        "canonical_manifest_sha256": sha(second / "manifest.json"),
        "scientific_approval": "UNVERIFIED",
        "provenance_note": "Compared retained checkpoints and checked the canonical engine snapshot. "
                           "Separate execution, raw-data authenticity and scientific validity require independent review.",
    }
    if smoke_check is not None:
        # Never dispatch a mutating resume. The CLI independently validates the same exact study and run.
        command = [sys.executable, "-B", "-X", "utf8", "-m", "epistat", "simulate", smoke_check["study"],
                   "--profile", "smoke", "--resume", smoke_check["run"], "--check-resume"]
        allowed = {"PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "OS",
                   "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "TEMP", "TMP", "TZ", "LANG", "LC_ALL"}
        env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
        env.update(PYTHONPATH=str(ROOT / "src"), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=180,
                                env=env)
        if (result.returncode or json.loads(result.stdout) != smoke_check
                or core.inspect_completed_smoke(second.parent.parent, args.smoke) != smoke_check):
            raise RuntimeError("Read-only smoke checks disagreed or retained inputs changed")
        evidence["smoke_preflight"] = smoke_check
    for folder, meta in ((first, first_meta), (second, second_meta)):
        if encoded(read(folder / "manifest.json")) != encoded(meta):
            raise ValueError("Manifest changed during comparison")
        core.verify_execution(folder, meta)
    core.json_write(args.output, evidence)
    print(json.dumps(evidence, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
