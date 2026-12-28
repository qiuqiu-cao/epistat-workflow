"""Native manuscript composition from author-written Markdown and export bindings."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from typing import Any

from . import core, exports, isolation, writing_audit as audit, writing_render as render


def _structure(text: str, primary: list[str]) -> tuple[str, list[dict[str, Any]], list[str], list[str]]:
    """Keep every prose paragraph. Reject unsupported constructs instead of silently losing them."""
    lines = text.splitlines()
    if not lines or not lines[0].startswith("# ") or not lines[0][2:].strip():
        raise ValueError("Start the draft with a single # title")
    title = lines[0][2:].strip()
    sections: list[dict[str, Any]] = []
    headings: list[tuple[int, int, str]] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if re.match(r"^\s*(?:[|>]|~~~|```)|<!--", line):
            raise ValueError(f"L{line_no}: plain prose only. Move tables, code and notes outside the paper.")
        heading = audit.HEADING.match(line)
        if heading:
            if (len(heading[1]) == 1 and line_no != 1) or render.TOKEN.search(line):
                raise ValueError(f"L{line_no}: keep bindings in paragraphs and use a single title")
            if len(heading[1]) > 1:
                headings.append((line_no, len(heading[1]), heading[2]))
            if audit.section_name(heading[2]) == "references":
                raise ValueError("Use cite tokens. References are generated from the bibliography.")
        if render.check_unbound_digits(line.encode()) or "{{{" in line or "}}}" in line:
            raise ValueError(f"L{line_no}: malformed placeholder, external sign/percent or unbound digit")
        if re.search(r"\b(?:TODO|TBD|FIXME)\b|待补|待填|待核实", line, re.I):
            raise ValueError(f"L{line_no}: unfinished draft")
    parts = audit.paragraphs(text)
    missing = [key for key in audit.MOVES if not any(p.section == key for p in parts)]
    if missing:
        raise ValueError("Sections without prose: " + ", ".join(missing))
    if len(primary) not in (2, 3) or len(set(primary)) != len(primary):
        raise ValueError("Use --primary ESTIMATE MCSE or --primary ESTIMATE LOWER UPPER")
    by_section: dict[str, set[str]] = {}
    ids: list[str] = []
    cites: list[str] = []
    aligned = set()
    for p in parts:
        while len(sections) < len(headings) and headings[len(sections)][0] < p.line:
            _, level, heading_text = headings[len(sections)]
            sections.append({"heading": heading_text, "paragraphs": []})
        if not sections:
            raise ValueError(f"L{p.line}: put prose under a section heading")
        if any(render.numeric_modifier(p.text, match) for match in render.TOKEN.finditer(p.text)):
            raise ValueError(f"L{p.line}: external sign/percent applied across a line break")
        sections[-1]["paragraphs"].append(p.text)
        numbers = p.keys("number")
        by_section.setdefault(p.section, set()).update(numbers)
        ids.extend(numbers)
        cites.extend(p.keys("cite"))
        ordered = [key for key in numbers if key in primary]
        if ordered:
            if ordered != primary and p.section in {"abstract", "results"} and len(ordered) >= 2:
                raise ValueError(f"L{p.line}: verify primary estimate and uncertainty order")
            if ordered == primary:
                aligned.add(p.section)
    for i, (line_no, level, _) in enumerate(headings):
        if i >= len(sections) or (not sections[i]["paragraphs"] and headings[i + 1][1] <= level):
            raise ValueError(f"L{line_no}: empty section")
    for name in ("results", "abstract"):
        if name not in aligned:
            raise ValueError(f"{name}: report the primary estimate and its uncertainty together in the specified order")
    for name in ("abstract", "discussion", "conclusion"):
        extra = by_section.get(name, set()) - by_section["results"] - by_section["methods"]
        if extra:
            raise ValueError(f"{name}: numbers absent from methods/results: {sorted(extra)}")
    return title, sections, list(dict.fromkeys(ids)), list(dict.fromkeys(cites))


def _input(study: Path, name: str) -> Path:
    if not isinstance(name, str) or not name or "\\" in name or ":" in name or ".." in name.split("/") or name.startswith("/"):
        raise ValueError(f"Expected a study-relative path: {name!r}")
    path = exports._local(study, name)
    if path.is_relative_to(study / "data" / "raw") or path.relative_to(study).as_posix() != name:
        raise ValueError(f"Raw data or noncanonical manuscript input: {name}")
    return path


def _candidate(study: Path, draft: str, bindings: str, design: str, primary: list[str]) -> tuple[dict, dict]:
    draft_raw, source_raw = (_input(study, key).read_bytes() for key in (draft, bindings))
    source = json.loads(source_raw.decode("utf-8-sig"), object_pairs_hook=render._unique_object)
    if not isinstance(source, dict) or source.get("study_id") != study.name or source.get("schema_version") != 1:
        raise ValueError("Binding catalog schema or study mismatch")
    text = draft_raw.decode("utf-8-sig")
    title, sections, ids, cites = _structure(text, primary)
    numbers = source["numbers"]
    if not isinstance(numbers, list) or len({row["id"] for row in numbers}) != len(numbers):
        raise ValueError("Expected a list of uniquely named numeric bindings")
    by_id = {row["id"]: row for row in numbers}
    unknown = set(ids) - by_id.keys()
    if unknown:
        raise ValueError(f"Unknown numbers: {sorted(unknown)}")
    # Compare co-reported estimates with their own uncertainty, not an adjacent model's interval.
    def origin(key: str) -> tuple:
        item = by_id[key]
        return (item["path"], item.get("selector"), item.get("pointer", "").rpartition("/")[0])

    if any(origin(key) != origin(primary[0]) for key in primary[1:]):
        raise ValueError("Primary estimate and uncertainty must refer to the same result record")
    runs: dict[str, dict] = {}
    for key in ids:
        name = by_id[key]["path"]
        path = _input(study, name)
        if not name.startswith("runs/") or len(path.relative_to(study).parts) < 3:
            raise ValueError(f"{key}: manuscript numbers need a run/file/field binding")
        run_id = name.split("/")[1]
        if run_id not in runs:
            runs[run_id] = core.json_read(_input(study, f"runs/{run_id}/manifest.json"))
        run = runs[run_id]
        if run.get("run_id", run_id) != run_id:
            raise ValueError(f"{key}: run ID mismatch")
        signature = run.get("signature", {})
        if (source.get("evidence_class") == "FORMAL" and signature.get("profile") == "formal"
                and (not source.get("formal_review_id")
                     or signature.get("inputs", {}).get("formal_review_id") != source["formal_review_id"])):
            raise ValueError(f"{key}: formal run and plan review ID mismatch")
    evidence = source.get("citation_evidence", {})
    for key in cites:
        item = evidence.get(key, {})
        if (key not in source.get("citations", []) or not render._nonblank(item.get("location"))
                or not render._nonblank(item.get("verification_status"))):
            raise ValueError(f"{key}: declare citation, evidence location and actual verification status")
        _input(study, item["path"])
    _input(study, source.get("bibliography", "literature/combined_records.json"))
    # Whitelist fields. Never copy a prior review, old text, slide claims or previous citation numbering.
    item_keys = ("schema_version", "study_id", "evidence_class", "formal_review_id", "bibliography")
    candidate = {key: source[key] for key in item_keys if key in source}
    inputs = list(source["inputs"])
    for key, data in ((draft, draft_raw), (bindings, source_raw)):
        if not any(i["path"] == key for i in inputs):
            inputs.append({"path": key, "sha256": render.digest_bytes(data)})
    report = audit.diagnose(text, design)
    for p in audit.paragraphs(text):
        if p.section not in {"abstract", "results"} or not set(primary) <= set(p.keys("number")):
            continue
        pairs = report["read_across"]
        entry = next(item for item in pairs if item["section"] == p.section)
        if p.section == "results":
            entry.update(line=p.line, text=p.text, label="主结果段")
        elif not any(item["line"] == p.line for item in pairs):
            pairs.insert(pairs.index(entry), {"section": "abstract_result", "label": "摘要主结果",
                                               "line": p.line, "text": p.text})
    candidate.update(title=title, document={"sections": sections}, inputs=inputs,
                     numbers=[by_id[key] for key in ids], citations=cites,
                     citation_evidence={key: evidence[key] for key in cites},
                     manuscript={"source": draft, "bindings": bindings, "design": design, "primary": primary})
    return candidate, report


def prepare(study: Path, draft: str, bindings: str, design: str, primary: list[str], *, write: bool = False) -> dict:
    """Compile a draft for review. Existing export validation remains the only export entry point."""
    study = study.resolve()
    candidate, report = _candidate(study, draft, bindings, design, primary)
    resolved = exports.preview_manuscript(study, candidate)
    numbers = {item["id"]: item for item in resolved["numbers"]}
    if any(item.get("scale", 1) <= 0 for item in numbers.values()):
        raise ValueError("Numeric display scale must be positive in a manuscript")
    estimate, *bounds = [numbers[key]["value"] for key in primary]
    scales = [numbers[key].get("scale", 1) * (100 if numbers[key].get("format", "").endswith("%") else 1)
              for key in primary]
    if len(set(scales)) != 1 or scales[0] <= 0:
        raise ValueError("Verify display scale for the primary estimate and uncertainty")
    if (len(bounds) == 2 and not bounds[0] <= estimate <= bounds[1]) or (len(bounds) == 1 and bounds[0] < 0):
        raise ValueError("Primary estimate and uncertainty are inconsistent. Verify the selected fields.")
    lines = [f"# {candidate['title']}", "", f"> {candidate['evidence_class']} · UNVERIFIED · 待独立审阅"]
    for section in resolved["document"]["sections"]:
        lines += ["", "## " + section["heading"]]
        for para in section["paragraphs"]:
            lines += ["", para]
    if resolved["cited_records"]:
        lines += ["", "## References", ""]
        lines += [f"{i}. {exports.vancouver(record)}" for i, record in enumerate(resolved["cited_records"], 1)]
    preview = "\n".join(lines) + "\n"
    report.update(content_sha256=resolved["content_sha256"], evidence_class=candidate["evidence_class"],
                  inputs=resolved["inputs"], numbers=numbers, primary=primary,
                  citations=[{"source_id": row["source_id"], "locator": row["source_evidence"],
                              "assessment": "requires_claim_review"} for row in resolved["citation_mapping"]])
    references = {row["source_id"]: row["number"] for row in resolved["citation_mapping"]}

    def display(token: re.Match[str]) -> str:
        kind, key = token.groups()
        return numbers[key]["displayed"] if kind == "number" else f"[{references[key]}]"

    for entry in report["read_across"]:
        entry["text"] = render.TOKEN.sub(display, entry["text"])
    for entry in report["outline"]:
        entry["lead"] = render.TOKEN.sub(display, entry["lead"])
    if write:
        out = study / "workflow" / "manuscript"
        if out.resolve() != out or not out.resolve().is_relative_to(study):
            raise ValueError("Refusing redirected manuscript output")
        prior = out / "candidate.json"
        if prior.is_file() and "review" in core.json_read(prior):
            raise ValueError("Preserve signed reviews separately before rebuilding the candidate")
        payloads = {"preview.md": preview.encode(), "review.md": audit.report_text(report).encode()}
        for name, obj in (("candidate.json", candidate), ("trace.json", report)):
            payloads[name] = (json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
        render._publish(out, payloads, [study / name for name in resolved["inputs"]])
    return {"preview": preview, "report": report, "candidate": candidate}


def main(argv: list[str] | None = None) -> int:
    cli = argparse.ArgumentParser(prog="epistat manuscript", description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    plan = actions.add_parser("plan", help="Show the authoring sequence for a study design")
    diagnose = actions.add_parser("diagnose", help="Reverse-outline a local English or Chinese Markdown draft")
    diagnose.add_argument("draft", type=Path)
    diagnose.add_argument("--against", type=Path, help="Compare numbers and references with the pre-edit text")
    diagnose.add_argument("--json", action="store_true")
    build = actions.add_parser("prepare", help="Prepare an unsigned manuscript from study-relative inputs")
    build.add_argument("study")
    build.add_argument("--draft", default="manuscript/paper.md")
    build.add_argument("--bindings", default="manuscript/export_manifest.json")
    build.add_argument("--primary", nargs="+", required=True, help="ESTIMATE MCSE or ESTIMATE LOWER UPPER")
    build.add_argument("--write", action="store_true", help="Refresh the study's workflow/manuscript review files")
    evidence = actions.add_parser("evidence", help="Trace reviewed dry experiments or check a returned local draft")
    evidence.add_argument("study")
    evidence.add_argument("--draft", type=Path, help="Returned UTF-8 Markdown or text")
    evidence.add_argument("--against", type=Path, help="Original local text to compare")
    evidence.add_argument("--json", action="store_true")
    workshop = actions.add_parser("workshop", help="Plan and review a local paper without writing or sending text")
    workshop.add_argument("study")
    workshop.add_argument("--draft", help="Study-relative manuscript/*.md or .txt")
    workshop.add_argument("--against", help="Prior local draft in the same study")
    workshop.add_argument("--notes", help="Current study-relative manuscript/*.json declarations")
    workshop.add_argument("--prior-notes", help="Notes pinned to --against")
    output = workshop.add_mutually_exclusive_group()
    output.add_argument("--seed", action="store_true", help="Print an unfilled notes template for this exact draft")
    output.add_argument("--json", action="store_true")
    for cmd in (plan, diagnose, build, evidence, workshop):
        cmd.add_argument("--design", choices=list(audit.DESIGNS), required=cmd is build, default=audit.DEFAULT_DESIGN)
    args = cli.parse_args(argv)
    try:
        if args.action == "plan":
            print(audit.brief(args.design))
        elif args.action == "workshop":
            from . import paper_workshop
            report = paper_workshop.workshop(args.study, design=args.design, draft=args.draft,
                                             against=args.against, notes=args.notes,
                                             prior_notes=args.prior_notes, seed=args.seed)
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
                  if args.json or args.seed else paper_workshop.render(report))
            return int(not args.seed and report["revision_needed"])
        elif args.action == "evidence":
            from . import paper_evidence
            study = core.study_path(args.study)
            if study.resolve() != study.absolute():
                raise ValueError("Refusing redirected study path")
            isolation.check_io(core.ROOT, study, args.draft, args.against)
            if args.against and not args.draft:
                raise ValueError("--against requires --draft")
            original = args.against.read_text(encoding="utf-8-sig") if args.against else None
            draft = args.draft.read_text(encoding="utf-8-sig") if args.draft else None
            packet = paper_evidence.evidence(study, draft=draft, original=original, design=args.design)
            print(json.dumps(packet, ensure_ascii=False, indent=2, allow_nan=False)
                  if args.json else paper_evidence.summary(packet))
            if packet["status"] != "exploratory_only":
                return 1
            if draft is not None:
                review = packet["readback"]
                return int(any(r["code"] in audit.RECHECK_CHANGES for r in review["issues"])
                           or any(r["check"] not in ("check_context", "check_source_passage")
                                  for r in review["checks"]))
        elif args.action == "diagnose":
            isolation.check_io(core.ROOT, args.draft, args.against)
            original = args.against.read_text(encoding="utf-8-sig") if args.against else None
            report = audit.diagnose(args.draft.read_text(encoding="utf-8-sig"), args.design, original=original)
            print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else audit.report_text(report))
            if any(row["code"] in audit.RECHECK_CHANGES for row in report["issues"]):
                return 1
        else:
            study = core.study_path(args.study)
            if study.resolve() != study.absolute():
                raise ValueError("Refusing redirected study path")
            study, _ = core.resolve_study(args.study)
            result = prepare(study, args.draft, args.bindings, args.design, args.primary, write=args.write)
            if args.write:
                print(study / "workflow/manuscript", "UNVERIFIED", result["report"]["content_sha256"])
            else:
                print(result["preview"], audit.report_text(result["report"]), sep="\n")
    except (ValueError, KeyError, TypeError, OSError, AttributeError) as exc:
        cli.error(str(exc))
    return 0
