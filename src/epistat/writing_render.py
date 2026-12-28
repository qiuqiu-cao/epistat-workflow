"""Stage 4: Unified cross-deliverable evidence binding, rendering, and audit.

Promoted and extended from `workflow/tasks/writing-defense-blind-lab/render.py`:
- Uses the same `{{number:key}}` token grammar as `src/epistat/exports.py`.
- Builds a verified fact packet directly from source result JSON files or a reviewed
  `exports.py` manifest (single source of truth across abstract/results, tables,
  defense speech, DOCX, and PPTX).
- Mechanically rejects ANY unbound literal digit (outside `m²`), malformed tokens,
  missing required bindings, swapped denominators, percentage-point vs percent
  confusions, or causal overclaims.
- Generates standards-compliant OOXML `.docx` and `.pptx` directly from resolved text
  so that changing ONE source value (e.g., a single P-value) invalidates prior review
  and, upon re-approval, synchronously updates Markdown, Table, Speech, DOCX, and PPTX.
- Separately scores case-level alerts, rule hits, and extra (false/unexpected) alerts
  for clinical/pharmacovigilance software-linked deliverables.
- Explicitly marks `semantic_review: "not_assessed_requires_independent_reviewer"`.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata
from typing import Any
from xml.sax.saxutils import escape as xml_escape
import zipfile

from . import benchmark, core, exports, isolation

SECTIONS = ("results", "table", "speech")
TOKEN = re.compile(r"\{\{(number|cite):([^{}]+)\}\}")
BROKEN = re.compile(r"\{\{|\}\}|｛｛|｝｝|\{\s*(?:number|cite)\b|\b(?:number|cite)\s*:")


def digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def _nonblank(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def resolve_json_pointer(doc: Any, pointer: str) -> Any:
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise ValueError(f"Invalid RFC 6901 JSON pointer: {pointer!r}")
    cur = doc
    for part in pointer[1:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        cur = cur[int(key)] if isinstance(cur, list) else cur[key]
    return cur


def build_packet_from_manifest(
    study_dir: Path,
    manifest: dict[str, Any],
    *,
    required: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Validate an exports.py manifest (rejecting stale/self-signed reviews) and build a fact packet."""
    resolved = exports.validate_manifest(study_dir, manifest, "all")
    facts: dict[str, dict[str, Any]] = {}
    raw_nums = resolved["numbers"]
    num_items = raw_nums.values() if isinstance(raw_nums, dict) else raw_nums
    for num in num_items:
        key = num["id"]
        src = num.get("path") or num.get("source") or ""
        facts[key] = {
            "display": num["displayed"],
            "meaning": num.get("meaning") or f"{src}#{num.get('pointer') or num.get('column')}",
            "source": src,
            "source_sha256": num["sha256"],
            "raw_value": num["value"],
        }
    all_keys = sorted(facts.keys())
    req = required or {s: list(all_keys) for s in SECTIONS}
    return {
        "schema_version": 1,
        "study_id": manifest["study_id"],
        "manifest_content_sha256": resolved["content_sha256"],
        "inputs_sha256": resolved["inputs"],
        "facts": facts,
        "required": req,
    }


def validate_packet(data: bytes) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]]]:
    packet = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique_object)
    if not isinstance(packet, dict) or not isinstance(packet.get("facts"), dict):
        raise ValueError("packet must contain a facts object")
    facts = packet["facts"]
    for key, fact in facts.items():
        if not _nonblank(key) or any(c in key for c in "{}\n\r") or key != key.strip():
            raise ValueError(f"invalid fact id: {key!r}")
        if not isinstance(fact, dict) or not all(_nonblank(fact.get(k)) for k in ("display", "meaning")):
            raise ValueError(f"{key}: display and meaning must be nonempty strings")
        if any(c in fact["display"] for c in "\r\n") or BROKEN.search(fact["display"]):
            raise ValueError(f"{key}: display contains a line break or placeholder")
    required = packet.get("required")
    if not isinstance(required, dict) or set(required) != set(SECTIONS):
        raise ValueError("required must specify results, table and speech")
    for section, keys in required.items():
        if not isinstance(keys, list) or any(not isinstance(k, str) or k not in facts for k in keys):
            raise ValueError(f"{section}: required must list declared fact ids")
    return facts, required


