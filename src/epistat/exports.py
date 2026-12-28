"""Reviewed local document exports with source bindings and explicit visual acceptance.

The project interpreter validates provenance. Authoring is delegated only to the
Codex document runtime; rendering never counts as a visual review.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
from typing import Any
import uuid

from . import core, isolation
from .contracts import bind_source, merge_source, source_identifiers, source_state, usable_identifiers

TOKEN = re.compile(r"\{\{(number|cite):([^{}]+)\}\}")
FORMATS = {"docx", "ris", "pptx", "all"}


def content_sha256(manifest: dict[str, Any]) -> str:
    """Fingerprint the entire reviewed content, excluding its review attestation."""
    content = {k: v for k, v in manifest.items() if k != "review"}
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _local(study, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or "\\" in relative:
        raise ValueError("Export paths must be nonempty study-relative forward-slash paths")
    target = (Path(study) / relative).resolve()
    if not target.is_relative_to(Path(study).resolve()):
        raise ValueError("Export input escapes the study")
    if (target.relative_to(Path(study).resolve()).as_posix() != relative
            or relative.split("/")[0].casefold() in ("runs", "data") and relative.split("/")[0] not in ("runs", "data")
            or ":" in relative):
        raise ValueError("Noncanonical export input path")
    if not target.is_file() or target.stat().st_nlink != 1:
        raise ValueError(f"Export input is missing or ambiguously linked: {relative}")
    return target


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)


def _record_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, dict) and isinstance(value.get("records"), list):
        return value["records"]
    raise ValueError("Bibliography must be a record array or an object with records")


def _bibliography(study, manifest, inputs, *, constraints=None):
    name = manifest.get("bibliography", "literature/combined_records.json")
    path = _local(study, name)
    if name not in inputs:
        raise ValueError("Bibliography must be included in the reviewed inputs")
    records = _record_list(core.json_read(path))
    sources, identities, aliases = {}, {}, {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Bibliography records must be objects")
        source_id = record.get("source_id")
        if not isinstance(source_id, str) or not source_id or not isinstance(record.get("title"), str) or not record["title"]:
            raise ValueError("Every bibliography record needs a source_id and title")
        if not isinstance(record.get("authors", []), list) or any(not isinstance(a, str) for a in record.get("authors", [])):
            raise ValueError("Bibliographic authors must be a string list")
        if not isinstance(record.get("aliases", []), list) or any(not isinstance(a, str) for a in record.get("aliases", [])):
            raise ValueError("Bibliographic aliases must be a string list")
        # A shared opaque nickname alone cannot merge two rows. Typed IDs
        # use the same conflict and placeholder rules as the current registry.
        ids = usable_identifiers(source_identifiers(record))
        canonical = bind_source(identities, {"source_id": source_id, **ids})
        if source_id in sources and sources[source_id] != record:
            raise ValueError(f"Conflicting bibliography source ID: {source_id}")
        if canonical in sources:
            existing = sources[canonical]
            normalize_title = lambda value: " ".join(re.sub(r"[^\w\s]", "", value.casefold()).split())
            if normalize_title(existing["title"]) != normalize_title(record["title"]):
                raise ValueError(f"Conflicting titles for one DOI/PMID: {source_id}")
            # Preserve the first record and alias: no review-state transfer or invented metadata.
            alerts = merge_source(existing, record).get("publication_alerts")
            if alerts:
                sources[canonical] = {**existing, "publication_alerts": alerts}
        else:
            sources[canonical] = record
        for alias in [source_id, *record.get("aliases", [])]:
            if alias in aliases and aliases[alias] != canonical:
                raise ValueError(f"Ambiguous bibliography alias: {alias}")
            aliases[alias] = canonical
    if constraints is not None:
        # Retain identifiers supplied only by secondary rows without lending
        # their review, text, or metadata to the retained bibliographic entry.
        constraints.extend(records)
    return sources, aliases


def _number(study, binding, inputs):
    name = binding.get("path")
    path = _local(study, name)
    if name not in inputs:
        raise ValueError(f"Numeric result is absent from reviewed inputs: {name}")
    if name.casefold().startswith("data/raw/"):
        raise ValueError("Raw participant files cannot be numeric export inputs")
    if name.startswith("runs/"):
        run_id = name.split("/")[1]
        run_manifest_path = f"runs/{run_id}/manifest.json"
        if run_manifest_path not in inputs:
            raise ValueError("Numeric run manifest must be included in reviewed inputs")
        run_manifest = core.json_read(_local(study, run_manifest_path))
        if run_manifest.get("run_id", run_id) != run_id:
            raise ValueError("Numeric source manifest run ID mismatch")
        if run_manifest.get("status") != "complete":
            raise ValueError(f"Numeric run is not complete: {run_id}")
        declared_run = binding.get("run_id", run_id)
        if declared_run != run_id:
            raise ValueError("Numeric run ID does not match the result path")
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        selector = binding.get("selector", {})
        if not isinstance(selector, dict):
            raise ValueError("CSV numeric selector must be an object")
        if "where" in selector:
            selector = selector["where"]
        if not isinstance(selector, dict):
            raise ValueError("CSV where selector must be an object")
        if "column" in selector:
            selector = {selector["column"]: selector.get("equals")}
        if not selector:
            raise ValueError("A CSV numeric binding needs an explicit row selector")
        matches = [row for row in rows if all(row.get(k) == str(v) for k, v in selector.items())]
        if len(matches) != 1:
            raise ValueError(f"Numeric selector must match exactly one row: {binding.get('id')}")
        if binding.get("field") not in matches[0]:
            raise ValueError("Numeric CSV field is missing")
        value = float(matches[0][binding["field"]])
    elif path.suffix.lower() == ".json":
        value = core.json_read(path)
        pointer = binding.get("pointer")
        if not isinstance(pointer, str) or not pointer.startswith("/"):
            raise ValueError("A JSON numeric binding needs an RFC 6901 pointer")
        try:
            for key in pointer[1:].split("/"):
                key = key.replace("~1", "/").replace("~0", "~")
                value = value[int(key)] if isinstance(value, list) else value[key]
            if isinstance(value, bool):
                raise TypeError("Boolean is not a numeric result")
            value = float(value)
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise ValueError(f"Invalid numeric JSON pointer: {binding.get('id')}") from exc
    else:
        raise ValueError("Numeric bindings support CSV and JSON results")
    expected = binding.get("expected")
    if isinstance(expected, bool) or not isinstance(expected, (int, float)) or not math.isfinite(expected):
        raise ValueError("A numeric binding requires a finite reviewed expected value")
    tolerance = binding.get("tolerance", 1e-12)
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or not 0 <= tolerance <= 1e-6:
        raise ValueError("Numeric tolerance must be between zero and 1e-6")
    if not math.isfinite(value) or not math.isclose(value, expected, rel_tol=tolerance, abs_tol=tolerance):
        raise ValueError(f"Reviewed number differs from source result: {binding.get('id')}")
    scale = binding.get("scale", 1)
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not math.isfinite(scale):
        raise ValueError("Numeric display scale must be finite")
    spec = binding.get("format", ".3f")
    if not isinstance(spec, str) or not re.fullmatch(r"(?:,[.]\d{1,2}f|[.]\d{1,8}[fge%])", spec):
        raise ValueError("Use a decimal numeric display format such as .3f or .1%")
    displayed = format(value * scale, spec)
    return {**binding, "value": value, "displayed": displayed, "sha256": inputs[name]}


def _derive(operation, values):
    """Closed set of arithmetic operations on the observed, unformatted parent fields."""
    if operation == "copy" and len(values) == 1:
        return values[0]
    if operation == "difference" and len(values) == 2:
        return values[0] - values[1]
    if operation == "ratio" and len(values) == 2 and values[1]:
        return values[0] / values[1]
    if operation in ("sum", "mean") and values:
        total = math.fsum(values)
        return total if operation == "sum" else total / len(values)
    raise ValueError("Unknown or invalid formal derivation operation")


def _verify_table(path, expected):
    import io
    import pandas as pd
    # Apply identical CSV decoding to the regenerated table (including diagnostic text).
    regenerated = pd.read_csv(io.StringIO(expected.to_csv(index=False)), low_memory=False)
    try:
        pd.testing.assert_frame_equal(pd.read_csv(path, low_memory=False), regenerated,
                                      check_exact=False, rtol=1e-12, atol=1e-14)
    except AssertionError as exc:
        raise ValueError(f"Report differs from recomputed checkpoints: {path.name}") from exc


def _formal_text(content):
    """Validate rendered content before token replacement. Asset paths and IDs are metadata."""
    from .writing_render import check_unbound_digits
    if isinstance(content, list):
        for value in content:
            _formal_text(value)
    elif isinstance(content, dict):
        for key, value in content.items():
            if key not in ("path", "citations"):
                _formal_text(value)
    elif (type(content) in (float, int)
          or isinstance(content, str) and check_unbound_digits(content.encode("utf-8"))):
        raise ValueError("Unbound numeric literal or altered numeric token in formal content")


def _formal_sources(study, config, approval, inputs, numbers):
    """Only values bound to a verified run or an explicitly reviewed derivation."""
    from . import paired, reporting
    from .simulation_contract import verify_implementation
    verified = {}

    def direct(item):
        path = item["path"]
        if not path.startswith("runs/"):
            raise ValueError("Formal source requires a direct run binding")
        run_id = path.split("/")[1]
        run = study / "runs" / run_id
        if run_id not in verified:
            meta = core.json_read(_local(study, f"runs/{run_id}/manifest.json"))
            sig = meta.get("signature", {})
            if sig.get("profile") != "formal":
                raise ValueError("Formal report cannot present demonstration runs as formal evidence")
            if (not approval or not approval.get("review_id") or meta.get("run_id") != run_id
                    or sig.get("kind") != "simulate" or sig.get("config") != config
                    or sig.get("code_sha256") != approval.get("code_sha256")
                    or sig.get("inputs", {}).get("formal_review_id") != approval["review_id"]
                    or sig["inputs"].get("formal_review") != approval):
                raise ValueError("Formal source differs from approved plan or run identity")
            verify_implementation(study, config)
            core.verify_formal_job(run, meta)
            core.verify_execution(run, meta, required=True)
            frame = reporting.flatten_checkpoints(run)
            _verify_table(run / "report/replicate_results.csv", frame)
            _verify_table(run / "report/simulation_summary.csv", reporting.summarize(frame))
            report = core.json_read(_local(study, f"runs/{run_id}/report/artifact_manifest.json"))
            original = {f.relative_to(run).as_posix(): core.digest(f) for f in core.report_input_files(run, "simulate")}
            if (report.get("source_run") != run_id or report.get("source_inputs_sha256") != original
                    or core.json_read(run / "config_snapshot.json") != config):
                raise ValueError("Formal report is stale or missing source fingerprints")
            verified[run_id] = {k: v for k, v in original.items() if k.startswith("checkpoints/")}
            for name in ("replicate_results.csv", "simulation_summary.csv"):
                verified[run_id]["report/" + name] = report["files"][name]
        rel = path.split("/", 2)[2]
        hashes = verified[run_id]
        if rel not in hashes and rel.startswith("report/") and Path(rel).name in {
                "paired_replicates.csv", "paired_summary.csv"}:
            receipt = core.json_read(_local(study, path.rsplit("/", 1)[0] + "/paired_manifest.json"))
            if (not receipt.get("source_sha256")
                    or receipt["source_sha256"] != hashes.get("report/replicate_results.csv")
                    or core.digest(run / "report/replicate_results.csv") != receipt["source_sha256"]):
                raise ValueError("Paired results do not match the source run")
            import pandas as pd
            folder = rel.rsplit("/", 1)[0]
            missingness = config["missingness"]
            scenarios = [f"{m}_{round(rate * 100):02d}" for m in missingness["mechanisms"]
                         for rate in missingness["rates"]]
            repeats = config["profiles"]["formal"]["repetitions"]
            if (receipt.get("expected_repetitions") != repeats or receipt.get("expected_scenarios") != scenarios
                    or receipt.get("first_method") not in core.METHODS or receipt.get("second_method") not in core.METHODS):
                raise ValueError("Paired denominator or methods differ from the approved configuration")
            summaries, replicates = paired.compare_replicates(
                pd.read_csv(run / "report/replicate_results.csv"), receipt["first_method"], receipt["second_method"],
                repeats, scenarios)
            for name, table in (("paired_summary.csv", summaries), ("paired_replicates.csv", replicates)):
                target = _local(study, f"runs/{run_id}/{folder}/{name}")
                if core.digest(target) != receipt["files"][name]:
                    raise ValueError("Paired output hash changed")
                _verify_table(target, table)
                hashes[folder + "/" + name] = receipt["files"][name]
        if hashes.get(rel) != inputs[path]:
            raise ValueError("Formal source outside the recorded run or changed")
        return run_id

    for item in numbers:
        if item.get("scale", 1) != 1:
            raise ValueError("Formal display requires native units or a percentage format")
        if item["path"].startswith("runs/"):
            direct(item)
            continue
        parents = item.get("derived_from")
        if (not isinstance(parents, list) or not parents or not isinstance(item.get("derivation"), str)
                or not item["derivation"].strip()):
            raise ValueError("Formal derived number needs a documented derivation and reviewed run fields")
        values = []
        for parent in parents:
            if not isinstance(parent, dict):
                raise ValueError("Invalid parent binding")
            bound = _number(study, parent, inputs)
            if direct(bound) != item.get("run_id"):
                raise ValueError("Formal derivation is not bound to its declared run")
            values.append(bound["value"])
        calculated = _derive(item.get("operation"), values)
        if not math.isclose(calculated, item["value"], abs_tol=1e-14, rel_tol=1e-12):
            raise ValueError("Formal derived number does not reproduce from parent fields")


PPT_EFFECTS_TEMPLATES = {"academic0", "nav1", "nav2", "nav3", "nav4", "nav5", "nav6"}


def _reviewer_name(review):
    value = review.get("reviewer") if isinstance(review, dict) else None
    return value.strip().lower() if isinstance(value, str) else ""


def validate_manifest(study, manifest, output_format="all", *, ppt_template=None, ppt_palette=None):
    """Resolve reviewed tokens and validate sources; performs no writes."""
    study = Path(study).resolve()
    _validate_header(study, manifest, output_format)
    review = manifest.get("review", {})
    # Task reviews use decision=accept; standalone manifests historically use
    # status=accepted. Both describe the same attestation. Contradictory fields
    # must never let an unaccepted review through. Self-signed/generator-signed
    # reviews are explicitly rejected.
    reviewer_str = _reviewer_name(review)
    self_signed = (
        isinstance(review, dict)
        and (
            review.get("self_signed") is True
            or review.get("generated_by_author") is True
            or reviewer_str.startswith(("auto", "generator", "self"))
        )
    )
    if self_signed:
        raise ValueError("Self-signed or generator-authored review attestations are forbidden")
    review_accepted = isinstance(review, dict) and (
        (review.get("status") == "accepted" and review.get("decision", "accept") == "accept")
        or ("status" not in review and review.get("decision") == "accept"))
    if (not review_accepted or not reviewer_str
            or review.get("context") != "independent" or review.get("content_sha256") != content_sha256(manifest)):
        raise ValueError("Export requires an independent content review matching its SHA-256")
    return _resolve_content(study, manifest, output_format, ppt_template=ppt_template, ppt_palette=ppt_palette)


def _validate_header(study, manifest, output_format):
    if not isinstance(manifest, dict):
        raise ValueError("Export manifest must be an object")
    if output_format not in FORMATS:
        raise ValueError("Unknown export format")
    if manifest.get("schema_version") != 1 or manifest.get("study_id") != study.name:
        raise ValueError("Export manifest schema or study_id mismatch")
    if manifest.get("evidence_class") not in {"DEMONSTRATION", "FORMAL"}:
        raise ValueError("Export must declare DEMONSTRATION or FORMAL evidence")


def preview_manuscript(study, manifest):
    """Read a new, unsigned candidate. This never authorizes an export or carries forward a review."""
    study = Path(study).resolve()
    _validate_header(study, manifest, "docx")
    if "review" in manifest:
        raise ValueError("Expected an unsigned manuscript candidate for the selected study")
    return _resolve_content(study, manifest, "docx")


def _cited_original(study, record, binding, inputs):
    """Check the actual cited input, independently of the bibliography's own checksum."""
    name = binding.get("path")
    if not name or inputs[name] != record.get("fulltext_sha256"):
        return False
    path = _local(study, name)
    if path.suffix.lower() == ".xml":
        from .evidence import verify_fulltext
        try:
            return verify_fulltext(record, path.read_bytes(), name) == inputs[name]
        except ValueError:
            return False
    if path.suffix.lower() in (".pdf", ".docx"):
        from .documents import attachment_snapshot
        _, _, problems, bindings = attachment_snapshot(study)
        ids = usable_identifiers(source_identifiers(record))
        return not problems and any(item["source_id"] in (record["source_id"], *record.get("aliases", []))
                                    and ids.items() & item["source_identity"].items()
                                    and all(ids.get(k, v) == v for k, v in item["source_identity"].items())
                                    and item["original_sha256"] == inputs[name] for item in bindings)
    return False


