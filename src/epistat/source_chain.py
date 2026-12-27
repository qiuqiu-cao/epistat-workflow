"""Local, optional input lineage for dry cases. A byte check never certifies a data source."""
from __future__ import annotations

import json
from pathlib import Path
import re

from . import core
from .contracts import RawDownloadReceipt


def _file(study, name):
    if not isinstance(name, str) or not name.strip() or Path(name).is_absolute():
        raise ValueError("Use a study-relative source path")
    path = study / name
    if (path.resolve() != path or not path.is_relative_to(study) or not path.is_file()
            or not path.stat().st_size or path.is_relative_to(study / "workflow")):
        raise ValueError("Missing or redirected source file")
    return path


def manifest(study, case):
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", case):
        raise ValueError("Invalid source case")
    path = study / "protocol/provenance" / f"{case}.json"
    if path.resolve() != path:
        raise ValueError("Redirected provenance manifest")
    return path


def _inventory(study, case, data, receipts, transforms):
    for group in (receipts, transforms):
        if not isinstance(group, list) or not group or len(set(group)) != len(group):
            raise ValueError("List distinct original download receipts and preparation code")
    hashes = {}

    def bind(name):
        file = _file(study, name)
        hashes[file.relative_to(study).as_posix()] = core.digest(file)
        return file

    table = bind(data)
    originals = set()
    for name in receipts:
        receipt = RawDownloadReceipt(**core.json_read(bind(name)))
        raw = bind(receipt.local_path)
        if raw in originals:
            raise ValueError("Repeated raw file")
        originals.add(raw)
        receipt.verify_on_disk(study)
        if not re.match(r"(?i)^https?://", receipt.data_dictionary_path):
            bind(receipt.data_dictionary_path)
    for name in transforms:
        code = bind(name)
        if code == table or code in originals or code.suffix.lower() not in {".r", ".py", ".sql"}:
            raise ValueError("Require a distinct local preparation script")
    return dict(schema_version=1, case=case, data=table.relative_to(study).as_posix(),
                receipts=receipts, transforms=transforms, sha256=hashes)


def register(study, case, data, *, receipts, transforms, prior=None):
    """Called by the coordinator, before challenge.prepare. A later supplement needs earlier file hashes."""
    study = Path(study).resolve(strict=True)
    path = manifest(study, case)
    if path.exists():
        raise ValueError("Never replace a recorded input chain")
    row = _inventory(study, case, data, receipts, transforms)
    if ((study / "workflow/challenges" / case / "seal.json").exists()
            or (study / "workflow/dry" / case / "current.json").exists()):
        if not prior or any(prior.get(k) != v for k, v in row["sha256"].items()):
            raise ValueError("A retrospective source check needs all previously recorded fingerprints")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(row, stream, ensure_ascii=False, indent=2)
    return core.digest(path)


def verify(study, case, data, *, sealed=None):
    """Return a small status only. Never send receipts, local paths or subject data to another service."""
    path = manifest(study, case)
    # An unsealed or later supplemental registration is still pinned once finish observed it.
    expected = sealed
    if expected is None:
        prior = study / "workflow/finish/current.json"
        if prior.resolve() != prior:
            raise ValueError("Redirected source registration")
        if prior.is_file():
            expected = core.json_read(prior).get("seals", {}).get("provenance/" + case)
    if not path.exists() and expected is None:
        return dict(status="not_registered", authenticity="UNVERIFIED")
    if not path.is_file():
        raise ValueError("Missing registered source chain")
    fingerprint = core.digest(path)
    if expected is not None and expected != fingerprint:
        raise ValueError("Changed registered source chain")
    record = core.json_read(path)
    if not isinstance(record, dict) or not {"receipts", "transforms"} <= record.keys():
        raise ValueError("Incomplete registered source chain")
    current = _inventory(study, case, data, record["receipts"], record["transforms"])
    if current != record or core.digest(path) != fingerprint:
        raise ValueError("Changed source, dictionary, preparation code or analysis table")
    return dict(status="bytes_match", registration="at_seal" if sealed else "supplemental",
                sha256=fingerprint, receipts=len(record["receipts"]), authenticity="UNVERIFIED")