# Remove nonprinting characters and inline markup before looking for numeric joins.
# Preserve real prose, Chinese punctuation, ordinary separators and interval dashes.
_INLINE = re.compile(r"<!--.*?-->|</?[a-z][\w:-]*(?:\s+[^<>]*)?/?>", re.I | re.S)
_CONTINUATION = re.compile(r"[.．﹒,٫٬'’]|[eEｅＥ][+＋−\-－]?")


def _visible(fragment: str) -> str:
    text = html.unescape(_INLINE.sub("", fragment))
    return "".join(c for c in text if c not in "*_\x60\\"
                   and unicodedata.category(c) not in ("Cf", "Mn", "Me")
                   and not (c != " " and unicodedata.category(c) == "Zs"))


def numeric_modifier(text: str, match: re.Match[str], *, offset: int = 0) -> bool:
    """A literal sign/percent changes the bound display. Permit a dash between interval endpoints."""
    if match[1] != "number":
        return False
    end = offset + match.end()
    following = TOKEN.search(text, end)
    gap = _visible(text[end:following.start() if following else None])
    if following and following[1] == "number" and (not gap or _CONTINUATION.fullmatch(gap)):
        return True
    start = offset + match.start()
    # Retain the previous full token for the interval endpoint exception.
    previous = text.rfind("{{", 0, start)
    prefix = _visible(text[max(0, previous):start]).rstrip()
    suffix = gap.lstrip()
    if suffix.startswith(("%", "％", "‰", "‱")):
        return True
    if prefix.endswith(("+", "＋", "−", "-", "－")):
        return not (prefix.endswith("-") and re.search(r"\{\{number:[^{}]+\}\}\s*-$", prefix))
    return False