def _resolve_content(study, manifest, output_format, *, ppt_template=None, ppt_palette=None):
    """Common read-only binding checks, including the formal gate. Only validate_manifest checks approval."""
    review = manifest.get("review", {})
    if not isinstance(manifest.get("title"), str) or not manifest["title"].strip():
        raise ValueError("Export title is required")
    inputs = {}
    if not isinstance(manifest.get("inputs"), list):
        raise ValueError("Export inputs must be a list")
    for item in manifest.get("inputs", []):
        if not isinstance(item, dict):
            raise ValueError("Export input bindings must be objects")
        name = item.get("path")
        if name in inputs:
            raise ValueError("Duplicate export input path")
        path = _local(study, name)
        fingerprint = item.get("sha256")
        if fingerprint != core.digest(path):
            raise ValueError(f"Export input SHA-256 changed: {name}")
        inputs[name] = fingerprint
    constraints = []
    sources, aliases = _bibliography(study, manifest, inputs, constraints=constraints)
    declared = manifest.get("citations", [])
    if not isinstance(declared, list) or any(not isinstance(s, str) for s in declared) or len(set(declared)) != len(declared):
        raise ValueError("Citations must be a unique ordered source-ID list")
    for source in declared:
        if source not in aliases:
            raise ValueError(f"Unknown citation source: {source}")
    if len({aliases[s] for s in declared}) != len(declared):
        raise ValueError("Citations repeat the same DOI/PMID through aliases")
    numbers = {}
    if not isinstance(manifest.get("numbers", []), list):
        raise ValueError("Numeric bindings must be a list")
    for binding in manifest.get("numbers", []):
        if not isinstance(binding, dict):
            raise ValueError("Numeric bindings must be objects")
        identifier = binding.get("id")
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", identifier) or identifier in numbers:
            raise ValueError("Numeric bindings need unique ASCII IDs")
        numbers[identifier] = _number(study, binding, inputs)
    document = manifest.get("document", {})
    if not isinstance(document, dict) or not isinstance(document.get("sections"), list) or not document["sections"]:
        raise ValueError("Document needs at least one section")
    slides = manifest.get("slides", [])
    if not isinstance(slides, list) or any(not isinstance(slide, dict) for slide in slides):
        raise ValueError("Slides must be a list of slide objects")
    pres_cfg = dict(manifest.get("presentation") or {})
    if ppt_template and ppt_template != "standard":
        pres_cfg["engine"] = "ppt-effects"
        pres_cfg["template"] = ppt_template
    if ppt_palette:
        pres_cfg["palette"] = ppt_palette
    use_ppt_effects = pres_cfg.get("engine") == "ppt-effects"
    if use_ppt_effects:
        tpl_name = pres_cfg.get("template", "academic0")
        if tpl_name not in PPT_EFFECTS_TEMPLATES:
            raise ValueError(f"Unknown ppt-effects template: {tpl_name}")
        pres_cfg["template"] = tpl_name
        pres_cfg.setdefault("palette", "academic-blue")
        max_slides = 20 if tpl_name == "academic0" else 16
        if output_format in {"pptx", "all"} and not (1 <= len(slides) <= max_slides):
            raise ValueError(f"ppt-effects template '{tpl_name}' requires between 1 and {max_slides} slides")
    elif output_format in {"pptx", "all"} and len(slides) != 8:
        raise ValueError("The research presentation requires exactly eight slides")
    from .writing_render import numeric_modifier
    used_citations, used_numbers = [], set()

    def resolve(value):
        if isinstance(value, str):
            def replacement(match):
                kind, identifier = match.groups()
                if kind == "number":
                    if identifier not in numbers:
                        raise ValueError(f"Unbound numeric token: {identifier}")
                    if numeric_modifier(value, match):
                        raise ValueError("Modified or joined numeric binding")
                    used_numbers.add(identifier)
                    return numbers[identifier]["displayed"]
                if identifier not in declared:
                    raise ValueError(f"Undeclared citation token: {identifier}")
                if identifier not in used_citations:
                    used_citations.append(identifier)
                return f"[{declared.index(identifier) + 1}]"
            answer = TOKEN.sub(replacement, value)
            if "{{" in answer or "}}" in answer:
                raise ValueError("Unresolved export placeholder")
            return answer
        if isinstance(value, list):
            return [resolve(item) for item in value]
        if isinstance(value, dict):
            return {key: resolve(item) for key, item in value.items()}
        return value

    resolved_document = resolve(document)
    resolved_slides = resolve(slides)
    for original, resolved_slide in zip(slides, resolved_slides):
        tokens = [match.groups() for value in _strings(original) for match in TOKEN.finditer(value)]
        resolved_slide["numeric_binding_ids"] = list(dict.fromkeys(identifier for kind, identifier in tokens if kind == "number"))
        resolved_slide["citation_ids"] = list(dict.fromkeys([*(original.get("citations", [])),
                                                            *(identifier for kind, identifier in tokens if kind == "cite")]))
    for slide in slides:
        if not isinstance(slide.get("title"), str) or not slide["title"].strip():
            raise ValueError("Every slide needs a title")
        for source in slide.get("citations", []):
            if source not in declared:
                raise ValueError(f"Undeclared slide citation: {source}")
            if source not in used_citations:
                used_citations.append(source)
    if used_numbers != set(numbers):
        raise ValueError("Unused numeric binding in export manifest")
    if used_citations != declared:
        raise ValueError("Vancouver citation order must match first appearance and all declared sources must be cited")

    def validate_table(table):
        columns, rows = table.get("columns"), table.get("rows")
        if not isinstance(columns, list) or not columns or not isinstance(rows, list) or not rows:
            raise ValueError("Tables need columns and at least one row")
        if any(not isinstance(row, list) or len(row) != len(columns) for row in rows):
            raise ValueError("Table row width differs from its column count")

    figures = []
    for section in resolved_document["sections"]:
        if not isinstance(section.get("heading"), str):
            raise ValueError("Document sections require a heading")
        for table in section.get("tables", []):
            validate_table(table)
        figures.extend(section.get("figures", []))
    for slide in resolved_slides:
        if slide.get("table"):
            validate_table(slide["table"])
        if slide.get("figure"):
            figures.append(slide["figure"])
    for figure in figures:
        name = figure.get("path")
        if name not in inputs:
            raise ValueError("Figure must be included in reviewed inputs")
        path = _local(study, name)
        if path.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
            raise ValueError("Export figures must be local PNG or JPEG files")
        figure["absolute_path"] = str(path)
    if manifest["evidence_class"] == "FORMAL":
        # Reuse the formal gate; content or task acceptance is never its replacement.
        import yaml
        from .review import validate_formal_review
        config = yaml.safe_load((study / "config/study.yaml").read_text(encoding="utf-8"))
        approval = validate_formal_review(study, config, manifest.get("formal_review_id"))
        _formal_sources(study, config, approval, inputs, numbers.values())
        _formal_text([manifest.get("title"), document, slides])
    # A reviewed bibliography may predate a warning. Reconcile the live study only to veto support,
    # never to import new citations, text, or positive reading decisions into a reviewed document.
    from .workflow import source_registry
    cited_keys = {aliases[s]: s for s in declared}
    evidence = manifest.get("citation_evidence", {})
    if not isinstance(evidence, dict) or any(source not in declared for source in evidence):
        raise ValueError("Citation evidence must map declared source IDs")
    for source, binding in evidence.items():
        if (not isinstance(binding, dict) or binding.get("path") not in inputs
                or not isinstance(binding.get("location"), str) or not binding["location"].strip()
                or not isinstance(binding.get("verification_status", ""), str)):
            raise ValueError("Citation evidence needs a bound input path and an exact location")
    xml_inputs = {row["path"] for row in evidence.values() if Path(row["path"]).suffix.casefold() == ".xml"}
    live, reviews = source_registry(study, initial=[
        {**r, "aliases": [a for a, k in aliases.items() if k == s and a != s]} for s, r in sources.items()],
        constraints=constraints, xml_inputs=xml_inputs)
    locators = {}
    submitted = {}
    for row in constraints:
        for name in (row["source_id"], *row.get("aliases", [])):
            submitted.setdefault(name, []).append(row)
    for canonical, record in sources.items():
        citation = cited_keys.get(canonical)
        binding = evidence.get(citation, {})
        current = live[canonical]
        alerts = current.get("publication_alerts", [])
        if review and citation and set(alerts) - set(record.get("publication_alerts", [])):
            raise ValueError(f"New publication alert for {canonical}. Refresh and independently review the bibliography.")
        # Only the frozen evidence can qualify a reading. The current registry
        # may veto it, never supply a missing identifier to a signed book.
        original = bool(record.get("fulltext_sha256")) and _cited_original(study, record, binding, inputs)
        frozen = source_state(record, fetched=original)
        active = source_state(current, reviews.get(canonical), fetched=original)
        readings = [frozen, active]
        for cited_row in submitted.get(citation, []):
            if cited_row is not record:
                matched = original and _cited_original(study, cited_row, binding, inputs)
                readings.append(source_state(cited_row, fetched=matched))
        supported = all(r.claim_supported and r.source_location == binding.get("location") for r in readings)
        read = all(r.fulltext_read for r in readings)
        # Both slide renderers read this one resolved field. Never use free-text scope as a verdict.
        if citation:
            declared_status = binding.get("verification_status", "")
            status = ("claim_supported" if supported else "fulltext_read" if read else
                      "fulltext_fetched" if original else "metadata_only")
            if review and declared_status.strip().casefold() == "claim_supported" and not supported:
                raise ValueError(f"Unverified citation support for {citation}")
            locators[citation] = {
                "path": binding.get("path", manifest.get("bibliography", "literature/combined_records.json")),
                "location": binding.get("location", "source_id=" + citation + " metadata record"),
                "verification_status": status, "declared_verification_status": declared_status}
        # With no citation_evidence the export can carry metadata only, even for a reviewed paper.
        if review and binding and ((record.get("claim_supported") is True and not supported)
                                   or (record.get("fulltext_read") is True and not read)):
            raise ValueError(f"Recheck reading and citation support for {canonical} against the current original and review.")
        sources[canonical] = {**record, "publication_alerts": alerts, "fulltext_fetched": original,
                              "fulltext_read": read, "claim_supported": supported,
                              "metadata_verified": frozen.metadata_verified and active.metadata_verified}
    cited = [sources[aliases[source]] for source in declared]
    result_payload = {"schema_version": 1, "study_id": study.name, "title": manifest["title"],
                      "evidence_class": manifest["evidence_class"], "content_sha256": content_sha256(manifest),
                      "inputs": inputs, "numbers": list(numbers.values()), "document": resolved_document,
                      "slides": resolved_slides, "cited_records": cited, "full_records": list(sources.values()),
                      "citation_mapping": [{"number": i + 1, "source_id": source,
                                            "canonical_source_id": aliases[source],
                                            "source_evidence": locators[source],
                                            "fulltext_fetched": sources[aliases[source]]["fulltext_fetched"],
                                            "metadata_verified": sources[aliases[source]]["metadata_verified"],
                                            "publication_alerts": sources[aliases[source]].get("publication_alerts", []),
                                            "fulltext_read": sources[aliases[source]]["fulltext_read"],
                                            "claim_supported": sources[aliases[source]]["claim_supported"]}
                                           for i, source in enumerate(declared)], "review": review}
    if pres_cfg:
        result_payload["presentation"] = pres_cfg
    return result_payload


