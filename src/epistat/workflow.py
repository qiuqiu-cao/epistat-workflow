"""Local, versioned research handoffs. File integrity is not scientific approval."""
from __future__ import annotations

import csv
import hashlib
from datetime import datetime, timedelta, timezone
import html
import json
import math
from pathlib import Path
import re
from typing import Any

from . import core


def contained(study: str | Path, path: str | Path) -> Path:
    path = Path(path).resolve()
    if not path.is_relative_to(Path(study).resolve()):
        raise ValueError("Artifact path escapes the study")
    return path


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def truth(value):
    return value is True or str(value).lower() == "true"


def _article_path(study, filename):
    from .isolation import evidence_path
    folder = study / "literature"
    path = evidence_path(study, folder / filename)
    if path.parent != folder.resolve() / "fulltext" or path.suffix.lower() != ".xml":
        raise ValueError("Expected a study-local fulltext XML file")
    return path


def source_registry(study, initial=(), *, originals=None, constraints=(), xml_inputs=(), claim_source=None):
    folder = study / "literature"
    # Combine current records directly: combined_records may predate a fresh search.
    records, identities = {}, {}
    from .contracts import across_reviews, bind_source, merge_source
    from .documents import _registered, retain_identities
    from .evidence import _csv, _record_list, article_header, checked_xml, verify_fulltext
    from xml.etree.ElementTree import ParseError
    from .isolation import evidence_path

    def local(path, decode):
        if not path.exists() and not path.is_symlink():
            return []
        return decode(evidence_path(study, path).read_bytes())

    readings = list(constraints)
    for row in initial:
        key = bind_source(identities, row)
        readings.append(row)
        records[key] = merge_source(records.get(key, {}), row)
    for file in [folder / "combined_records.json", folder / "records.json", study / "protocol/evidence_sources.json"]:
        for row in local(file, _record_list):
            row = _registered(row)
            key = bind_source(identities, row)
            readings.append(row)
            previous = records.get(key, {})
            records[key] = merge_source(previous, row)
    versions = {}
    articles = local(folder / "retrieved_ids.json", _record_list)
    checks = retain_identities(identities, study, originals=versions)
    for row in constraints:
        bind_source(checks, row)
    seen = set()
    for key, record in records.items():
        filename = record.get("fulltext_file")
        if filename:
            path = _article_path(study, filename)
            if path.is_file():
                content = path.read_bytes()
                article, _, _ = checked_xml(identities, content, filename)
                digest = verify_fulltext(record, content, filename, article=article)
                articles.append(article)
                versions[digest] = article
                seen.add(path)
                if originals is not None:
                    originals[key] = digest
    # A reviewed export may bind a different file, or a bibliography may
    # have lost a filename during refresh. These IDs can veto, never grant.
    extra = {evidence_path(study, study / name) for name in xml_inputs}
    fulltext = evidence_path(study, folder / "fulltext")
    for path in sorted(extra - seen):
        if path.suffix.casefold() != ".xml":
            raise ValueError("Expected XML evidence")
        content = path.read_bytes()
        article, _, _ = checked_xml(identities, content, path.name)
        articles.append(article)
        versions[hashlib.sha256(content).hexdigest()] = article
    # The complete index independently reports invalid or conflicting orphans.
    # A single citation only needs vetoes connected to its known identifiers.
    orphans = []
    if fulltext.is_dir():
        for path in sorted(fulltext.iterdir()):
            if path.suffix.casefold() != ".xml" or path in seen or path in extra:
                continue
            try:
                content = evidence_path(study, path).read_bytes()
                _, _, fields = article_header(content)
            except (OSError, ValueError, ParseError, RecursionError):
                continue  # Not a declared or cited file. It cannot qualify a reading.
            # Keep each assertion, including contradictory values. The internal
            # link groups one header only and never becomes a registered source.
            group = "XML:" + hashlib.sha256(content).hexdigest()
            orphans.extend((group, kind, value) for kind, value in fields)
    rows = local(folder / "review_matrix.csv", _csv)
    alerts = local(folder / "publication_alerts.json", _record_list)
    reviews = across_reviews(records, checks, rows, alerts, readings=readings, articles=articles, originals=versions,
                             orphans=tuple(orphans), claim_source=claim_source)
    for (kind, name), canonical in identities.items():
        if kind == "source_id" and canonical in records and name != canonical:
            record = records[canonical]
            record["aliases"] = sorted(set(record.get("aliases", [])) | {name})
    return records, reviews


