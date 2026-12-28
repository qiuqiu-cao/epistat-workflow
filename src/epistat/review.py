"""Human protocol review records for formal simulation runs.

Creating a record only records a pending request.  A reviewer must complete the
plan and explicitly edit the decision fields of a newly captured review; neither
this module nor statistical test success supplies scientific approval.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import uuid

from typing import Any

import yaml

from .contracts import FormalApproval
from .core import ROOT, code_fingerprint, dependencies, digest, now, r_info


PLAN_FIELDS = (
    "research_question", "aims", "data_generating_mechanisms", "estimand",
    "methods", "performance_measures", "failure_policy", "mc_precision",
    "sensitivity_analysis", "implementation_scope",
)
PLAN_QUESTIONS = {
    "research_question": "Which specific epidemiological/statistical question will this study answer?",
    "aims": "State falsifiable aims and the comparison that addresses each aim.",
    "data_generating_mechanisms": "Specify finite populations, sampling designs and MCAR/MAR/MNAR scenarios.",
    "estimand": "Define the finite-population regression projection and how its truth is computed.",
    "methods": "Specify comparators, imputation models, pooling and finite-design-df intervals.",
    "performance_measures": "Define bias, coverage, width, failure rates and their denominators.",
    "failure_policy": "Specify which failures count in the denominator and handling of partial estimates.",
    "mc_precision": "Justify repetitions and Monte Carlo SE targets for each primary measure.",
    "sensitivity_analysis": "Prespecify sensitivity scenarios, including limits of MNAR inference.",
    "implementation_scope": "Map plan choices to the implemented engine and list unsupported features.",
}
_PLACEHOLDERS = re.compile(
    r"^(?:todo|tbd|pending|unknown|n/?a|none|placeholder|fill(?:\s+in)?|"
    r"待填写|待补充|待定|暂无|未确定|示例|演示|[.\-…]+)$", re.IGNORECASE,
)
_DEMO_PURPOSE = re.compile(r"demonstration|\bdemo\b|\bsmoke\b|演示|示例", re.IGNORECASE)
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_REFERENCE_SECTIONS = (
    "weights", "finite_truth", "design_variance", "domain", "mi", "interval",
    "reproducibility", "checkpoint_resume",
)

# The original q20 candidate exhausted its scientific revisions. Its explicit
# gate applies to the legacy runner as well as the newer interval runtime.
# Other studies retain their existing review schema and behavior.
_INTERVAL_STUDY = "survey_mi_interval_v1"
_INTERVAL_GATE = "protocol/method_gate_round2.json"

def _interval_gate_required(study: Path, config: dict) -> bool:
    by_name = Path(study).name.casefold() == _INTERVAL_STUDY
    by_config = isinstance(config, dict) and config.get("study_id") == _INTERVAL_STUDY
    if by_name != by_config:
        raise ValueError("Scientific gate study identity mismatch")
    return by_name

def _require_interval_gate(study: Path, config: dict) -> str | None:
    if not _interval_gate_required(study, config):
        return None
    path = _contained(study, _INTERVAL_GATE)
    if not path.is_file():
        raise ValueError("Scientific gate missing; formal run refused")
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Scientific gate has duplicate keys")
            result[key] = value
        return result
    try:
        raw = path.read_bytes()
        gate = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Scientific gate contains nonfinite number")))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unreadable scientific gate: {exc}") from exc
    if not isinstance(gate, dict):
        raise ValueError("Scientific gate must be a JSON object")
    conditions = gate.get("release_conditions")
    if gate.get("schema_version") != "method_gate_round2" or gate.get("study") != _INTERVAL_STUDY:
        raise ValueError("Scientific gate schema or study identity invalid")
    if (gate.get("scientific_gate") != "ESTABLISHED" or gate.get("formal_allowed") is not True):
        raise ValueError("Scientific gate is closed; formal run refused")
    if (not isinstance(conditions, list) or len(conditions) != 4
            or any(not isinstance(item, dict) for item in conditions)
            or {item.get("id") for item in conditions} != {"C1", "C2", "C3", "C4"}
            or any(item.get("met") is not True for item in conditions)):
        raise ValueError("Scientific release conditions are incomplete or unmet")
    return hashlib.sha256(raw).hexdigest()


def _canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _value_digest(value) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _contained(base: Path, relative: str | Path) -> Path:
    base = Path(base).resolve()
    path = base / relative
    if not path.resolve().is_relative_to(base):
        raise ValueError(f"Review path escapes its study/root directory: {relative}")
    return path


def _study(study: Path) -> Path:
    path = Path(study).resolve()
    if not path.is_dir():
        raise ValueError(f"Study directory does not exist: {study}")
    return path


def _read_json(path: Path) -> dict:
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unreadable review evidence: {path.name}: {exc}") from exc
    if not isinstance(result, dict):
        raise ValueError(f"Review evidence must be a JSON object: {path.name}")
    return result


def _write_new(path: Path, value) -> None:
    # Never replace an earlier review or snapshot, including after a partial failure.
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def ensure_formal_plan(study: Path, config: dict) -> Path:
    """Create an explicitly incomplete ADEMP scaffold without replacing a plan."""
    study = _study(study)
    plan = _contained(study, "protocol/formal_plan.yaml")
    if plan.exists():
        if not plan.is_file():
            raise ValueError("protocol/formal_plan.yaml must be a file")
        return plan
    plan.parent.mkdir(parents=True, exist_ok=True)
    value = {"schema_version": 1, "study_id": config.get("study_id"),
             "status": "pending", "purpose": "Demonstration scaffold; not approved formal research"}
    value.update({field: "" for field in PLAN_FIELDS})
    value["questions"] = PLAN_QUESTIONS.copy()
    try:
        with plan.open("x", encoding="utf-8", newline="\n") as stream:
            yaml.safe_dump(value, stream, allow_unicode=True, sort_keys=False)
    except FileExistsError:
        pass  # A simultaneously created plan remains authoritative.
    return plan


def _substantive(value, *, nested=False) -> bool:
    if isinstance(value, str):
        text = value.strip()
        return bool(text) and not _PLACEHOLDERS.fullmatch(text) and not text.startswith(("<", "[TODO", "[TBD"))
    if isinstance(value, dict):
        return bool(value) and all(_substantive(item, nested=True) for item in value.values())
    if isinstance(value, list):
        return bool(value) and all(_substantive(item, nested=True) for item in value)
    # Structured plans may contain numeric targets and flags. Bare flags/counts
    # cannot by themselves replace a description of an ADEMP component.
    return nested and (isinstance(value, bool) or
                       (isinstance(value, (int, float)) and math.isfinite(value)))


def _plan_diagnostics(study: Path, config: dict) -> list[str]:
    path = _contained(study, "protocol/formal_plan.yaml")
    if not path.is_file():
        return ["Missing protocol/formal_plan.yaml; create and complete the ADEMP plan."]
    try:
        plan = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        return [f"Cannot parse formal_plan.yaml: {exc}"]
    if not isinstance(plan, dict):
        return ["Formal plan must be a YAML mapping."]
    issues = []
    if type(plan.get("schema_version")) is not int or plan["schema_version"] != 1:
        issues.append("Formal plan schema_version must be 1.")
    if plan.get("study_id") != config.get("study_id"):
        issues.append("Formal plan study_id must match the config.")
    if plan.get("status") != "formal":
        issues.append("Formal plan status must be 'formal' after substantive completion.")
    for label, purpose in [("Plan", plan.get("purpose")), ("Config", config.get("purpose"))]:
        if not _substantive(purpose) or _DEMO_PURPOSE.search(str(purpose)):
            issues.append(f"{label} purpose must describe formal research, not demonstration.")
    for field in PLAN_FIELDS:
        if not _substantive(plan.get(field)):
            issues.append(f"Complete substantive formal plan field: {field}.")
    return issues


def _optional_hash(base: Path, relative: str) -> str | None:
    path = _contained(base, relative)
    return digest(path) if path.is_file() else None


def _protocol_files(study: Path) -> dict[str, str]:
    protocol = _contained(study, "protocol")
    files: dict[str, str] = {}
    if not protocol.exists():
        return files
    for item in sorted(protocol.rglob("*")):
        relative = item.relative_to(study)
        # Review history and snapshots are evidence of review, not plan inputs.
        if relative.parts[:2] == ("protocol", "reviews"):
            continue
        _contained(study, relative)
        if item.is_file() and (item.suffix.lower() in {".md", ".json", ".csv"} or relative.as_posix() == "protocol/formal_plan.yaml"):
            files[relative.as_posix()] = digest(item)
    return files


def _capture_binding(study: Path, config: dict) -> dict:
    root = Path(ROOT).resolve()
    lock_names = {"requirements.lock", "renv.lock"}
    lock_names.update(path.name for path in root.glob("*.lock") if path.is_file())
    validation_files = ["src/epistat/r/engine.R", "tests/reference_statistics.R",
                        "tests/evidence/reference_evidence.json", "tests/evidence/validation_manifest.json",
                        "tests/evidence/pytest_result.txt"]
    docs = _protocol_files(study)
    binding = {
        "config_sha256": _value_digest(config), "code_sha256": code_fingerprint(),
        "dependency_lock_sha256": {name: _optional_hash(root, name) for name in sorted(lock_names)},
        "dependency_spec_sha256": _optional_hash(root, "pyproject.toml"),
        "protocol_files_sha256": docs, "plan_signature": _value_digest(docs),
        "scientific_evidence_files_sha256": {
            name: _optional_hash(study, name) for name in (
                "literature/combined_records.json", "literature/claim_support.csv",
                "literature/claim_support_v4.json")},
        "statistical_validation_sha256": {name: _optional_hash(root, name) for name in validation_files},
    }
    if _interval_gate_required(study, config):
        binding["scientific_gate"] = {"path": _INTERVAL_GATE,
                                      "sha256": _optional_hash(study, _INTERVAL_GATE)}
    return binding


def _validation_diagnostics(binding: dict) -> list[str]:
    issues = []
    for name, value in binding["dependency_lock_sha256"].items():
        if value is None:
            issues.append(f"Missing dependency lock: {name}.")
    hashes = binding["statistical_validation_sha256"]
    for name, value in hashes.items():
        if value is None:
            issues.append(f"Missing statistical validation evidence: {name}.")
    if any(value is None for value in hashes.values()):
        return issues
    try:
        manifest = _read_json(_contained(ROOT, "tests/evidence/validation_manifest.json"))
        evidence = _read_json(_contained(ROOT, "tests/evidence/reference_evidence.json"))
        result = _contained(ROOT, "tests/evidence/pytest_result.txt").read_text(encoding="utf-8")
    except (ValueError, OSError, UnicodeError) as exc:
        return issues + [str(exc)]
    expected = {
        "reference_engine_sha256": hashes["src/epistat/r/engine.R"],
        "reference_script_sha256": hashes["tests/reference_statistics.R"],
        "reference_evidence_sha256": hashes["tests/evidence/reference_evidence.json"],
    }
    for field, current in expected.items():
        if manifest.get(field) != current:
            issues.append(f"Statistical validation digest mismatch: {field}; rerun independent R validation.")
    summary = manifest.get("suite_result")
    if (not isinstance(summary, str) or not re.search(r"\b[1-9]\d* passed\b", summary)
            or re.search(r"\b(?:failed|errors?)\b", summary, re.IGNORECASE) or summary not in result):
        issues.append("Validation manifest must match captured successful pytest evidence.")
    for section in _REFERENCE_SECTIONS:
        if not isinstance(evidence.get(section), dict) or not evidence[section]:
            issues.append(f"Independent R reference evidence missing section: {section}.")
    return issues


def _runtime_diagnostics(config: dict) -> list[str]:
    """Inspect installed packages only after an approved record passes file checks.

    Unchanged lock files do not prove the installed R library is unchanged. The
    numerical validation must have used the same package/runtime versions as a
    formal execution. Pending records and pending dashboards never launch R.
    """
    manifest = _read_json(_contained(ROOT, "tests/evidence/validation_manifest.json"))
    issues = []
    try:
        current = {"python_packages": dependencies(), "r_packages": r_info(config)}
    except Exception as exc:
        return [f"Cannot verify installed statistical dependencies: {exc}"]
    for field, actual in current.items():
        expected = manifest.get(field)
        if not isinstance(expected, dict) or not expected:
            issues.append(f"Validation manifest lacks installed {field} metadata.")
        elif actual != expected:
            issues.append(f"Installed {field} differs from statistical validation; rerun validation in this environment.")
    if manifest.get("python") != sys.version:
        issues.append("Python runtime differs from statistical validation; rerun validation in this environment.")
    return issues


def create_plan_review(study: Path, config: dict) -> Path:
    """Capture an immutable plan/binding snapshot and an unapproved review form."""
    study = _study(study)
    ensure_formal_plan(study, config)
    binding = _capture_binding(study, config)
    issues = _plan_diagnostics(study, config) + _validation_diagnostics(binding)
    if _interval_gate_required(study, config):
        try:
            _require_interval_gate(study, config)
        except ValueError as exc:
            issues.append(str(exc))
    created = now()
    label = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%dT%H%M%S%f")
    review_id = f"{label}_formal_{uuid.uuid4().hex[:12]}"
    folder = _contained(study, Path("protocol/reviews") / review_id)
    folder.mkdir(parents=True, exist_ok=False)
    _write_new(folder / "config_snapshot.json", config)
    snapshots = {"config_snapshot.json": digest(folder / "config_snapshot.json")}
    for relative, expected in binding["protocol_files_sha256"].items():
        source = _contained(study, relative)
        target = _contained(study, folder.relative_to(study) / "protocol_snapshot" / Path(relative).relative_to("protocol"))
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(source.read_bytes())
        if digest(target) != expected:
            raise ValueError("Protocol changed during review capture; create a new review.")
        snapshots[target.relative_to(folder).as_posix()] = expected
    schema_version = 2 if _interval_gate_required(study, config) else 1
    signed = {"schema_version": schema_version, "review_id": review_id, "created_at": created,
              "binding": binding, "snapshot_files_sha256": snapshots}
    _write_new(folder / "signed_snapshot.json", signed)
    record = {
        "schema_version": schema_version, "review_id": review_id, "created_at": created,
        "decision": "pending", "reviewer": "", "reviewed_at": None, "findings": [],
        "implementation_scope_checked": False, "statistical_validation_checked": False,
        "binding": binding, "binding_sha256": _value_digest(binding),
        "signed_snapshot_sha256": digest(folder / "signed_snapshot.json"),
        "diagnostics_at_creation": issues,
        "review_instructions": "Complete the scientific plan before creating the review to approve. "
                               "A human reviewer edits decision, reviewer, reviewed_at, findings and check flags. "
                               "Do not edit binding/snapshots. Changed inputs require a new review; successful tests "
                               "do not establish scientific adequacy or novelty.",
    }
    _write_new(folder / "review.json", record)
    return folder / "review.json"


def _timestamp(value, label: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a timezone-aware ISO timestamp")
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{label} must be a timezone-aware ISO timestamp") from exc
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError(f"{label} must be a timezone-aware ISO timestamp")
    return timestamp


def _validate_record(study: Path, config: dict, review_id: str) -> dict:
    scientific_gate_sha = _require_interval_gate(study, config)
    schema_version = 2 if scientific_gate_sha is not None else 1
    if not isinstance(review_id, str) or not _ID.fullmatch(review_id):
        raise ValueError("Invalid formal review ID")
    folder = _contained(study, Path("protocol/reviews") / review_id)
    record_path = _contained(study, folder.relative_to(study) / "review.json")
    if not record_path.is_file():
        raise ValueError(f"Missing formal review: {review_id}")
    record = _read_json(record_path)
    if type(record.get("schema_version")) is not int or record["schema_version"] != schema_version or record.get("review_id") != review_id:
        raise ValueError("Invalid formal review schema or ID")
    decision = record.get("decision")
    if decision != "approved":
        raise ValueError(f"Formal review is {decision or 'incomplete'}; explicit human approval is required")
    if not _substantive(record.get("reviewer")) or not isinstance(record.get("reviewer"), str):
        raise ValueError("Approved formal review requires a named reviewer")
    created = _timestamp(record.get("created_at"), "created_at")
    reviewed = _timestamp(record.get("reviewed_at"), "reviewed_at")
    if reviewed < created or reviewed > datetime.now(timezone.utc):
        raise ValueError("reviewed_at must be at or after creation and not in the future")
    findings = record.get("findings")
    if not isinstance(findings, list):
        raise ValueError("Review findings must be a list of {id, description, resolved} objects")
    for item in findings:
        if (not isinstance(item, dict) or not isinstance(item.get("id"), str) or not _substantive(item.get("id"))
                or not isinstance(item.get("description"), str) or not _substantive(item.get("description"))
                or type(item.get("resolved")) is not bool):
            raise ValueError("Review findings require substantive id/description and boolean resolved")
        if not item["resolved"]:
            raise ValueError("Approved formal review has unresolved findings")
    for field in ("implementation_scope_checked", "statistical_validation_checked"):
        if record.get(field) is not True:
            raise ValueError(f"Approved formal review requires {field}=true")
    signed_path = _contained(study, folder.relative_to(study) / "signed_snapshot.json")
    if not signed_path.is_file() or digest(signed_path) != record.get("signed_snapshot_sha256"):
        raise ValueError("Formal review signed snapshot is missing or modified")
    signed = _read_json(signed_path)
    binding = record.get("binding")
    if (not isinstance(binding, dict) or record.get("binding_sha256") != _value_digest(binding)
            or type(signed.get("schema_version")) is not int or signed["schema_version"] != schema_version or signed.get("review_id") != review_id
            or signed.get("created_at") != record.get("created_at") or signed.get("binding") != binding):
        raise ValueError("Formal review binding or signed snapshot is inconsistent")
    if scientific_gate_sha is not None and binding.get("scientific_gate") != {"path": _INTERVAL_GATE, "sha256": scientific_gate_sha}:
        raise ValueError("Formal review lacks current scientific gate binding")
    snapshot_files = signed.get("snapshot_files_sha256")
    if not isinstance(snapshot_files, dict) or not snapshot_files:
        raise ValueError("Formal review plan snapshots are missing")
    required_snapshots = {"config_snapshot.json"} | {
        "protocol_snapshot/" + str(Path(name).relative_to("protocol")).replace("\\", "/")
        for name in binding.get("protocol_files_sha256", {})
    }
    if set(snapshot_files) != required_snapshots:
        raise ValueError("Formal review snapshot file list is inconsistent")
    for name, expected in snapshot_files.items():
        path = _contained(study, folder.relative_to(study) / name)
        if not path.is_file() or digest(path) != expected:
            raise ValueError(f"Formal review snapshot missing or modified: {name}")
    current = _capture_binding(study, config)
    if current != binding:
        changes = [key for key in current if current.get(key) != binding.get(key)]
        raise ValueError("Stale formal review; inputs changed: " + ", ".join(changes) + ". Create a new review.")
    issues = _plan_diagnostics(study, config) + _validation_diagnostics(current)
    if issues:
        raise ValueError("Formal review incomplete or unvalidated: " + " ".join(issues))
    runtime_issues = _runtime_diagnostics(config)
    if runtime_issues:
        raise ValueError("Formal review environment unvalidated: " + " ".join(runtime_issues))
    return {"review_id": review_id, "review_sha256": digest(record_path),
            "plan_signature": binding["plan_signature"], "config_sha256": binding["config_sha256"],
            "code_sha256": binding["code_sha256"], "reviewer": record["reviewer"],
            "reviewed_at": record["reviewed_at"], "signed_snapshot_sha256": record["signed_snapshot_sha256"]}


def validate_formal_review(study: Path, config: dict[str, Any], review_id: str | None) -> dict[str, Any]:
    """Refuse formal execution unless the selected human review binds current inputs."""
    study = _study(study)
    if review_id is None:
        raise ValueError("Formal simulation requires an explicit approved review ID; create a pending plan review first")
    result = _validate_record(study, config, review_id)
    if _interval_gate_required(study, config):
        # A future green scientific gate cannot bypass the still-missing
        # cross-run budget, watchdog and recovery integration.
        raise ValueError("Formal engineering is not integrated for survey_mi_interval_v1; no process launched")
    return result


def issue_formal_approval(study: Path, config: dict[str, Any], review_id: str | None) -> FormalApproval:
    """Validate a formal review record and issue an unforgeable FormalApproval token."""
    validated = validate_formal_review(study, config, review_id)
    resolved_study = _study(study)
    folder = _contained(resolved_study, Path("protocol/reviews") / str(validated["review_id"]))
    record = _read_json(_contained(resolved_study, folder.relative_to(resolved_study) / "review.json"))
    gate_binding = record.get("binding", {}).get("scientific_gate")
    gate_sha = gate_binding.get("sha256") if isinstance(gate_binding, dict) else None
    return FormalApproval._issue_from_review(
        study_id=str(config.get("study_id", resolved_study.name)),
        review_id=str(validated["review_id"]),
        reviewer=str(validated["reviewer"]),
        reviewed_at=str(validated["reviewed_at"]),
        binding_sha256=str(record["binding_sha256"]),
        scientific_gate_sha256=gate_sha,
    )


def formal_review_status(study: Path, config: dict) -> dict:
    """Read-only dashboard information; malformed records never break a dashboard."""
    reviews = []
    diagnostics = []
    try:
        study = _study(study)
        binding = _capture_binding(study, config)
        diagnostics = _plan_diagnostics(study, config) + _validation_diagnostics(binding)
        folder = _contained(study, "protocol/reviews")
        for directory in sorted(folder.iterdir()) if folder.is_dir() else []:
            if not directory.is_dir():
                continue
            item: dict[str, Any] = {"review_id": directory.name, "status": "invalid", "diagnostics": []}
            try:
                record = _read_json(_contained(study, directory.relative_to(study) / "review.json"))
                item.update(decision=record.get("decision"), created_at=record.get("created_at"),
                            reviewer=record.get("reviewer"), reviewed_at=record.get("reviewed_at"))
                if record.get("decision") in {"pending", "rejected"}:
                    item["status"] = record["decision"]
                    item["diagnostics"] = record.get("diagnostics_at_creation", [])
                else:
                    _validate_record(study, config, directory.name)
                    item["status"] = ("scientific_review_accepted_but_engineering_closed"
                                      if _interval_gate_required(study, config) else "approved")
            except (ValueError, OSError, TypeError, KeyError) as exc:
                message = str(exc)
                item["status"] = "stale" if "Stale formal review" in message else "invalid"
                item["diagnostics"] = [message]
            reviews.append(item)
    except (ValueError, OSError, TypeError, KeyError) as exc:
        diagnostics.append(str(exc))
    approved = [item["review_id"] for item in reviews if item["status"] == "approved"]
    status = "approved" if approved else (reviews[-1]["status"] if reviews else "missing")
    return {"status": status, "approved_review_ids": approved, "review_count": len(reviews),
            "reviews": reviews, "diagnostics": diagnostics}


def empirical_approval(study: Path, review_id: str) -> FormalApproval:
    """Issue only after rebuilding the empirical binding. Never reuse a simulation record."""
    from . import empirical
    record = empirical.validate_record(study, review_id)
    return FormalApproval._issue_from_review(
        study_id=study.name, review_id=review_id, reviewer=record["reviewer"],
        reviewed_at=record["reviewed_at"], binding_sha256=record["binding_sha256"],
        scientific_gate_sha256=record["binding"]["selection"]["cycle_sha256"])
