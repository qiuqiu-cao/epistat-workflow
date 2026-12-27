"""Content-address selected evidence without rebinding historical task ledgers.

Snapshot receipt and copied objects are ordinary inputs accepted by task spec v1.
This module freezes bytes and declared locations, never scientific/read states.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
from pathlib import Path
import re

from . import core

ROLES = {"external_literature", "external_metadata", "result", "protocol", "internal_validation", "internal_material"}
PREFIX = "workflow/evidence_snapshots_v2"
VOLATILE = {"knowledge/latest.json", "workflow/latest.json", "workflow/tasks/ledger.json", "literature/attachments.json"}


def _fs(path):
    path = Path(path)
    value = str(path.resolve())
    return Path("\\\\?\\" + value) if os.name == "nt" and not value.startswith("\\\\?\\") else path


def _digest(path):
    return hashlib.sha256(_fs(path).read_bytes()).hexdigest()


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def _relative(study, value):
    if not isinstance(value, str) or not value or "\\" in value or Path(value).is_absolute():
        raise ValueError("Evidence paths must be study-relative forward-slash paths")
    if any(part in {".", "..", ""} for part in value.split("/")):
        raise ValueError("Evidence paths must be normalized without traversal")
    path = (Path(study) / value).resolve()
    if not path.is_relative_to(Path(study).resolve()):
        raise ValueError("Evidence path escapes study")
    return path



def _validate_scope(relative, role):
    # These are retrieval/cache artifacts, not stable, independently reviewed evidence.
    if relative.startswith(("knowledge/", "workflow/tasks/", "data/", "workflow/evidence_snapshots/", PREFIX + "/")) or relative in VOLATILE:
        raise ValueError("Do not snapshot mutable indices, task logs, raw data, or other snapshots")
    suffix = Path(relative).suffix.lower()
    if role == "external_literature" and (not relative.startswith("literature/") or suffix not in {".pdf", ".xml", ".html"}):
        raise ValueError("External original must be a document under literature/; provenance and actual content still require review")
    if role == "external_metadata" and (not relative.startswith("literature/") or suffix not in {".json", ".csv", ".ris", ".bib"}):
        raise ValueError("External metadata must be a metadata file under literature/")
    if role == "protocol" and not relative.startswith("protocol/"):
        raise ValueError("Protocol evidence must be under protocol/")
    if role == "result" and not relative.startswith(("runs/", "figures/", "workflow/deliverables/")):
        raise ValueError("Result evidence must have a results, figures or run path")
    if role == "internal_validation" and not relative.startswith(("workflow/", "baseline/")):
        raise ValueError("Validation evidence must be under workflow/ or baseline/")



def _validate_external_content(path, role, content):
    if role != "external_literature":
        return
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf" and not content.startswith(b"%PDF-"):
        raise ValueError("External PDF is not a PDF")
    if suffix in {".html", ".xml"}:
        probe = html.unescape(content[:131072].decode("utf-8", "replace")).casefold()
        if any(marker in probe for marker in ("making sure you're not a bot", "just a moment...", "checking your browser", "cf-chl-")):
            raise ValueError("Challenge page is not an external original")
        if "<" not in probe:
            raise ValueError("External markup source is malformed")


def _immutable_write(path, content):
    target = _fs(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("xb") as stream:
            stream.write(content)
    except FileExistsError:
        if target.read_bytes() != content:
            raise ValueError("Existing snapshot/object differs; never overwrite: " + str(path))


def create_snapshot(study, selections):
    """Freeze explicit path/SHA/location bindings and return task-compatible inputs.

    Selection does not inherit source-level support for all passages. Provenance
    source paths may change later; only the frozen copies are task inputs.
    """
    study = Path(study).resolve()
    if not isinstance(selections, list) or not selections:
        raise ValueError("Snapshot requires a nonempty explicit selection list")
    rows, seen = [], set()
    for item in selections:
        if not isinstance(item, dict):
            raise ValueError("Selection must be an object")
        relative = item.get("path")
        path = _relative(study, relative)
        role, location, fingerprint = item.get("evidence_role"), item.get("location"), item.get("sha256")
        _validate_scope(relative, role)
        if role not in ROLES or not isinstance(location, str) or not location.strip():
            raise ValueError("Each selected file requires evidence_role and checkable location")
        if not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
            raise ValueError("Selection requires an explicit lowercase SHA-256")
        if not _fs(path).is_file() or _digest(path) != fingerprint:
            raise ValueError("Selected evidence is missing or SHA-256 changed: " + relative)
        _validate_external_content(relative, role, _fs(path).read_bytes())
        key = (relative, role, location)
        if key in seen:
            raise ValueError("Duplicate evidence selection")
        seen.add(key)
        rows.append({"source_path": relative, "sha256": fingerprint, "evidence_role": role,
                     "location": location, "source_reading_or_support_effect": "none"})
    rows.sort(key=lambda row: (row["source_path"], row["evidence_role"], row["location"]))
    selection = {"schema_version": 2, "study_id": study.name, "selections": rows,
                 "scientific_review_status": "UNVERIFIED", "snapshot_effect": "selected_bytes_only"}
    snapshot_id = hashlib.sha256(_bytes(selection)).hexdigest()
    folder = f"{PREFIX}/{snapshot_id}"
    files = []
    # Re-read before copying so a change during selection is rejected.
    for row in rows:
        source = _relative(study, row["source_path"])
        content = _fs(source).read_bytes()
        if hashlib.sha256(content).hexdigest() != row["sha256"]:
            raise ValueError("Source changed during snapshot creation")
        _validate_external_content(row["source_path"], row["evidence_role"], content)
        copied = f"{folder}/files/{row['sha256']}"
        _immutable_write(_relative(study, copied), content)
        files.append({**row, "snapshot_path": copied})
    receipt = {**selection, "snapshot_id": snapshot_id, "files": files,
               "provenance_is_not_current_input": True, "retrieval_is_not_verification": True}
    receipt_relative = f"{folder}/snapshot.json"
    _immutable_write(_relative(study, receipt_relative), _bytes(receipt))
    return validate_snapshot(study, receipt_relative)


def validate_snapshot(study, receipt_relative):
    """Validate immutable copies; a source later changing never rewrites history."""
    study = Path(study).resolve()
    path = _relative(study, receipt_relative)
    if not receipt_relative.startswith(PREFIX + "/") or not receipt_relative.endswith("/snapshot.json"):
        raise ValueError("Snapshot receipt must be inside the fixed snapshot directory")
    receipt = json.loads(_fs(path).read_text(encoding="utf-8"))
    if receipt.get("schema_version") != 2 or receipt.get("study_id") != study.name:
        raise ValueError("Unsupported or different-study snapshot")
    selection = {key: receipt[key] for key in ("schema_version", "study_id", "selections", "scientific_review_status", "snapshot_effect")}
    snapshot_id = hashlib.sha256(_bytes(selection)).hexdigest()
    folder = f"{PREFIX}/{snapshot_id}"
    if receipt.get("snapshot_id") != snapshot_id or receipt_relative != f"{folder}/snapshot.json":
        raise ValueError("Snapshot content ID or directory changed")
    if receipt.get("scientific_review_status") != "UNVERIFIED" or receipt.get("snapshot_effect") != "selected_bytes_only":
        raise ValueError("Snapshot cannot grant scientific review")
    if receipt.get("provenance_is_not_current_input") is not True or receipt.get("retrieval_is_not_verification") is not True:
        raise ValueError("Snapshot provenance flags changed")
    rows = receipt.get("files")
    if not isinstance(rows, list) or not rows or len(rows) != len(receipt["selections"]):
        raise ValueError("Snapshot files do not cover selections")
    inputs = {receipt_relative: _digest(path)}
    for source, row in zip(receipt["selections"], rows):
        if not isinstance(row, dict) or {k: v for k, v in row.items() if k != "snapshot_path"} != source:
            raise ValueError("Copied evidence record differs from selection")
        _validate_scope(row.get("source_path", ""), row.get("evidence_role"))
        if row.get("evidence_role") not in ROLES or row.get("source_reading_or_support_effect") != "none":
            raise ValueError("Snapshot evidence role/state changed")
        expected = f"{folder}/files/{row['sha256']}"
        if row.get("snapshot_path") != expected or not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
            raise ValueError("Snapshot object path or SHA-256 invalid")
        copied = _relative(study, expected)
        if not _fs(copied).is_file() or _digest(copied) != row["sha256"]:
            raise ValueError("Snapshot object missing or changed")
        _validate_external_content(row["source_path"], row["evidence_role"], _fs(copied).read_bytes())
        inputs[expected] = row["sha256"]
    return {"status": "bytes_verified", "snapshot_id": snapshot_id,
            "snapshot_receipt": receipt_relative, "inputs": list(inputs), "inputs_sha256": inputs,
            "scientific_review_status": "UNVERIFIED", "completion_effect": "none",
            "source_change_policy": "new explicit snapshot; no automatic legacy task restoration"}