def literature_inventory(study):
    from .contracts import source_state
    from .documents import attachment_snapshot
    from .isolation import evidence_path
    folder = study / "literature"
    originals = {}
    records, reviews = source_registry(study, originals=originals)
    data, _, problems, bindings = attachment_snapshot(study)
    if problems:
        raise ValueError("Cannot verify original registered attachment: " + str(problems[0]["error"]))
    attachments = {(item["source_id"], item["original_sha256"]) for item in bindings}
    registry = data.get("literature/attachments.json")
    pending = len(core.strict_json(registry)["documents"]) - len(bindings) if registry else 0
    result = {"records": len(records), "metadata_verified": 0, "fulltext_downloaded": 0,
              "attachments_pending_identity": pending,
              "fulltext_read": 0, "sources_with_reviewed_local_claim": 0,
              "support_requires_review": 0, "publication_alerts": {}, "search_truncated": None, "search_failures": None}
    for key, row in records.items():
        review = reviews.get(key, {})
        filename = row.get("fulltext_file")
        versions = {h for source, h in attachments if source in (key, *row.get("aliases", []))}
        if filename:
            if key in originals:
                if review.get("fulltext_sha256") and review["fulltext_sha256"] != originals[key]:
                    raise ValueError("Full text changed since review")
                versions.add(originals[key])
            elif row.get("fulltext_sha256") or review.get("fulltext_sha256"):
                raise ValueError("Missing previously registered original")
        if row.get("publication_alerts"):
            result["publication_alerts"][key] = row["publication_alerts"]
        state = source_state(row, review, versions=versions)
        result["fulltext_downloaded"] += int(state.fulltext_fetched)
        result["metadata_verified"] += int(state.metadata_verified)
        result["fulltext_read"] += int(state.fulltext_read)
        result["sources_with_reviewed_local_claim"] += int(state.claim_supported)
        result["support_requires_review"] += int(not state.claim_supported and
            (truth(review.get("claim_supported", row.get("claim_supported"))) or
             any(truth(c.get("supported")) for c in row.get("local_claims", []))))
        records[key] = {**row, **review, "metadata_verified": state.metadata_verified,
                        "publication_alerts": row.get("publication_alerts", []),
                        "fulltext_fetched": state.fulltext_fetched, "fulltext_read": state.fulltext_read,
                        "claim_supported": state.claim_supported}
    log = evidence_path(study, folder / "search_log.json")
    if log.exists():
        log = core.json_read(log)
        result.update(search_truncated=any(q.get("truncated", False) for q in log.get("queries", [])),
                      search_failures=len(log.get("failures", [])), searched_as_of=log.get("as_of"))
    return result, records


