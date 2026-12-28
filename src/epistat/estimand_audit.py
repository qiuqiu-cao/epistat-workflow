"""Trace the selected estimand into review. Literal screens cannot certify prose."""
from __future__ import annotations

import re
import unicodedata

from . import branch_explorer as branches


LABELS = {
    "population": ("population", "study population", "analysis population", "研究人群", "分析人群", "分析对象"),
    "outcome": ("outcome", "endpoint", "结局", "终点"),
    "contrast": ("contrast", "comparison", "比较", "比较组"),
    "reference": ("reference", "reference group", "comparator", "参照组", "参考组", "对照组"),
    "time_window": ("time window", "follow-up window", "时间窗", "随访窗口", "观察期"),
    "adjustment": ("adjustment", "adjusted for", "调整因素", "校正因素"),
    "unit": ("unit", "单位"),
    "measure": ("measure", "effect measure", "效应量", "效应指标"),
}
FIELDS = {name: field for field, names in LABELS.items() for name in names}
GUIDE = (
    "Compare results, table and speech with the selected analysis, not just the proposed aim. "
    "Check population, outcome, contrast, reference, time window, unit, measure and adjustment. "
    "For each conflict or unsupported claim cite the passage, field and required correction. "
    "Distinguish the original plan from the final analysis. Verify both when reported. "
    "Allow faithful paraphrases. Missing scope or an unlabelled sentence requires independent judgment."
)


def _norm(value, field):
    text = " ".join(unicodedata.normalize("NFC", value).split()).rstrip("。.")
    if field == "contrast":
        # Chinese group labels often omit spaces around vs. Keep Latin names intact.
        text = re.sub(r"(?<=[\u3400-\u9fff])\s*vs\.?\s*(?=[\u3400-\u9fff])", " vs ", text, flags=re.I)
    if field == "unit":
        return text
    return re.sub(r"\s+(?:versus|vs\.?)\s+", " vs ", text.casefold())


def _fields(row):
    # Never pass arbitrary metadata or administrative keys to the reviewer.
    metadata = row.get("metadata")
    if not isinstance(metadata, dict):
        return {}
    return {k: metadata[k] for k in branches.DIMENSIONS
            if isinstance(metadata.get(k), str) and metadata[k].strip()
            and len(metadata[k].splitlines()) == 1 and not any(ch in metadata[k] for ch in "\r\n")}


def _wave(text):
    # Rephrase only named data-collection waves, never a generic round or review history.
    if re.search(r"\b(?:review\w*|revision\w*|feedback|comments?|attempts?|author\w*|editor\w*)\b"
                 r"|审稿|评审|复核|审查|修改|返修|反馈|意见|上轮|上一轮", text, re.I):
        return text
    text = re.sub(r"\b(survey|follow-up)\s+round\s+([0-9]+)\b", r"\1 wave \2", text, flags=re.I)
    text = re.sub(r"^assessment round ([0-9]+)$", r"assessment wave \1", text, flags=re.I)
    return re.sub(r"第([一二三四五六七八九十百零〇两0-9]+)轮(随访|调查|测量)", r"\2波次\1", text)


def planned_fields(proposal):
    planned = proposal.get("estimand")
    if isinstance(planned, dict):
        planned = _fields({"metadata": planned})
    elif not isinstance(planned, str) or not planned.strip():
        planned = None
    result = {"estimand": planned}
    for name in ("public_health_question", "target_population"):
        value = proposal.get(name)
        result[name] = value if isinstance(value, str) and value.strip() else None
    explanations = proposal.get("alternative_explanations")
    result["alternative_explanations"] = [v for v in explanations if isinstance(v, str)] if isinstance(explanations, list) else []
    return result


def review_evidence(proposal, scope):
    """Share planned and selected targets separately. Keep original strings in the local packet."""
    original = planned_fields(proposal)

    def safe_text(value):
        return _wave(value) if value else None

    def project(fields):
        return {k: _wave(v) for k, v in fields.items()}

    planned = original["estimand"]
    if isinstance(planned, dict):
        planned = project(planned)
    else:
        planned = safe_text(planned)
    selected = scope["selected"]
    projected = project(selected["fields"])
    return {
        "proposed_question": safe_text(original["public_health_question"]),
        "proposed_population": safe_text(original["target_population"]),
        "proposed_estimand": planned,
        "selected_estimand": dict(selected, fields=projected),
        "estimand_review": GUIDE,
        "window_display": "Survey and follow-up round identifiers may be displayed as waves. Source unchanged.",
        "alternative_explanations": [_wave(v) for v in original["alternative_explanations"]],
    }