def ris_text(records):
    lines = []
    def clean(value):
        return " ".join(str(value or "").split())
    for record in records:
        lines.extend(["TY  - JOUR", "ID  - " + clean(record["source_id"]), "TI  - " + clean(record["title"])])
        lines.extend("AU  - " + clean(author) for author in record.get("authors", []))
        fields = {"JO": "journal", "PY": "year", "VL": "volume", "IS": "issue", "SP": "pages",
                  "DO": "doi", "UR": "url", "AN": "pmid"}
        for tag, name in fields.items():
            if record.get(name) is not None and record.get(name) != "":
                lines.append(tag + "  - " + clean(record[name]))
        lines.extend(["ER  - ", ""])
    return "\n".join(lines) + "\n"


def vancouver(record):
    authors = list(record.get("authors", []))
    def initials(author):
        if "," not in author:
            return author
        surname, given = author.split(",", 1)
        letters = "".join(part[0].upper() for part in re.split(r"[\s-]+", given.strip()) if part and part[0].isalpha())
        return surname.strip() + (" " + letters if letters else "")
    authors = [initials(author) for author in authors]
    prefix = ", ".join(authors[:6]) + (", et al" if len(authors) > 6 else "")
    parts = [prefix, record["title"], record.get("journal", "")]
    journal_date = str(record.get("year") or "")
    if record.get("volume"):
        journal_date += ";" + str(record["volume"])
    if record.get("issue"):
        journal_date += "(" + str(record["issue"]) + ")"
    if record.get("pages"):
        journal_date += ":" + str(record["pages"])
    if journal_date:
        parts.append(journal_date)
    if record.get("doi"):
        parts.append("doi:" + str(record["doi"]))
    elif record.get("url"):
        parts.append(str(record["url"]))
    return ". ".join(str(part).rstrip(".") for part in parts if part) + "."