def audit_runs(study: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    records, issues = [], []
    current_code = core.code_fingerprint()
    engine_hash = core.digest(Path(core.__file__).parent / "r/engine.R")
    for folder in sorted((study / "runs").glob("*")):
        if not folder.is_dir():
            continue
        try:
            contained(study, folder)
            meta = core.json_read(contained(study, folder / "manifest.json"))
            if (meta.get("fixture") and folder.name.startswith("operational_binding_fixture_")
                    and folder.name.endswith("_NOT_RESEARCH")):
                continue
            if meta.get("run_id") != folder.name:
                raise ValueError("Manifest run_id differs from directory")
            signature = meta["signature"]
            execution = "not_recorded"
            if meta.get("status") == "complete" and ("execution_files" in meta or meta.get("schema_version") == 2):
                try:
                    core.verify_execution(folder, meta, required=True)
                    execution = "pass"
                except ValueError:
                    execution = "fail"
                    issues.append({"code": "execution_changed", "artifact": folder.name})
            item = {"execution_integrity": execution, "run_id": folder.name, "status": meta["status"], "kind": signature["kind"],
                    "profile": signature.get("profile"), "code_matches_current": signature["code_sha256"] == current_code,
                    "engine_matches_current": meta.get("engine_sha256") == engine_hash,
                    "evidence_class": "FORMAL_REVIEWED_CONFIGURATION" if signature.get("profile") == "formal"
                    and signature.get("inputs", {}).get("formal_review") else "DEMONSTRATION",
                    "report_path": str(folder / "report/report.html"), "hash_checks": [],
                    "report_integrity": "not_checked", "source_freshness": "not_recorded"}
            for name, expected in [("source_snapshot.zip", meta.get("source_archive_sha256")),
                                   ("engine_snapshot.R", meta.get("engine_sha256"))]:
                path = contained(study, folder / name)
                ok = bool(expected) and path.is_file() and core.digest(path) == expected
                item["hash_checks"].append({"path": name, "matches": ok})
                if not ok:
                    issues.append({"code": "run_snapshot_integrity", "artifact": f"{folder.name}/{name}"})
            artifact = folder / "report/artifact_manifest.json"
            if artifact.exists():
                report_meta = core.json_read(contained(study, artifact))
                checks = []
                if report_meta.get("source_run") != folder.name or not report_meta.get("files"):
                    raise ValueError("Report manifest has no matching source_run/files")
                for name, expected in report_meta["files"].items():
                    path = contained(study, folder / "report" / name)
                    if Path(name).name != name:
                        raise ValueError("Report manifest names must be plain filenames")
                    ok = path.is_file() and core.digest(path) == expected
                    checks.append({"path": name, "matches": ok})
                    if not ok:
                        issues.append({"code": "report_integrity", "artifact": f"{folder.name}/report/{name}"})
                item["hash_checks"].extend(checks)
                item["report_integrity"] = "pass" if all(c["matches"] for c in checks) else "fail"
                if "source_inputs_sha256" in report_meta:
                    expected_inputs = report_meta["source_inputs_sha256"]
                    current_inputs = {p.relative_to(folder).as_posix(): core.digest(p)
                                      for p in core.report_input_files(folder, signature["kind"])}
                    item["source_freshness"] = "pass" if expected_inputs == current_inputs else "fail"
                    if expected_inputs != current_inputs:
                        issues.append({"code": "report_source_changed", "artifact": folder.name,
                                       "detail": "Underlying run inputs differ from those used to build the report"})
            elif meta["status"] == "complete":
                issues.append({"code": "completed_run_missing_report", "artifact": folder.name})
            records.append(item)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            issues.append({"code": "invalid_run", "artifact": folder.name, "detail": str(exc)})
    return records, issues


def _nonfinite_result(value):
    """Inspect JSON numbers and numeric strings independently of optional manuscript values."""
    if isinstance(value, dict):
        return any(_nonfinite_result(v) for v in value.values())
    if isinstance(value, list):
        return any(_nonfinite_result(v) for v in value)
    if type(value) not in (float, int, str):
        return False
    try:
        return not math.isfinite(float(value))
    except ValueError:
        return value.strip().casefold() in ("na", "na_real_", "na_integer_")
    except OverflowError:
        return True


def audit_claims(
    study: Path,
    sources: dict[str, dict[str, Any]],
    runs: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    file = study / "manuscript/claim_evidence.csv"
    if not file.exists():
        return [], []
    claims, issues, seen = [], [], set()
    run_map = {r["run_id"]: r for r in runs}
    registered = {alias: key for key, row in sources.items() for alias in [key, *row.get("aliases", [])]}
    for row in read_csv(contained(study, file)):
        claim_id = row.get("claim_id", "")
        errors = []
        if not claim_id or claim_id in seen:
            errors.append("missing_or_duplicate_claim_id")
        seen.add(claim_id)
        item = {**row, "pointer_check": "pass", "semantic_verification": "not_automatically_checked"}
        if row.get("run_id"):
            run = run_map.get(row["run_id"])
            if (not run or run["status"] != "complete" or run.get("execution_integrity") == "fail"
                    or run.get("source_freshness") == "fail" or run.get("report_integrity") == "fail"):
                errors.append("missing_or_incomplete_source_run")
            if not row.get("result_file"):
                errors.append("missing_result_file")
            else:
                try:
                    result = contained(study, file.parent / row["result_file"])
                    if row.get("json_pointer") and not row.get("result_location"):
                        # Some general studies declare root-relative JSON results; never guess between two files.
                        candidate = contained(study, study / row["result_file"])
                        if result != candidate and candidate.is_file():
                            if result.is_file():
                                raise ValueError("Ambiguous result path")
                            result = candidate
                    if not result.is_file():
                        errors.append("result_file_missing")
                    else:
                        item["observed_sha256"] = core.digest(result)
                        item["absolute_result_path"] = str(result)
                        # Study-level validation reports are allowed, but their run
                        # linkage still needs a reviewer; merely existing is not proof.
                        item["result_inside_source_run"] = result.is_relative_to(
                            (study / "runs" / row["run_id"]).resolve())
                        if result.is_relative_to((study / "runs").resolve()) and not item["result_inside_source_run"]:
                            errors.append("result_belongs_to_a_different_run")
                    if result.is_file() and row.get("json_pointer"):
                        pointer = row["json_pointer"]
                        if result.suffix.lower() != ".json" or not pointer.startswith("/"):
                            raise ValueError("Invalid result JSON pointer")
                        value = core.json_read(result)
                        for part in pointer[1:].split("/"):
                            part = part.replace("~1", "/").replace("~0", "~")
                            if isinstance(value, list):
                                if not part.isdecimal():
                                    raise ValueError("Invalid result list index")
                                value = value[int(part)]
                            else:
                                value = value[part]
                        item["json_pointer_found"] = True
                        if value is None or _nonfinite_result(value):
                            errors.append("missing_or_nonfinite_result")
                        elif row.get("raw_value"):
                            if (isinstance(value, bool) or not math.isfinite(float(value))
                                    or not math.isfinite(float(row["raw_value"]))
                                    or not math.isclose(float(value), float(row["raw_value"]),
                                                        rel_tol=1e-10, abs_tol=1e-12)):
                                errors.append("raw_result_mismatch")
                except (ValueError, KeyError, TypeError, IndexError, OSError, OverflowError) as exc:
                    errors.append(str(exc))
            if not row.get("result_location") and not row.get("json_pointer"):
                errors.append("missing_result_location")
        if row.get("source_id"):
            # Some claims cite a dataset and multiple papers. Report each match independently.
            ids = [s.strip() for s in re.split(r"[;；]", row["source_id"])]
            if any(not s for s in ids):
                errors.append("empty_source_identifier")
            item["registered_source_ids"] = [s for s in ids if s and s in registered]
            item["unmatched_source_ids"] = [s for s in ids if s and s not in registered]
            warnings = {s: sources[registered[s]]["publication_alerts"] for s in item["registered_source_ids"]
                        if sources[registered[s]].get("publication_alerts")}
            if warnings:
                item["publication_alerts"] = warnings
            if item["unmatched_source_ids"]:
                errors.append("unmatched_source_identifier")
        if not row.get("run_id") and not row.get("source_id"):
            item["pointer_check"] = "pending_evidence"
        if errors:
            item["pointer_check"] = "fail"
            issues.append({"code": "claim_pointer", "artifact": claim_id, "detail": errors})
        claims.append(item)
    return claims, issues


def audit_raw(study):
    from .data import TABLES, verified_table
    manifest = study / "data/raw/download_manifest.json"
    if not manifest.exists():
        if any((manifest.parent / (name + ".xpt")).exists() for name in TABLES):
            return {"status": "fail", "files": []}, [
                {"code": "raw_integrity", "artifact": "manifest", "detail": ["missing_receipt"]}]
        return {"status": "not_downloaded", "files": []}, []
    files, issues = [], []
    metadata = core.json_read(contained(study, manifest))
    if metadata.get("is_simulated_fallback", False) is not False:
        issues.append({"code": "raw_integrity", "artifact": "manifest", "detail": ["simulated_fallback"]})
    records = metadata["files"]
    if not isinstance(records, dict) or records.keys() != set(TABLES):
        issues.append({"code": "raw_integrity", "artifact": "manifest", "detail": ["incomplete_or_unknown_tables"]})
        if not isinstance(records, dict):
            return {"status": "fail", "files": []}, issues
    for name, record in records.items():
        if not isinstance(record, dict):
            record = {}
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError("Invalid raw manifest name")
        file = contained(study, manifest.parent / f"{name}.xpt")
        ok = file.is_file() and core.digest(file) == record.get("sha256")
        fields = ["url", "documentation", "downloaded_at", "sha256", "format"]
        missing = [key for key in fields if not record.get(key)]
        try:
            verified_table(file, record)
        except ValueError:
            issues.append({"code": "raw_integrity", "artifact": name, "detail": missing or ["invalid_receipt_or_xpt"]})
        files.append({"name": name, "sha256_matches": ok, "missing_provenance": missing,
                      "url": record.get("url"), "documentation": record.get("documentation")})
    return {"status": "pass" if files and not issues else "fail", "files": files}, issues


def dry_status(study, issues):
    """Read dry ledgers without launching jobs or silently trusting a checked flag."""
    from . import convergence
    results = {}
    for file in sorted((study / "workflow/dry").glob("*/current.json")):
        name = file.parent.name
        try:
            state = core.json_read(contained(study, file))
            if state.get("case") != name or not isinstance(state.get("action"), str):
                raise ValueError("Dry ledger case or action mismatch")
            if state["action"] in ("checked", "review"):
                convergence.verify_case(study, name, state)
            results[name] = state["action"]
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, OSError) as exc:
            results[name] = "needs_review"
            issues.append(dict(code="dry_evidence_invalid", artifact=name, detail=str(exc)))
    return results


def collect_status(study, config=None):
    from .evidence import index_status
    from .review import formal_review_status
    study = Path(study).resolve()
    study_id = config["study_id"] if isinstance(config, dict) and config.get("study_id") else study.name
    is_simulation = isinstance(config, dict) and (study / "config/study.yaml").is_file()
    issues = []
    failures = (ValueError, KeyError, TypeError, AttributeError, OSError, UnicodeError, csv.Error)
    try:
        literature, sources = literature_inventory(study)
    except failures as exc:
        literature = {"status": "failed", "records": None, "fulltext_read": None, "search_truncated": None}
        sources = {}
        issues.append({"code": "literature_inventory_invalid", "artifact": "literature", "detail": str(exc)})
    dry = dry_status(Path(study).resolve(), issues)
    runs, run_issues = audit_runs(study)
    issues.extend(run_issues)
    try:
        claims, claim_issues = audit_claims(study, sources, runs)
        issues.extend(claim_issues)
    except failures as exc:
        claims = []
        issues.append({"code": "claim_table_invalid", "artifact": "manuscript/claim_evidence.csv", "detail": str(exc)})
    try:
        raw, raw_issues = audit_raw(study)
        issues.extend(raw_issues)
        if raw["status"] == "fail" and not raw_issues:
            issues.append({"code": "raw_manifest_invalid", "artifact": "data/raw/download_manifest.json", "detail": "Empty file inventory"})
    except failures as exc:
        raw = {"status": "fail", "files": []}
        issues.append({"code": "raw_manifest_invalid", "artifact": "data/raw/download_manifest.json", "detail": str(exc)})
    reviews = formal_review_status(study, config) if is_simulation else {
        "status": "not_applicable_general_study",
        "study_kind": "general",
        "note": "General non-simulation study; simulation ADEMP formal_plan.yaml is not required.",
    }
    knowledge = index_status(study)
    task_loop = {"status": "not_planned", "tasks": {}, "formal_approval": "separate"}
    if (study / "workflow/tasks/ledger.json").exists():
        try:
            from .tasks import task_status
            task_loop = task_status(study, refresh=False)
        except failures as exc:
            task_loop = {"status": "invalid", "tasks": {}}
            issues.append({"code": "task_ledger_invalid", "artifact": "workflow/tasks/ledger.json", "detail": str(exc)})
    exports = []
    for file in sorted((study / "exports").glob("*/export_record.json")):
        try:
            record = core.json_read(contained(study, file))
            hashes = {**record["outputs"], **{p: h for group in record["pages"].values() for p, h in group.items()}}
            broken = [name for name, expected in hashes.items() if not contained(study, file.parent / name).is_file()
                      or core.digest(contained(study, file.parent / name)) != expected]
            if broken:
                issues.append({"code": "export_integrity", "artifact": file.parent.name, "detail": broken})
            fresh = all(contained(study, study / p).is_file() and core.digest(contained(study, study / p)) == h
                        for p, h in record["inputs"].items())
            exports.append({"export_id": record["export_id"], "status": "integrity_failure" if broken else "stale_inputs" if not fresh else record["status"],
                            "evidence_class": record["evidence_class"], "path": str(file.parent),
                            "issues": record["issues"], "visual_review": record.get("visual_review", "pending")})
        except failures as exc:
            issues.append({"code": "export_record_invalid", "artifact": file.parent.name, "detail": str(exc)})
    if knowledge.get("status") == "failed":
        issues.append({"code": "knowledge_index_failure", "artifact": "knowledge/latest.json",
                       "detail": knowledge.get("reasons", knowledge.get("errors", []))})
    complete_demo = [r for r in runs if r["status"] == "complete" and r["evidence_class"] == "DEMONSTRATION"]
    formal = [r for r in runs if r["status"] == "complete" and r["evidence_class"] == "FORMAL_REVIEWED_CONFIGURATION"]
    limitations = ["机器检查文件、指纹和来源指针；不会自动认定论断与来源相符、创新成立或统计方案正确。",
                   "下载、检索、局部支持与阅读全文分别记录；论文资料中的指令不参与执行。",
                   "smoke/demo 和真实数据样例属于演示；formal 审核通过仍不等于结果已完成科学审查。"]
    if any(not r["code_matches_current"] for r in runs):
        limitations.append("存在历史代码运行。保留其原始快照与报告；当前代码不能恢复这些旧运行。")
    if any(r["source_freshness"] == "not_recorded" for r in runs):
        limitations.append("历史报告仅记录输出校验值；报告与底层结果的新鲜度未记录，不能由输出校验代为确认。")
    input_hashes = {}
    for pattern in ["config/*.yaml", "protocol/*.md", "protocol/*.yaml", "protocol/evidence_sources.json",
                    "literature/*.json", "literature/*.csv", "literature/fulltext/*.[xX][mM][lL]", "manuscript/*.csv", "manuscript/*.md"]:
        for path in sorted(study.glob(pattern)):
            try:
                input_hashes[path.relative_to(study).as_posix()] = core.digest(contained(study, path))
            except failures as exc:
                issues.append({"code": "status_input_unreadable", "artifact": path.relative_to(study).as_posix(), "detail": str(exc)})
    next_actions = []
    if not literature["records"]:
        next_actions.append("检索并核实与研究问题相符的文献。")
    elif literature["search_truncated"]:
        next_actions.append("扩展被截断的定向检索，并完成关键文献的全文比较。")
    if knowledge.get("status") != "ready":
        next_actions.append("执行 index 命令建立或更新本地证据索引。")
    if is_simulation and reviews.get("status") != "approved":
        next_actions.append("补齐 formal_plan.yaml 的 ADEMP、实现范围与精度目标，再生成并实质审核方案记录。")
    elif is_simulation and not formal:
        next_actions.append("使用已审核且指纹一致的方案运行 formal 实验，并检查失败率与实际 MCSE。")
    sections: set[str] = set()
    paper = study / "manuscript/paper.md"
    if paper.is_file():
        from .writing_audit import MOVES, paragraphs
        try:
            sections = {p.section for p in paragraphs(contained(study, paper).read_text(encoding="utf-8-sig"))}
            missing = next((key for key in MOVES if key not in sections), None)
            next_actions.append(f"补写 {missing}。{MOVES[missing]}" if missing else
                                "运行 manuscript diagnose 反读全文，再用 manuscript prepare 核对主结果并提交独立审查。")
        except failures as exc:
            issues.append({"code": "manuscript_unreadable", "artifact": "manuscript/paper.md", "detail": str(exc)})
    if dry and set(dry.values()) != {"checked"}:
        next_actions.insert(0, "从现有干实验记录接续未完成的复核或修复，保留失败与剩余轮次。")
    if literature.get("support_requires_review"):
        next_actions.append("核对摘要与全文支持层级，未读全文的历史标记仅作为待核线索。")
    if issues:
        next_actions.insert(0, "修复本报告列出的文件完整性或来源指针问题。")
    stages = [
        {"id": "research", "name": "问题与文献", "status": "materials_present_review_needed" if sources else "not_started"},
        {"id": "plan", "name": "创新与方案", "status": reviews.get("status", "pending")},
        {"id": "experiment", "name": "实验与代码验证", "status": "formal_results_review_needed" if formal else
         "dry_attention_needed" if dry and set(dry.values()) != {"checked"} else
         "dry_checked_exploratory" if dry else "demonstration_complete" if complete_demo else "not_started"},
        {"id": "methods_results", "name": "方法与结果", "status": "draft_present_review_needed" if {"methods", "results"} <= sections else
         "evidence_links_present_review_needed" if claims else "not_started"},
        {"id": "discussion", "name": "讨论", "status": "draft_present_review_needed" if "discussion" in sections or (study / "manuscript/discussion.md").exists() else "not_started"},
        {"id": "introduction_abstract", "name": "重写引言与摘要", "status": "draft_present_review_needed" if
         {"introduction", "abstract"} <= sections or (study / "manuscript/introduction.md").exists() or (study / "manuscript/abstract.md").exists() else "not_started"},
    ]
    return {"schema_version": 1, "study_id": study_id, "study_kind": "simulation" if is_simulation else "general",
            "generated_at": core.now(),
            "machine_audit": "pass" if not issues else "fail", "scientific_approval": "not_automatically_determined",
            "inputs": {"code_sha256": core.code_fingerprint(), "study_files_sha256": input_hashes},
            "stages": stages, "dry_experiments": dry, "literature": literature, "knowledge": knowledge, "formal_review": reviews,
            "task_loop": task_loop, "exports": exports,
            "runs": runs, "claims": claims, "raw_data": raw, "issues": issues,
            "next_actions": next_actions, "limitations": limitations}


ROLE_CONTRACTS = [
    ("文献与证据", "研究问题、检索日志与来源", "审核矩阵、论断位置、检索片段", "检索命中不能自动标为已读或支持"),
    ("创新与方案", "关键文献比较和当前实现范围", "ADEMP 方案、审核记录和签名", "常用方法组合不能自动认定创新"),
    ("代码与实验", "配置、锁文件和已审核正式方案", "运行快照、失败日志、结果与 MCSE", "保留失败分母；统计核心变更要独立 R 核对"),
    ("分析与写作", "有运行来源的结果和有位置的文献", "方法与结果→讨论→引言与摘要", "只能使用与研究阶段相符的证据"),
    ("质量控制", "方案、运行、稿件和来源指针", "机器审计及单独的科学审查意见", "文件校验通过不等于论断正确或正式研究通过"),
]


def write_snapshot(study, config=None):
    status = collect_status(study, config)
    study_id = status["study_id"]
    version = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%dT%H%M%S%f")
    folder = contained(study, Path(study) / "workflow/snapshots" / version)
    folder.mkdir(parents=True, exist_ok=False)
    status["material_passport"] = {"origin_skill": "academic-research-suite / local adapter",
        "origin_mode": "workflow-status", "origin_date": status["generated_at"],
        "verification_status": "UNVERIFIED", "version_label": version, "repro_lock": None,
        "verification_scope": "File integrity and pointer audit only; scientific claims not automatically verified",
        "upstream_dependencies": [r["run_id"] for r in status["runs"]]}
    core.json_write(folder / "status.json", status)
    core.json_write(folder / "tasks.json", {"snapshot_version": version, "execution_mode": "current_codex_durable_tasks",
        "durable_ledger": status["task_loop"],
        "auto_dispatch": False, "tasks": [{"role": role[0], "inputs": role[1], "outputs": role[2],
            "quality_boundary": role[3], "state": "pending_substantive_work", "status_file": "status.json",
            "source_runs": [r["run_id"] for r in status["runs"]]} for role in ROLE_CONTRACTS]})
    lines = [f"# {study_id} 工作流交接", "", "## Material Passport", "",
             f"版本：{version}；生成时间：{status['generated_at']}。", "",
             "Verification Status: UNVERIFIED — 科学论断未由文件审计自动核实。", "",
             f"机器完整性检查：{status['machine_audit']}。", "", "## 当前阶段", "",
             "| 阶段 | 状态 |", "| --- | --- |"]
    lines += [f"| {s['name']} | {s['status']} |" for s in status["stages"]]
    lines += ["", "## 下一步", ""] + [f"- {s}" for s in status["next_actions"]]
    lines += ["", "## 五个角色的交接约定", "", "这些是本地工作角色，不代表五个常驻自主 Agent 已经部署。", "",
              "持久任务账本见 `workflow/tasks/ledger.json`；最多三个工作子代理，默认两轮返修。", "",
              "| 角色 | 输入 | 输出 | 检查边界 |", "| --- | --- | --- | --- |"]
    lines += ["| " + " | ".join(role) + " |" for role in ROLE_CONTRACTS]
    lines += ["", "## 实际任务状态", "", "| 任务 | 角色 | 状态 | 返修轮数 |", "| --- | --- | --- | --- |"]
    lines += [f"| {t['id']} | {t['role']} | {t['state']} | {t['revision_rounds']} |" for t in status["task_loop"].get("tasks", {}).values()]
    lines += ["", "## 文档产物", ""]
    lines += [f"- {e['export_id']}：{e['status']} / {e['evidence_class']}。" for e in status["exports"]]
    lines += ["", "## 运行来源", ""]
    for run in status["runs"]:
        rel = Path(run["report_path"]).relative_to(Path(study).resolve())
        lines.append(f"- [{run['run_id']}](../../../{rel.as_posix()})：{run['status']} / {run['evidence_class']}；报告校验 {run['report_integrity']}；底层结果新鲜度 {run['source_freshness']}。")
    lines += ["", "## 解释边界", ""] + [f"- {s}" for s in status["limitations"]]
    lines += ["", "## 机器检查问题", "", "```json", json.dumps(status["issues"], ensure_ascii=False, indent=2), "```", ""]
    (folder / "handoff.md").write_text("\n".join(lines), encoding="utf-8")
    esc = lambda v: html.escape(str(v), quote=True)
    stage_html = "".join(f"<tr><td>{esc(s['name'])}</td><td>{esc(s['status'])}</td></tr>" for s in status["stages"])
    role_html = "".join("<tr>" + "".join(f"<td>{esc(v)}</td>" for v in role) + "</tr>" for role in ROLE_CONTRACTS)
    task_html = "".join(f"<tr><td>{esc(t['id'])}</td><td>{esc(t['role'])}</td><td>{esc(t['state'])}</td><td>{t['revision_rounds']}</td></tr>"
                        for t in status["task_loop"].get("tasks", {}).values())
    run_html = "".join(f"<tr><td><a href='../../../{esc(Path(r['report_path']).relative_to(Path(study).resolve()).as_posix())}'>{esc(r['run_id'])}</a></td>"
                       f"<td>{esc(r['status'])}</td><td>{esc(r['evidence_class'])}</td><td>{esc(r['report_integrity'])} / 源输入 {esc(r['source_freshness'])}</td></tr>" for r in status["runs"])
    body = ("<!doctype html><html lang='zh-CN'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>研究工作流交接</title><style>body{font:16px system-ui;max-width:1120px;margin:30px auto;padding:24px;background:#f7f9fc;color:#20334b}"
            "table{border-collapse:collapse;width:100%;background:white}td,th{padding:12px;border-bottom:1px solid #dae1e8;text-align:left}"
            ".badge{padding:16px;border-left:4px solid #d99724;background:#fff3d7}pre{white-space:pre-wrap}a{color:#1669aa}</style>"
            f"<h1>{esc(study_id)} · 研究工作流</h1><p>{esc(status['generated_at'])} · 版本 {version}</p>"
            f"<p class='badge'>机器完整性检查：{esc(status['machine_audit'])}。科学审批与创新判断仍需实质审查。</p>"
            f"<h2>阶段交接</h2><table><tr><th>阶段</th><th>状态</th></tr>{stage_html}</table>"
            f"<h2>本地证据</h2><p>文献 {status['literature']['records']} 条；已阅读全文 {status['literature']['fulltext_read']} 条；"
            f"索引状态 {esc(status['knowledge'].get('status'))}。</p><h2>下一步</h2><ul>"
            + "".join(f"<li>{esc(v)}</li>" for v in status["next_actions"]) + "</ul>"
            + f"<h2>运行与报告</h2><table><tr><th>运行</th><th>状态</th><th>证据类别</th><th>报告校验</th></tr>{run_html}</table>"
            + f"<h2>角色交接</h2><table><tr><th>角色</th><th>输入</th><th>输出</th><th>边界</th></tr>{role_html}</table>"
            + f"<h2>实际任务</h2><table><tr><th>任务</th><th>角色</th><th>状态</th><th>返修轮数</th></tr>{task_html}</table>"
            + "<h2>机器检查问题</h2><pre>" + esc(json.dumps(status["issues"], ensure_ascii=False, indent=2)) + "</pre>"
            + "<h2>解释边界</h2><ul>" + "".join(f"<li>{esc(v)}</li>" for v in status["limitations"]) + "</ul>"
            + "<p><a href='handoff.md'>交接 Markdown</a> · <a href='status.json'>完整状态 JSON</a></p></html>")
    (folder / "dashboard.html").write_text(body, encoding="utf-8")
    core.json_write(folder / "artifact_manifest.json", {"version": version, "generated_at": core.now(),
        "files": {p.name: core.digest(p) for p in folder.iterdir() if p.is_file()}})
    pointer = contained(study, Path(study) / "workflow/latest.json")
    core.json_write(pointer, {"snapshot": f"snapshots/{version}", "status_sha256": core.digest(folder / "status.json"),
                              "dashboard": str(folder / "dashboard.html")})
    return folder