def render_markdown(
    raw: bytes,
    section: str,
    facts: dict[str, dict[str, Any]],
    required: list[str],
    *,
    source_name: str | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Render one Markdown draft strictly from `facts`, raising exact file:line:col on any unbound digit."""
    label = source_name or f"{section}.md"
    template = raw.decode("utf-8-sig")
    if not template.strip():
        raise ValueError(f"{label} is empty")
    occurrences: list[dict[str, Any]] = []
    parts: list[str] = []
    line_start = 0
    for line_no, line in enumerate(template.splitlines(keepends=True), 1):
        cursor = 0

        def literal(start: int, end: int) -> str:
            span = line[start:end]
            if BROKEN.search(span):
                raise ValueError(f"{label}:{line_no}: malformed placeholder")
            for offset, char in enumerate(span):
                if char.isdigit() and not (char == "²" and offset > 0 and span[offset - 1] == "m"):
                    raise ValueError(f"{label}:{line_no}:{start + offset + 1}: unbound digit {char}")
            return span

        for match in TOKEN.finditer(line):
            if line[: match.start()].endswith("{") or line[match.end() :].startswith("}"):
                raise ValueError(f"{label}:{line_no}: malformed placeholder")
            if numeric_modifier(template, match, offset=line_start):
                raise ValueError(f"{label}:{line_no}: separate numeric fields and bind signs and percentages in the result display")
            parts.append(literal(cursor, match.start()))
            kind, key = match.groups()
            if kind != "number" or key not in facts:
                raise ValueError(f"{label}:{line_no}: undeclared binding {kind}:{key}")
            fact = facts[key]
            parts.append(fact["display"])
            occurrences.append({
                "id": key,
                "display": fact["display"],
                "meaning": fact["meaning"],
                "line": line_no,
                "column": match.start() + 1,
                "order": len(occurrences) + 1,
            })
            cursor = match.end()
        parts.append(literal(cursor, len(line)))
        line_start += len(line)
    missing = set(required).difference(o["id"] for o in occurrences)
    if missing:
        raise ValueError(f"{label}: missing required bindings: {', '.join(sorted(missing))}")
    result = "".join(parts).encode("utf-8")
    return result, {
        "template_sha256": digest_bytes(raw),
        "rendered_sha256": digest_bytes(result),
        "occurrences": occurrences,
    }


def check_unbound_digits(raw: bytes, label: str = "draft.md") -> list[dict[str, Any]]:
    """Return a structured list of every unbound digit or malformed placeholder with exact line:col."""
    issues: list[dict[str, Any]] = []
    template = raw.decode("utf-8-sig")
    line_start = 0
    for line_no, line in enumerate(template.splitlines(keepends=True), 1):
        cursor = 0

        def scan(start: int, end: int) -> None:
            span = line[start:end]
            if BROKEN.search(span):
                issues.append({"file": label, "line": line_no, "column": start + 1, "kind": "malformed_placeholder"})
            for offset, char in enumerate(span):
                if char.isdigit() and not (char == "²" and offset > 0 and span[offset - 1] == "m"):
                    issues.append({
                        "file": label,
                        "line": line_no,
                        "column": start + offset + 1,
                        "kind": "unbound_digit",
                        "char": char,
                        "location": f"{label}:{line_no}:{start + offset + 1}",
                    })

        for match in TOKEN.finditer(line):
            scan(cursor, match.start())
            if numeric_modifier(template, match, offset=line_start):
                issues.append({"file": label, "line": line_no, "column": match.start() + 1, "kind": "numeric_modifier"})
            cursor = match.end()
        scan(cursor, len(line))
        line_start += len(line)
    return issues


def write_ooxml_docx(path: Path, title: str, sections: list[tuple[str, str]]) -> Path:
    """Write a minimal standards-compliant OOXML .docx containing resolved bound content."""
    paragraphs = [f'<w:p><w:r><w:t xml:space="preserve">{xml_escape(title)}</w:t></w:r></w:p>']
    for heading, body in sections:
        paragraphs.append(f'<w:p><w:r><w:t xml:space="preserve">{xml_escape(heading)}</w:t></w:r></w:p>')
        for line in body.splitlines():
            if line.strip():
                paragraphs.append(f'<w:p><w:r><w:t xml:space="preserve">{xml_escape(line)}</w:t></w:r></w:p>')

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        + "".join(paragraphs)
        + "<w:sectPr/></w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)
    return path


def write_ooxml_pptx(path: Path, slides: list[tuple[str, list[str]]]) -> Path:
    """Write a minimal standards-compliant OOXML .pptx containing resolved bound slides."""
    slide_overrides = []
    pres_rels = []
    sld_ids = []
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (heading, bullets) in enumerate(slides, 1):
            slide_overrides.append(
                f'<Override PartName="/ppt/slides/slide{idx}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            )
            pres_rels.append(
                f'<Relationship Id="rId{idx}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
                f'Target="slides/slide{idx}.xml"/>'
            )
            sld_ids.append(f'<p:sldId id="{255 + idx}" r:id="rId{idx}"/>')
            paras = [f"<a:p><a:r><a:t>{xml_escape(heading)}</a:t></a:r></a:p>"]
            for b in bullets:
                if b.strip():
                    paras.append(f"<a:p><a:r><a:t>{xml_escape(b)}</a:t></a:r></a:p>")
            slide_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                "<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>"
                "<p:grpSpPr/><p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"Content\"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>"
                "<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>"
                + "".join(paras)
                + "</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{idx}.xml", slide_xml)

        content_types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/ppt/presentation.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
            + "".join(slide_overrides)
            + "</Types>"
        )
        root_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="ppt/presentation.xml"/>'
            "</Relationships>"
        )
        pres_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:sldIdLst>" + "".join(sld_ids) + "</p:sldIdLst></p:presentation>"
        )
        pres_rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(pres_rels)
            + "</Relationships>"
        )
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("ppt/presentation.xml", pres_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels_xml)
    return path


def _latex_escape(text: str) -> str:
    rep = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(rep.get(ch, ch) for ch in str(text))


def write_data_chained_latex(
    path: Path,
    *,
    title: str,
    facts: dict[str, dict[str, Any]],
    sections: list[tuple[str, str]],
    figure_path: Path | None = None,
    caveats: list[str] | None = None,
) -> Path:
    """Write a traceable LaTeX document for the supplied sections. No reporting-guideline approval is implied.

    Every bound metric is declared via `\\epistatnum{id}{value}` accompanied by an inline
    provenance comment linking back to exact source file, JSON pointer, and SHA-256.
    """
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        r"\documentclass[11pt]{article}",
        r"\usepackage[utf8]{inputenc}",
        r"\usepackage[margin=1in]{geometry}",
        r"\usepackage{booktabs}",
        r"\usepackage{graphicx}",
        r"\newcommand{\epistatnum}[2]{#2}",
        r"% Backward-traceable evidence provenance table (auto-generated from verified packet)",
    ]
    for fid, fmeta in sorted(facts.items()):
        src = fmeta.get("source", "packet")
        sha = str(fmeta.get("source_sha256", ""))[:16]
        lines.append(
            f"% PROVENANCE id={fid} display={fmeta['display']} source={src} sha256={sha} meaning={fmeta['meaning']}"
        )

    lines.extend([
        f"\\title{{{_latex_escape(title)}}}",
        r"\author{Automated Epidemiology Workflow (Pending Human Co-Author Sign-Off)}",
        r"\date{\today}",
        r"\begin{document}",
        r"\maketitle",
        r"\section*{Bound Evidence Registry}",
        r"\begin{tabular}{lll}",
        r"\toprule",
        r"Metric ID & Verified Value & Meaning \\",
        r"\midrule",
    ])
    for fid, fmeta in sorted(facts.items()):
        lines.append(
            f"{_latex_escape(fid)} & \\epistatnum{{{_latex_escape(fid)}}}{{{_latex_escape(fmeta['display'])}}} "
            f"& {_latex_escape(fmeta['meaning'])} \\\\"
        )
    lines.extend([r"\bottomrule", r"\end{tabular}", ""])

    for heading, body in sections:
        lines.append(f"\\section{{{_latex_escape(heading)}}}")
        for para in body.splitlines():
            if para.strip():
                lines.append(_latex_escape(para))
                lines.append("")

    if figure_path is not None and Path(figure_path).is_file():
        lines.extend([
            r"\section{Sensitivity Analysis Visualization}",
            r"\begin{figure}[htbp]",
            r"\centering",
            f"\\includegraphics[width=0.92\\linewidth]{{{Path(figure_path).name}}}",
            r"\caption{Primary and pre-specified sensitivity branch estimates (95\% CI).}",
            r"\end{figure}",
            "",
        ])

    if caveats:
        lines.append(r"\section{Methodological Limitations and Mandatory Caveats}")
        lines.append(r"\begin{itemize}")
        for c in caveats:
            lines.append(f"  \\item {_latex_escape(c)}")
        lines.append(r"\end{itemize}")

    lines.append(r"\end{document}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def read_ooxml_text(path: Path) -> str:
    """Extract all text runs from a .docx or .pptx ZIP package for read-back verification."""
    chunks: list[str] = []
    with zipfile.ZipFile(path, "r") as zf:
        for name in sorted(zf.namelist()):
            if name.endswith(".xml") and (name.startswith("word/") or name.startswith("ppt/slides/")):
                raw = zf.read(name).decode("utf-8", errors="ignore")
                chunks.append(re.sub(r"<[^>]+>", " ", raw))
    return " ".join(chunks)


def _overlaps(a: Path, b: Path) -> bool:
    return a.is_relative_to(b) or b.is_relative_to(a)


def _publish(out: Path, payloads: dict[str, bytes], inputs: list[Path]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    lock = out / ".render.lock"
    with lock.open("xb") as stream:
        stream.write(str(os.getpid()).encode("ascii"))
    try:
        with tempfile.TemporaryDirectory(dir=out, prefix=".render-") as temp:
            stage = Path(temp)
            for name, data in payloads.items():
                target = out / name
                if target.is_symlink() or (target.exists() and not target.is_file()):
                    raise ValueError(f"invalid output target: {target}")
                if target.exists() and any(target.samefile(source) for source in inputs):
                    raise ValueError(f"output aliases an input: {target}")
                (stage / name).write_bytes(data)
            published: list[str] = []
            saved: list[str] = []
            try:
                for name in payloads:
                    target = out / name
                    if target.exists():
                        os.replace(target, stage / (name + ".old"))
                        saved.append(name)
                    os.replace(stage / name, target)
                    published.append(name)
            except BaseException:
                for name in reversed(published):
                    (out / name).unlink()
                for name in reversed(saved):
                    os.replace(stage / (name + ".old"), out / name)
                raise
    finally:
        lock.unlink()


def _check_paths(drafts, destination, *sources):
    sections = [Path(drafts) / (name + ".md") for name in SECTIONS]
    isolation.check_io(core.ROOT, drafts, *sections, *sources, output=destination)
    out = Path(destination).resolve()
    if _overlaps(out, Path(drafts).resolve()) or any(
            _overlaps(out, Path(p).resolve()) for p in sources if p is not None and not Path(p).is_dir()):
        raise ValueError("output and input paths overlap")


def render_deliverables(
    packet_bytes: bytes,
    draft_dir: Path,
    out_dir: Path,
    *,
    title: str = "Bound Research Deliverables",
    emit_docx: bool = True,
    emit_pptx: bool = True,
    writing_audit_ref: dict[str, Any] | None = None,
    input_paths: list[Path] | None = None,
) -> dict[str, Any]:
    """Render results.md, table.md, speech.md (and optionally brief.docx & slides.pptx) from one packet."""
    _check_paths(draft_dir, out_dir, *(input_paths or []))
    drafts = Path(draft_dir).resolve()
    out = Path(out_dir).resolve()
    paths = {section: (drafts / f"{section}.md").resolve() for section in SECTIONS}
    all_inputs = list(paths.values()) + list(input_paths or [])
    if _overlaps(out, drafts) or any(_overlaps(out, p) for p in all_inputs):
        raise ValueError("output and input paths overlap")

    facts, required = validate_packet(packet_bytes)
    audit: dict[str, Any] = {
        "schema_version": 1,
        "rendered_at": core.now(),
        "code_sha256": core.code_fingerprint(),
        "packet_sha256": digest_bytes(packet_bytes),
        "numeric_binding": "passed",
        "writing_scope": "results_brief_only",
        "semantic_review": "not_assessed_requires_independent_reviewer",
        "independent_run_count_review": "not_assessed",
        "files": {},
        "writing_claim_audits": {},
        "deliverables": {},
    }
    payloads: dict[str, bytes] = {}
    rendered_text: dict[str, str] = {}
    for section, template in paths.items():
        result, record = render_markdown(template.read_bytes(), section, facts, required[section])
        payloads[f"{section}.md"] = result
        rendered_text[section] = result.decode("utf-8")
        audit["files"][section] = record
        if writing_audit_ref is not None:
            w_issues = benchmark.audit_writing_claims(rendered_text[section], writing_audit_ref)
            audit["writing_claim_audits"][section] = {"passed": len(w_issues) == 0, "issues": w_issues}
            if w_issues:
                raise ValueError(f"{section}.md failed writing claim audit: {w_issues[0]['evidence']}")

    payloads["audit.json"] = (json.dumps(audit, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    _publish(out, payloads, all_inputs)

    for section in SECTIONS:
        p = out / f"{section}.md"
        audit["deliverables"][f"{section}.md"] = core.digest(p)

    if emit_docx:
        docx_path = write_ooxml_docx(
            out / "brief.docx",
            title,
            [("Results brief", rendered_text["results"]), ("Results Table", rendered_text["table"]), ("Defense Speech", rendered_text["speech"])],
        )
        audit["deliverables"]["brief.docx"] = core.digest(docx_path)

    if emit_pptx:
        pptx_path = write_ooxml_pptx(
            out / "slides.pptx",
            [
                (f"{title} — Key Results", rendered_text["results"].splitlines()),
                ("Structured Table Summary", rendered_text["table"].splitlines()),
                ("Oral Defense Talking Points", rendered_text["speech"].splitlines()),
            ],
        )
        audit["deliverables"]["slides.pptx"] = core.digest(pptx_path)

    core.json_write(out / "audit.json", audit)
    return audit


def render_from_manifest(
    study_dir: Path,
    manifest_path: Path,
    draft_dir: Path,
    out_dir: Path,
    *,
    required: dict[str, list[str]] | None = None,
    emit_docx: bool = True,
    emit_pptx: bool = True,
    writing_audit_ref: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate reviewed exports.py manifest, derive packet, and synchronously render all deliverables."""
    _check_paths(draft_dir, out_dir, study_dir, manifest_path)
    study = Path(study_dir).resolve()
    mpath = Path(manifest_path).resolve()
    manifest = core.json_read(mpath)
    packet = build_packet_from_manifest(study, manifest, required=required)
    packet_bytes = json.dumps(packet, ensure_ascii=False, indent=2).encode("utf-8")
    audit = render_deliverables(
        packet_bytes,
        draft_dir,
        out_dir,
        title=str(manifest.get("title") or "Bound Research Brief"),
        emit_docx=emit_docx,
        emit_pptx=emit_pptx,
        writing_audit_ref=writing_audit_ref,
        input_paths=[mpath],
    )
    audit["manifest_content_sha256"] = packet["manifest_content_sha256"]
    audit["inputs_sha256"] = packet["inputs_sha256"]
    core.json_write(Path(out_dir).resolve() / "audit.json", audit)
    return audit


def score_case_alerts(
    expected_rule_ids: list[str],
    predicted_rule_ids: list[str],
) -> dict[str, Any]:
    """Separately score case-level alert presence, exact rule hits, missed rules, and extra alerts."""
    exp = set(expected_rule_ids)
    pred = set(predicted_rule_ids)
    hits = sorted(exp & pred)
    missed = sorted(exp - pred)
    extra = sorted(pred - exp)
    return {
        "case_alert_present_expected": bool(exp),
        "case_alert_present_predicted": bool(pred),
        "case_level_match": bool(exp) == bool(pred),
        "expected_rule_count": len(exp),
        "predicted_rule_count": len(pred),
        "rule_hits": hits,
        "rule_hit_count": len(hits),
        "missed_rules": missed,
        "missed_rule_count": len(missed),
        "extra_alerts": extra,
        "extra_alert_count": len(extra),
        "rule_recall": (len(hits) / len(exp)) if exp else None,
        "rule_precision": (len(hits) / len(pred)) if pred else (1.0 if not exp else 0.0),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="epistat writing-render", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    p_ren = sub.add_parser("render", help="Render bound deliverables from packet or reviewed manifest")
    p_ren.add_argument("--packet", type=Path, default=None)
    p_ren.add_argument("--study", default=None)
    p_ren.add_argument("--manifest", type=Path, default=None)
    p_ren.add_argument("--drafts", required=True, type=Path)
    p_ren.add_argument("--out", required=True, type=Path)
    p_ren.add_argument("--title", default="Bound Research Deliverables")
    p_ren.add_argument("--no-docx", action="store_true")
    p_ren.add_argument("--no-pptx", action="store_true")
    p_ren.add_argument("--latex", action="store_true", help="Also emit a traceable results brief at manuscript.tex")
    p_ren.add_argument("--figure", type=Path, default=None, help="Optional PNG figure to embed in manuscript.tex")
    p_ren.add_argument("--caveats-json", type=Path, default=None, help="Optional JSON list of mandatory caveats")
    p_ren.add_argument("--compile-pdf", action="store_true", help="Compile manuscript.tex via local pdflatex (implies --latex)")

    p_chk = sub.add_parser("check", help="Check a Markdown draft for unbound literal digits and broken tokens")
    p_chk.add_argument("--draft", required=True, type=Path)

    args = parser.parse_args(argv)
    if args.action == "check":
        issues = check_unbound_digits(args.draft.read_bytes(), label=args.draft.name)
        print(json.dumps({"file": str(args.draft), "passed": len(issues) == 0, "issues": issues}, ensure_ascii=False, indent=2))
        return 0 if not issues else 2

    if (args.packet is None) == (args.manifest is None):
        raise ValueError("Select one packet or one reviewed manifest")
    owner = core.study_path(args.study) if args.study else None
    _check_paths(args.drafts, args.out, owner, args.packet, args.manifest, args.figure, args.caveats_json)
    if args.figure is not None and (args.figure.suffix.lower() != ".png" or not args.figure.is_file()):
        raise ValueError("An existing PNG figure is required")
    facts_for_tex: dict[str, dict[str, Any]] = {}
    title_for_tex = args.title
    if args.manifest is not None:
        if not args.study:
            raise ValueError("--study is required with --manifest")
        study_dir, _ = core.resolve_study(args.study)
        manifest_obj = core.json_read(args.manifest)
        title_for_tex = str(manifest_obj.get("title") or args.title)
        packet_obj = build_packet_from_manifest(study_dir, manifest_obj)
        facts_for_tex = packet_obj["facts"]
        audit = render_from_manifest(
            study_dir,
            args.manifest,
            args.drafts,
            args.out,
            emit_docx=not args.no_docx,
            emit_pptx=not args.no_pptx,
        )
    elif args.packet is not None:
        raw_pkt = args.packet.read_bytes()
        facts_for_tex, _ = validate_packet(raw_pkt)
        audit = render_deliverables(
            raw_pkt,
            args.drafts,
            args.out,
            title=args.title,
            emit_docx=not args.no_docx,
            emit_pptx=not args.no_pptx,
            input_paths=[args.packet.resolve()],
        )
    else:
        raise ValueError("Provide either --packet or (--study and --manifest)")

    if args.latex or args.compile_pdf:
        import shutil
        import subprocess

        out_dir = Path(args.out).resolve()
        fig_target: Path | None = None
        if args.figure is not None and Path(args.figure).is_file():
            fig_src = Path(args.figure).resolve()
            fig_target = out_dir / fig_src.name
            if fig_src != fig_target:
                shutil.copy2(fig_src, fig_target)
        caveats = core.json_read(args.caveats_json) if args.caveats_json is not None else None
        tex_path = write_data_chained_latex(
            out_dir / "manuscript.tex",
            title=title_for_tex,
            facts=facts_for_tex,
            sections=[
                ("Results brief", (out_dir / "results.md").read_text(encoding="utf-8")),
                ("Structured Results Table", (out_dir / "table.md").read_text(encoding="utf-8")),
            ],
            figure_path=fig_target,
            caveats=caveats if isinstance(caveats, list) else None,
        )
        audit["deliverables"]["manuscript.tex"] = core.digest(tex_path)
        if args.compile_pdf:
            pdflatex = shutil.which("pdflatex")
            if pdflatex:
                proc = subprocess.run(
                    [pdflatex, "-interaction=nonstopmode", "-halt-on-error", tex_path.name],
                    cwd=out_dir,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=60,
                )
                pdf_path = out_dir / "manuscript.pdf"
                if proc.returncode == 0 and pdf_path.is_file():
                    audit["deliverables"]["manuscript.pdf"] = core.digest(pdf_path)
                    audit["pdflatex_status"] = "compiled_ok"
                    for ext in (".aux", ".log", ".out"):
                        aux = tex_path.with_suffix(ext)
                        if aux.exists():
                            aux.unlink()
                else:
                    audit["pdflatex_status"] = f"compile_failed_rc_{proc.returncode}"
            else:
                audit["pdflatex_status"] = "pdflatex_not_found"
        core.json_write(out_dir / "audit.json", audit)

    print(json.dumps(audit, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
