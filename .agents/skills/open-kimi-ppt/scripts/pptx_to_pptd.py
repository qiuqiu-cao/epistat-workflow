#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline CLI Reverse Decompiler: Convert `.pptx` -> Editable `.pptd` (v2) Project.

Bridges the missing CLI `.pptx -> .pptd` step in `open-kimi-ppt` using the
workspace document Python runtime (`python-pptx` + `PyYAML`, zero cloud calls).
Respects PPTD v2 invariants (`reference/pptd.md`):
- Self-contained directory (`<name>.pptd` + `pages/*.page` + `media/*`).
- `shape` elements carry no inline text; shape text is emitted as a paired `text` element above it.
- Table `columnWidths` and `rowHeights` are normalized ratios summing strictly to 1.0.
"""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re
import sys
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = SKILL_DIR.parents[2]
CFG_PATH = REPO_ROOT / "config" / "tool_runtime.json"
if CFG_PATH.is_file():
    try:
        _cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
        _pydeps = Path(_cfg.get("doc_pydeps") or (REPO_ROOT / ".tools" / "doc-pydeps"))
        if _pydeps.is_dir() and str(_pydeps) not in sys.path:
            sys.path.insert(0, str(_pydeps))
    except OSError:
        pass

import yaml  # noqa: E402
from pptx import Presentation  # noqa: E402
from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE  # noqa: E402
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN  # noqa: E402


SHAPE_MAP = {
    MSO_SHAPE.RECTANGLE: "rect",
    MSO_SHAPE.ROUNDED_RECTANGLE: "roundRect",
    MSO_SHAPE.OVAL: "ellipse",
    MSO_SHAPE.ISOSCELES_TRIANGLE: "triangle",
    MSO_SHAPE.DIAMOND: "diamond",
    MSO_SHAPE.RIGHT_ARROW: "rightArrow",
    MSO_SHAPE.CHEVRON: "chevron",
    MSO_SHAPE.PENTAGON: "homePlate",
    MSO_SHAPE.DONUT: "donut",
}

HALIGN_MAP = {
    PP_ALIGN.LEFT: "left",
    PP_ALIGN.CENTER: "center",
    PP_ALIGN.RIGHT: "right",
    PP_ALIGN.JUSTIFY: "justify",
    PP_ALIGN.DISTRIBUTE: "distributed",
}

VALIGN_MAP = {
    MSO_ANCHOR.TOP: "top",
    MSO_ANCHOR.MIDDLE: "middle",
    MSO_ANCHOR.BOTTOM: "bottom",
}


def _rgb_hex(color_format) -> str | None:
    try:
        if color_format and color_format.type is not None and color_format.rgb is not None:
            return f"#{str(color_format.rgb)}"
    except Exception:
        return None
    return None


def _fill_dict(fill) -> dict[str, Any] | None:
    try:
        if fill.type == 1:  # MSO_FILL.SOLID
            hx = _rgb_hex(fill.fore_color)
            if hx:
                return {"type": "solid", "color": hx}
    except Exception:
        return None
    return None


def _border_dict(line) -> dict[str, Any] | None:
    try:
        hx = _rgb_hex(line.color)
        w_pt = float(line.width.pt) if line.width else 0.0
        if hx and w_pt > 0:
            return {"style": "solid", "width": round(max(0.5, w_pt), 2), "color": hx}
    except Exception:
        return None
    return None


def _normalize_ratios(vals: list[float]) -> list[float]:
    if not vals:
        return []
    tot = sum(vals)
    if tot <= 0:
        eq = round(1.0 / len(vals), 4)
        out = [eq] * (len(vals) - 1)
        out.append(round(1.0 - sum(out), 4))
        return out
    out = [round(v / tot, 4) for v in vals[:-1]]
    rem = round(1.0 - sum(out), 4)
    if rem <= 0:
        eq = round(1.0 / len(vals), 4)
        out = [eq] * (len(vals) - 1)
        rem = round(1.0 - sum(out), 4)
    out.append(rem)
    return out


def _extract_rich_text(tf, scale: float) -> tuple[str, dict[str, Any]]:
    paras_html: list[str] = []
    first_size: float | None = None
    first_color: str | None = None
    first_bold = False
    first_halign = "left"

    for p_idx, p in enumerate(tf.paragraphs):
        raw_p_txt = "".join(r.text for r in p.runs) if p.runs else p.text
        if not raw_p_txt.strip() and len(tf.paragraphs) > 1:
            continue
        p_align = HALIGN_MAP.get(p.alignment, "left")
        if p_idx == 0:
            first_halign = p_align

        run_chunks: list[str] = []
        if p.runs:
            for r in p.runs:
                if not r.text:
                    continue
                esc_t = html.escape(r.text)
                r_col = _rgb_hex(r.font.color)
                r_sz = round(float(r.font.size.pt) * scale, 1) if r.font.size else None
                r_bold = bool(r.font.bold)
                if first_size is None and r_sz:
                    first_size = r_sz
                if first_color is None and r_col:
                    first_color = r_col
                if p_idx == 0 and r_bold:
                    first_bold = True

                styles = []
                if r_col:
                    styles.append(f"color:{r_col}")
                if r_sz:
                    styles.append(f"font-size:{int(round(r_sz))}px")
                chunk = f"<strong>{esc_t}</strong>" if r_bold else esc_t
                if styles:
                    chunk = f'<span style="{"; ".join(styles)}">{chunk}</span>'
                run_chunks.append(chunk)
        else:
            run_chunks.append(html.escape(raw_p_txt))

        p_style = f' style="text-align:{p_align}"' if p_align != "left" else ""
        paras_html.append(f"<p{p_style}>{''.join(run_chunks)}</p>")

    valign = VALIGN_MAP.get(tf.vertical_anchor, "top")
    meta: dict[str, Any] = {
        "align": [first_halign, valign],
        "wrap": bool(tf.word_wrap) if tf.word_wrap is not None else True,
        "lineHeight": 1.25,
    }
    if first_size:
        meta["fontSize"] = max(9, int(round(first_size)))
    if first_color:
        meta["color"] = first_color
    if first_bold:
        meta["bold"] = True
    return "\n".join(paras_html), meta


def decompile_pptx_to_pptd(pptx_path: Path, out_dir: Path, target_width: int = 960) -> dict[str, Any]:
    prs = Presentation(str(pptx_path))
    sw_emu = int(prs.slide_width)
    sh_emu = int(prs.slide_height)
    target_h = int(round(target_width * (sh_emu / sw_emu)))
    emu_to_px = target_width / float(sw_emu)
    # PowerPoint 16:9 standard is 960x540 pt (12192000 / 12700 = 960) or 720pt height
    pt_scale = target_width / (sw_emu / 12700.0)

    out_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = out_dir / "pages"
    media_dir = out_dir / "media"
    pages_dir.mkdir(parents=True, exist_ok=True)
    media_dir.mkdir(parents=True, exist_ok=True)

    page_rels: list[str] = []
    total_elements = 0
    media_count = 0

    def iter_shapes(shapes):
        for s in shapes:
            if s.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from iter_shapes(s.shapes)
            else:
                yield s

    for s_idx, slide in enumerate(prs.slides, start=1):
        elements: list[dict[str, Any]] = []
        bg_fill = _fill_dict(slide.background.fill) or {"type": "solid", "color": "#FFFFFF"}

        for sh_i, sh in enumerate(iter_shapes(slide.shapes), start=1):
            x = round(float(sh.left or 0) * emu_to_px, 1)
            y = round(float(sh.top or 0) * emu_to_px, 1)
            w = max(2.0, round(float(sh.width or 0) * emu_to_px, 1))
            h = max(2.0, round(float(sh.height or 0) * emu_to_px, 1))
            bounds = [x, y, w, h]
            eid_base = f"s{s_idx:02d}_el{sh_i:03d}"

            # 1. Picture
            if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
                img = sh.image
                ext = (img.ext or "png").lower()
                if ext not in ("png", "jpg", "jpeg", "gif", "svg"):
                    ext = "png"
                m_name = f"slide{s_idx:02d}_img{sh_i:02d}.{ext}"
                (media_dir / m_name).write_bytes(img.blob)
                media_count += 1
                elements.append(
                    {
                        "elementId": eid_base,
                        "elementType": "image",
                        "bounds": bounds,
                        "src": f"media/{m_name}",
                        "fit": {"mode": "contain"},
                    }
                )
                continue

            # 2. Table
            if getattr(sh, "has_table", False):
                tbl = sh.table
                col_w = _normalize_ratios([float(c.width) for c in tbl.columns])
                row_h = _normalize_ratios([float(r.height) for r in tbl.rows])
                rows_data: list[list[dict[str, Any]]] = []
                for r_obj in tbl.rows:
                    r_cells: list[dict[str, Any]] = []
                    for cell in r_obj.cells:
                        if getattr(cell, "is_spanned", False):
                            continue
                        c_dict: dict[str, Any] = {"text": cell.text.strip()}
                        cf = _fill_dict(cell.fill)
                        if cf:
                            c_dict["fill"] = cf
                        if getattr(cell, "span_height", 1) > 1:
                            c_dict["rowSpan"] = int(cell.span_height)
                        if getattr(cell, "span_width", 1) > 1:
                            c_dict["colSpan"] = int(cell.span_width)
                        r_cells.append(c_dict)
                    rows_data.append(r_cells)
                elements.append(
                    {
                        "elementId": eid_base,
                        "elementType": "table",
                        "bounds": bounds,
                        "columnWidths": col_w,
                        "rowHeights": row_h,
                        "style": "$default",
                        "rows": rows_data,
                    }
                )
                continue

            # 3. Shape + Optional Text
            fill_d = _fill_dict(sh.fill) if hasattr(sh, "fill") else None
            bdr_d = _border_dict(sh.line) if hasattr(sh, "line") else None
            has_txt = bool(getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip())

            # Full-bleed background rectangle Optimization
            if (
                not has_txt
                and fill_d
                and x <= 2
                and y <= 2
                and w >= target_width - 4
                and h >= target_h - 4
                and len(elements) == 0
            ):
                bg_fill = fill_d
                continue

            if fill_d or bdr_d or sh.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE:
                sname = "rect"
                try:
                    sname = SHAPE_MAP.get(sh.auto_shape_type, "rect")
                except Exception:
                    sname = "rect"
                sh_el: dict[str, Any] = {
                    "elementId": eid_base,
                    "elementType": "shape",
                    "bounds": bounds,
                    "shapeName": sname,
                }
                if fill_d:
                    sh_el["fill"] = fill_d
                if bdr_d:
                    sh_el["border"] = bdr_d
                if fill_d or bdr_d:
                    elements.append(sh_el)

            if has_txt:
                rich_html, t_meta = _extract_rich_text(sh.text_frame, pt_scale)
                if rich_html.strip():
                    elements.append(
                        {
                            "elementId": f"{eid_base}_txt",
                            "elementType": "text",
                            "bounds": bounds,
                            "content": {
                                **t_meta,
                                "fontFamily": "Microsoft YaHei",
                                "text": rich_html,
                            },
                        }
                    )

        page_obj: dict[str, Any] = {
            "pageType": "cover" if s_idx == 1 else ("final" if s_idx == len(prs.slides) else "content"),
            "background": bg_fill,
            "elements": elements,
        }
        try:
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
                page_obj["notes"] = slide.notes_slide.notes_text_frame.text.strip()
        except Exception:
            pass

        p_rel = f"pages/{s_idx:02d}_slide.page"
        (out_dir / p_rel).write_text(
            yaml.safe_dump(page_obj, allow_unicode=True, sort_keys=False, width=120),
            encoding="utf-8",
        )
        page_rels.append(p_rel)
        total_elements += len(elements)

    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", pptx_path.stem).strip("_") or "deck"
    manifest_obj = {
        "version": "v2",
        "title": pptx_path.stem,
        "size": [target_width, target_h],
        "theme": {
            "colors": {
                "primary": "#09192F",
                "accent": "#22D3EE",
                "gold": "#F59E0B",
                "text": "#0F1C2E",
            },
            "textStyles": {
                "title": {"fontSize": 26, "bold": True, "color": "$primary", "fontFamily": "Microsoft YaHei"},
                "body": {"fontSize": 14, "color": "$text", "lineHeight": 1.35, "fontFamily": "Microsoft YaHei"},
            },
            "tableStyles": {
                "default": {
                    "firstRowStyle": {"fill": {"type": "solid", "color": "$primary"}, "color": "#FFFFFF", "bold": True},
                    "bodyStyles": [
                        {"fill": {"type": "solid", "color": "#FFFFFF"}},
                        {"fill": {"type": "solid", "color": "#F1F5F9"}},
                    ],
                }
            },
        },
        "pages": page_rels,
    }
    manifest_path = out_dir / f"{slug}.pptd"
    manifest_path.write_text(
        yaml.safe_dump(manifest_obj, allow_unicode=True, sort_keys=False, width=120),
        encoding="utf-8",
    )
    return {
        "status": "ok",
        "source_pptx": str(pptx_path.resolve()),
        "pptd_manifest": str(manifest_path.resolve()),
        "size": [target_width, target_h],
        "slides_decompiled": len(page_rels),
        "total_elements": total_elements,
        "media_extracted": media_count,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Reverse decompile a .pptx file into an editable .pptd (v2) project.")
    ap.add_argument("pptx", type=Path, help="Source .pptx file")
    ap.add_argument("-o", "--output-dir", type=Path, required=True, help="Destination PPTD project folder")
    ap.add_argument("--width", type=int, default=960, help="PPTD canvas width in px (default: 960 for 16:9)")
    args = ap.parse_args()
    res = decompile_pptx_to_pptd(args.pptx, args.output_dir, target_width=args.width)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