def _resolve_runtime_paths(runtime):
    """Auto-resolve Codex versioned plugin paths if the cache rotated to a newer bundle."""
    resolved = dict(runtime)
    rdoc = resolved.get("render_docx")
    if (rdoc and not Path(rdoc).is_file() and len(Path(rdoc).parents) >= 4
            and Path(rdoc).parts[-3:] == ("skills", "documents", "render_docx.py")):
        doc_root = Path(rdoc).parents[3]
        if doc_root.is_dir():
            candidates = sorted(
                (p for p in doc_root.glob("*/skills/documents/render_docx.py")
                 if re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", p.parents[2].name)),
                key=lambda p: tuple(int(x) for x in p.parents[2].name.split("."))
            )
            if candidates:
                newest = candidates[-1]
                ver = newest.parents[2].name
                resolved["render_docx"] = str(newest)
                resolved["bundle_version"] = ver
                pres = doc_root.parent / "presentations" / ver / "skills/presentations"
                if pres.is_dir():
                    resolved["presentation_skill"] = str(pres)
    return resolved


_PROGRAMS = {"python", "node", "render_docx", "soffice"}
_SKILL_DIRS = {"presentation_skill", "ppt_effects_root", "ppt_master_root", "open_kimi_ppt_root"}
_TOOL_DIRS = {"node_modules", "poppler_bin", "doc_pydeps"} | _SKILL_DIRS


def _checked_runtime(root, runtime, *, allow_missing=False):
    if not isinstance(runtime, dict):
        raise ValueError("A document runtime must be a mapping")
    result = dict(runtime)
    for name in _PROGRAMS | _TOOL_DIRS:
        if value := result.get(name):
            result[name] = str(isolation.require_tool_path(
                value, root, directory=name in _TOOL_DIRS, missing=allow_missing, bundled=name in _SKILL_DIRS))
    version = result.get("bundle_version")
    if version is not None and (not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", version)):
        raise ValueError("Invalid document bundle version")
    return result


def _runtime(root, runtime=None):
    if runtime is None:
        config = Path(root).absolute() / "config/tool_runtime.json"
        if config.resolve() != config or not config.is_file() or config.stat().st_nlink != 1:
            raise ValueError("Missing or redirected document environment configuration")
        runtime = core.json_read(config)
    # Reject a source under a study even if the cache fallback would point elsewhere.
    before = _checked_runtime(root, runtime, allow_missing=True)
    actual = _checked_runtime(root, _resolve_runtime_paths(before))
    for key in ("python", "node", "node_modules", "render_docx"):
        if not actual.get(key):
            raise ValueError(f"Native document runtime capability is missing: {key}")
    return actual


def _fixed_worker(root, name):
    path = Path(root).absolute() / "scripts" / name
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("Missing or redirected export program")
    return path


def _presentation_tools(root, runtime):
    selected = runtime.get("presentation_skill")
    if not selected:
        doc = Path(runtime["render_docx"])
        if len(doc.parents) < 5 or not runtime.get("bundle_version"):
            raise ValueError("No presentation tools in the selected document bundle")
        selected = doc.parents[4] / "presentations" / runtime["bundle_version"] / "skills/presentations"
    skill = isolation.require_tool_path(selected, root, directory=True, bundled=True)
    isolation.require_tool_path(skill / "container_tools/artifact_tool_utils.mjs", root, bundled=True)
    package = Path(runtime["node_modules"]) / "@oai/artifact-tool"
    isolation.require_tool_path(package, root, directory=True)
    isolation.require_tool_path(package / "package.json", root)
    return skill


def export_capabilities(root=None):
    root = Path(root or core.ROOT)
    config = root / "config/tool_runtime.json"
    if not config.is_file():
        return {"status": "missing", "issues": ["config/tool_runtime.json is missing"]}
    try:
        value = _runtime(root)
        checks = {key: bool(value.get(key) and Path(value[key]).exists())
                  for key in ("python", "node", "node_modules", "render_docx", "soffice", "poppler_bin")}
        ppt_fx = (root / ".agents/skills/ppt-effects/SKILL.md").is_file()
        return {"status": "available" if all(checks.values()) else "incomplete", "checks": checks,
                "ppt_effects_available": ppt_fx,
                "bundle_version": value.get("bundle_version"),
                "issues": [key + " is missing" for key, valid in checks.items() if not valid]}
    except (OSError, ValueError) as exc:
        return {"status": "error", "issues": [str(exc)]}


def _run(command, cwd, env=None, timeout=600):
    # Do not import code from the study working directory or client-provided startup hooks.
    drop = {"PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE", "NODE_OPTIONS", "NODE_PATH"}
    env = {k: v for k, v in (env or os.environ).items() if k.upper() not in drop}
    env.update(PYTHONNOUSERSITE="1", PYTHONSAFEPATH="1", PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run([str(part) for part in command], cwd=cwd, env=env,
                            text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {result.stdout[-5000:]}\n{result.stderr[-5000:]}")
    return {"returncode": result.returncode, "stdout": result.stdout[-5000:], "stderr": result.stderr[-5000:]}


def _marker(runtime, skill_dir, output_format):
    marker_script = Path(skill_dir) / "container_tools/mark_artifact_operation_started.mjs"
    if not marker_script.is_file():
        return {"returncode": 0, "status": "not_required_in_runtime_bundle", "bundle_version": runtime.get("bundle_version")}
    isolation.require_tool_path(marker_script, core.ROOT, bundled=True)
    return _run([runtime["node"], marker_script,
                 "--operation-kind", "create", "--expected-output-count", "1", "--output-format", output_format], skill_dir)


def export_study(study, input_manifest, output_format="all", runtime=None, *, ppt_template=None, ppt_palette=None):
    study = isolation.require_study(study)
    isolation.check_io(core.ROOT, study, input_manifest, output=study / "exports")
    input_path = Path(input_manifest).resolve()
    manifest = core.json_read(input_path)
    resolved = validate_manifest(study, manifest, output_format, ppt_template=ppt_template, ppt_palette=ppt_palette)
    root = core.ROOT
    runtime = _runtime(root, runtime) if output_format != "ris" else runtime
    export_id = core.now().replace(":", "").replace("+", "_") + "-" + uuid.uuid4().hex[:8]
    folder = study / "exports" / export_id
    build, output, qa = folder / "build", folder / "output", folder / "qa"
    for path in (build, output, qa):
        path.mkdir(parents=True, exist_ok=False)
    _write(folder / "input_manifest.json", manifest)
    resolved["references"] = [{"number": i + 1, "text": vancouver(record)}
                               for i, record in enumerate(resolved["cited_records"])]
    _write(build / "resolved_content.json", resolved)
    builders = ["src/epistat/exports.py", "scripts/export_documents.py", "scripts/export_slides.mjs"]
    if (root / "scripts/export_ppt_effects.py").is_file():
        builders.append("scripts/export_ppt_effects.py")
    receipt = {"schema_version": 1, "export_id": export_id, "study_id": study.name,
               "status": "generated_unverified", "created_at": core.now(), "format": output_format,
               "evidence_class": resolved["evidence_class"], "content_sha256": resolved["content_sha256"],
               "input_manifest_sha256": core.digest(input_path), "inputs": resolved["inputs"],
               "numbers": resolved["numbers"], "citation_mapping": resolved["citation_mapping"],
               "content_review": resolved["review"], "outputs": {}, "pages": {}, "checks": {}, "issues": [],
               "runtime_bundle_version": (runtime or {}).get("bundle_version")}
    if resolved.get("presentation"):
        receipt["presentation"] = resolved["presentation"]
    receipt["builder_sha256"] = {name: core.digest(root / name) for name in builders}
    receipt["stored_manifest_sha256"] = core.digest(folder / "input_manifest.json")
    if (root / "config/tool_runtime.json").is_file():
        receipt["runtime_config_sha256"] = core.digest(root / "config/tool_runtime.json")
    _write(folder / "export_record.json", receipt)
    selected = {"docx", "pptx", "ris"} if output_format == "all" else {output_format}
    # RIS libraries always accompany manuscript/presentation exports.
    for filename, records in (("cited_references.ris", resolved["cited_records"]),
                              ("study_references.ris", resolved["full_records"])):
        target = output / filename
        target.write_text(ris_text(records), encoding="utf-8")
        receipt["outputs"][target.relative_to(folder).as_posix()] = core.digest(target)
    if "docx" in selected:
        try:
            doc_skill = Path(runtime["render_docx"]).parent
            receipt["checks"]["docx_marker"] = _marker(runtime, doc_skill, "docx")
            target = output / "research_report.docx"
            receipt["checks"]["docx_authoring"] = _run(
                [runtime["python"], _fixed_worker(root, "export_documents.py"), build / "resolved_content.json", target], build)
            receipt["outputs"][target.relative_to(folder).as_posix()] = core.digest(target)
            if not runtime.get("soffice") or not Path(runtime["soffice"]).is_file():
                raise RuntimeError("Project-local LibreOffice renderer is unavailable")
            render_env = os.environ.copy()
            bins = [str(Path(runtime["soffice"]).parent)]
            if runtime.get("poppler_bin"):
                bins.append(str(runtime["poppler_bin"]))
            render_env["PATH"] = os.pathsep.join(bins + [render_env.get("PATH", "")])
            render_env["PYTHONIOENCODING"] = "utf-8"
            receipt["checks"]["docx_render"] = _run(
                [runtime["python"], runtime["render_docx"], target, "--output_dir", qa / "docx", "--emit_pdf"],
                build, render_env)
            pages = sorted((qa / "docx").glob("page-*.png"))
            if not pages:
                raise RuntimeError("Word rendering produced no page images")
            receipt["pages"]["docx"] = {p.relative_to(folder).as_posix(): core.digest(p) for p in pages}
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            receipt["issues"].append({"format": "docx", "message": str(exc)})
    if "pptx" in selected:
        try:
            target = output / "research_brief.pptx"
            pres_cfg = resolved.get("presentation") or {}
            if pres_cfg.get("engine") == "ppt-effects":
                support = root / ".agents/skills/ppt-effects"
                for relative in ("palette-tools/tools/palette.py", "template-tools/tools/fill_template.py",
                                 "palette-tools/tools/recolor.py", "tools/headless_render.py"):
                    isolation.require_tool_path(support / relative, root, bundled=True)
                render_env = os.environ.copy()
                render_env["PYTHONIOENCODING"] = "utf-8"
                receipt["checks"]["pptx_authoring"] = _run(
                    [runtime["python"], _fixed_worker(root, "export_ppt_effects.py"),
                     build / "resolved_content.json", target, qa / "pptx"],
                    build, render_env, timeout=900)
                receipt["outputs"][target.relative_to(folder).as_posix()] = core.digest(target)
                pages = sorted((qa / "pptx").glob("slide-*.png"),
                               key=lambda p: int(p.stem.split("-")[-1]))
                if len(pages) != len(resolved["slides"]):
                    raise RuntimeError(f"Presentation rendering produced {len(pages)} slide images; expected {len(resolved['slides'])}")
                receipt["pages"]["pptx"] = {p.relative_to(folder).as_posix(): core.digest(p) for p in pages}
            else:
                candidate = _fixed_worker(root, "export_slides.mjs")
                present_skill = _presentation_tools(root, runtime)
                receipt["checks"]["pptx_marker"] = _marker(runtime, present_skill, "pptx")
                receipt["checks"]["pptx_authoring"] = _run(
                    [runtime["node"], candidate, build / "resolved_content.json", target, qa / "pptx",
                     runtime["node_modules"], present_skill, runtime["python"]], build, timeout=900)
                receipt["outputs"][target.relative_to(folder).as_posix()] = core.digest(target)
                pages = sorted((qa / "pptx").glob("slide-*.png"),
                               key=lambda p: int(p.stem.split("-")[-1]))
                if len(pages) != 8:
                    raise RuntimeError("Presentation rendering did not produce all eight slide images")
                receipt["pages"]["pptx"] = {p.relative_to(folder).as_posix(): core.digest(p) for p in pages}
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            receipt["issues"].append({"format": "pptx", "message": str(exc)})
    # Detect input changes even while authoring. Preserve generated files as unverified evidence.
    for name, fingerprint in resolved["inputs"].items():
        try:
            if core.digest(_local(study, name)) != fingerprint:
                raise ValueError(f"Input changed during export: {name}")
        except (OSError, ValueError) as exc:
            receipt["issues"].append({"format": "all", "message": str(exc)})
    receipt["checks"]["visual_review"] = "pending" if selected & {"docx", "pptx"} else "not_applicable"
    if selected == {"ris"} and not receipt["issues"]:
        receipt["status"] = "accepted"
    _write(folder / "export_record.json", receipt)
    return {**receipt, "path": str(folder)}


def register_visual_review(export_dir, reviewer, pages, *, issues=None, context="independent"):
    """Record actual Codex/human page inspection against hashes, never inferred from render.

    pages is a {relative page path: SHA256} map for every Word/PPT page. This
    function checks the attestation's binding; the caller must actually inspect.
    """
    folder = Path(export_dir).resolve()
    record = core.json_read(folder / "export_record.json")
    if not reviewer or context != "independent":
        raise ValueError("Visual review requires an identified independent reviewer")
    expected = {key: sha for group in record.get("pages", {}).values() for key, sha in group.items()}
    if not expected or pages != expected:
        raise ValueError("Visual review must bind every rendered page and its current SHA-256")
    for name, fingerprint in {**record["outputs"], **expected}.items():
        if core.digest(_local(folder, name)) != fingerprint:
            raise ValueError("Export artifact changed after rendering")
    manifest = core.json_read(folder / "input_manifest.json")
    if content_sha256(manifest) != record["content_sha256"]:
        raise ValueError("Stored export manifest changed after generation")
    declared_inputs = {item["path"]: item["sha256"] for item in manifest["inputs"]}
    if record["inputs"] != declared_inputs:
        raise ValueError("Export record inputs differ from the reviewed manifest")
    study = folder.parents[1]
    for name, fingerprint in record["inputs"].items():
        if core.digest(_local(study, name)) != fingerprint:
            raise ValueError("Study input changed after export")
    requested = {"docx", "pptx"} if record["format"] == "all" else ({record["format"]} & {"docx", "pptx"})
    if set(record["pages"]) != requested:
        raise ValueError("Not all requested artifacts were rendered")
    attestation = {"reviewer": reviewer, "context": context, "reviewed_at": core.now(),
                   "pages": pages, "issues": list(issues or []), "method": "actual_page_image_inspection"}
    record["visual_review"] = attestation
    record["checks"]["visual_review"] = "pass" if not issues else "needs_revision"
    record["status"] = "accepted" if not issues and not record["issues"] else "generated_unverified"
    _write(folder / "visual_review.json", attestation)
    _write(folder / "export_record.json", record)
    return record


def preview_manifest(study, manifest, output_format="all", *, ppt_template=None, ppt_palette=None):
    """Preview export readiness without forging review approval; reports exact missing or stale items."""
    study = Path(study).resolve()
    current_hash = content_sha256(manifest) if isinstance(manifest, dict) else None
    review = manifest.get("review") if isinstance(manifest, dict) else None
    missing_items = []
    review_status = "valid_independent_review"

    if not isinstance(review, dict) or not review:
        review_status = "missing_review"
        missing_items.append("Independent content review attestation is missing (manifest.review).")
    else:
        reviewer_str = _reviewer_name(review)
        if (review.get("self_signed") is True or review.get("generated_by_author") is True
                or reviewer_str.startswith(("auto", "generator", "self"))):
            review_status = "self_signed_rejected"
            missing_items.append("Self-signed or generator-authored review attestation is rejected.")
        elif not reviewer_str or review.get("context") != "independent":
            review_status = "non_independent_review"
            missing_items.append("Review context must be 'independent'.")
        elif not (review.get("status") == "accepted" and review.get("decision", "accept") == "accept") and not (
            "status" not in review and review.get("decision") == "accept"
        ):
            review_status = "unaccepted_review"
            missing_items.append("Independent review decision is not accepted.")
        elif review.get("content_sha256") != current_hash:
            review_status = "stale_review"
            missing_items.append(
                f"Content changed after review: expected content_sha256={current_hash}, "
                f"recorded={review.get('content_sha256')}."
            )

    # Use the same unsigned validation as manuscript preparation, never create a synthetic review.
    binding_errors = []
    resolved_summary = None
    if isinstance(manifest, dict):
        try:
            _validate_header(study, manifest, output_format)
            resolved = _resolve_content(study, manifest, output_format, ppt_template=ppt_template, ppt_palette=ppt_palette)
            resolved_summary = {
                "numbers_count": len(resolved["numbers"]),
                "citations_count": len(resolved["cited_records"]),
                "slides_count": len(resolved["slides"]),
                "inputs_count": len(resolved["inputs"]),
            }
        except ValueError as exc:
            binding_errors.append(str(exc))

    ready_for_export = (review_status == "valid_independent_review" and not binding_errors)
    return {
        "preview_only": True,
        "ready_for_export": ready_for_export,
        "review_status": review_status,
        "current_content_sha256": current_hash,
        "recorded_review_sha256": review.get("content_sha256") if isinstance(review, dict) else None,
        "missing_items": missing_items,
        "binding_errors": binding_errors,
        "resolved_summary": resolved_summary,
    }


def record_independent_review(
    manifest_path: str | Path,
    reviewer: str,
    decision: str = "accept",
    *,
    notes: str = "",
    context: str = "independent",
) -> dict[str, Any]:
    """Attach a separate independent review attestation bound to the manifest's exact content_sha256."""
    reviewer = reviewer.strip() if isinstance(reviewer, str) else ""
    if not reviewer or reviewer.lower().startswith(("auto", "generator", "self")):
        raise ValueError("Independent reviewer identity must be an explicit non-generator reviewer name")
    if context != "independent":
        raise ValueError("Review attestation context must be 'independent'")
    if decision not in {"accept", "revise", "reject"}:
        raise ValueError("Review decision must be 'accept', 'revise', or 'reject'")
    path = Path(manifest_path).resolve()
    manifest = core.json_read(path)
    digest_now = content_sha256(manifest)
    manifest["review"] = {
        "status": "accepted" if decision == "accept" else decision,
        "decision": decision,
        "reviewer": reviewer,
        "context": context,
        "reviewed_at": core.now(),
        "notes": str(notes or ""),
        "content_sha256": digest_now,
    }
    _write(path, manifest)
    return manifest["review"]