def context(summary, source, sha256):
    index = branches.selected_index(summary)
    row = summary["branches"][index]
    chosen = _fields(row)
    evidence = {
        "fields": chosen, "missing": [k for k in branches.DIMENSIONS if k not in chosen],
        "source": f"{source}#/branches/{index}/metadata" if chosen else f"{source}#/branches/{index}",
        "source_sha256": sha256,
        "role": row["role"], "scale": row["scale"], "status": "declared_not_independently_verified",
    }
    alternatives = {}
    for i, other in enumerate(summary["branches"]):
        if i == index:
            continue
        for key, value in _fields(other).items():
            if key in chosen and _norm(value, key) != _norm(chosen[key], key):
                alternatives.setdefault(key, set()).add(_norm(value, key))
    return {"selected": evidence, "alternatives": {k: sorted(v) for k, v in alternatives.items()}}


def _labels(body, *, fields=FIELDS):
    # Explicit lines and two-column rows only. Never infer the scope of a narrative paragraph.
    section = "unspecified"
    for n, line in enumerate(body.splitlines(), 1):
        raw = line.strip()
        raw = re.sub(r"^([-*+] +)?\*\*([^*]+?)\*\*", r"\1\2", raw)
        heading = raw.strip(" #*：:").casefold()
        if heading in ("original plan", "original protocol", "planned analysis", "原方案", "原计划", "原始方案"):
            section = "planned"
            continue
        if heading in ("final analysis", "selected analysis", "actual analysis", "最终分析", "所选分析", "实际分析"):
            section = "selected"
            continue
        if raw.startswith("#"):
            section = "unspecified"
        if "|" in raw:
            cells = raw.strip("|").split("|")
        else:
            cells = re.split("[:：]", re.sub(r"^[-*+] +", "", raw), maxsplit=1)
        if len(cells) != 2:
            continue
        name = cells[0].strip(" *：:").casefold()
        value = cells[1].strip()
        if value.startswith("**") and value.endswith("**") and len(value) > 4:
            value = value[2:-2].strip()
        if name in fields:
            yield n, fields[name], value, section


def inspect(body, scope):
    """Identify known alternative labels. Other nonmatches require a semantic decision."""
    declared = scope["selected"]["fields"]
    findings = []
    for n, key, value, section in _labels(body):
        expected = declared.get(key)
        status = "unresolved"
        if expected:
            norm = _norm(value, key)
            target = _norm(expected, key)
            if norm and norm == target:
                status = "same_label"
            elif norm and norm in scope["alternatives"].get(key, ()):
                status = "other_branch"
            elif key == "contrast" and target.count(" vs ") == 1 and norm == " vs ".join(reversed(target.split(" vs "))):
                status = "reversed"
        findings.append({"line": n, "field": key, "actual": value, "expected": expected, "status": status,
                         "section": section})
    # Paired descriptions of the plan and the executed result can legitimately differ.
    # Leave both visible to review; an unpaired heading never masks a conflict.
    confirmed = {r["field"] for r in findings if r["section"] == "selected" and r["status"] == "same_label"}
    for row in findings:
        if row["section"] == "planned" and row["field"] in confirmed:
            row["status"] = "plan_requires_review"
    return findings


def describe(row):
    return (f"line {row['line']} {row['field']} ({row['status']}), "
            f"reported {row['actual']!r}, selected {row['expected']!r}")


def draft_review(drafts, scope):
    findings = {}
    for name in ("results.md", "table.md", "speech.md"):
        text = drafts.get(name) if isinstance(drafts, dict) else None
        if isinstance(text, str):
            findings[name] = inspect(text, scope)
    return {"review": "independent_review_required", "labels": findings,
            "missing": scope["selected"]["missing"]}


def review_notes(report):
    for name, rows in report["labels"].items():
        for row in rows:
            if row["status"] != "same_label":
                yield f"{name} {describe(row)}"


def review_scope(study, files, summary):
    """Give the native reviewer exact field locations without claiming full text coverage."""
    names = [k for k in ("manuscript", "abstract", "table", "speech", "results") if k in files]
    if not names:
        return None
    scope = context(summary, files["result"]["path"], files["result"]["sha256"])
    chosen = scope["selected"]
    notes = [GUIDE, chosen["source"]]
    notes.extend(f"{k} = {v!r}" for k, v in chosen["fields"].items())
    if chosen["missing"]:
        notes.append("Missing metadata: " + ", ".join(chosen["missing"]))
    for key in names:
        path = study / files[key]["path"]
        if path.suffix.lower() not in (".md", ".txt"):
            notes.append(f"{key}: manual review required for this file format.")
            continue
        try:
            observations = inspect(path.read_text(encoding="utf-8-sig"), scope)
        except UnicodeDecodeError:
            notes.append(f"{key}: manual review required for non-UTF-8 text.")
            continue
        notes.append(f"{key}: {len(observations)} explicit labels. Check all other claims separately.")
        notes.extend(f"{key} {describe(r)}" for r in observations if r["status"] != "same_label")
    return "\n".join(notes)
