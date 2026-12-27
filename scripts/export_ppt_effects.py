# -*- coding: utf-8 -*-
"""Native PPTX authoring worker bridging epistat reviewed exports with ppt-effects.

Runs under the Codex document runtime Python (python-pptx, Pillow, lxml).
All numeric and citation tokens in resolved_content.json have already been verified
and source-bound by epistat.exports.validate_manifest; no claims are invented here.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Pt

ROOT = Path(__file__).resolve().parents[1]
PPT_EFFECTS = ROOT / ".agents/skills/ppt-effects"
sys.path.insert(0, str(PPT_EFFECTS / "palette-tools/tools"))
sys.path.insert(0, str(PPT_EFFECTS / "template-tools/tools"))
sys.path.insert(0, str(PPT_EFFECTS / "tools"))

import palette as palette_mod  # noqa: E402
import recolor as recolor_mod  # noqa: E402
import fill_template as fill_tpl_mod  # noqa: E402
from headless_render import render_pptx_headless  # noqa: E402

P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
EMU_PX = 9525  # 1280x720 px -> 12192000x6858000 EMU


def px(val: float) -> int:
    return int(round(val * EMU_PX))


def rgb_of(hex6: str) -> RGBColor:
    h = hex6.lstrip("#")
    return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def speaker_notes_for(slide_spec: dict, content: dict) -> str:
    notes: list[str] = []
    for source_id in slide_spec.get("citation_ids") or slide_spec.get("citations") or []:
        mapping = next((c for c in content.get("citation_mapping", []) if c["source_id"] == source_id), None)
        if not mapping:
            continue
        ref = next((r for r in content.get("references", []) if r["number"] == mapping["number"]), None)
        source = next((s for s in content.get("cited_records", []) if s["source_id"] == mapping["canonical_source_id"]), None)
        if not ref:
            raise ValueError(f"Citation missing for {source_id}")
        ev = mapping.get("source_evidence")
        entry = f"[{mapping['number']}] {ref['text']}"
        if source and source.get("url"):
            entry += f"\n{source['url']}"
        if ev:
            entry += f"\nEvidence: {ev.get('path')}; {ev.get('location')}; {ev.get('verification_status', 'unverified')}"
        notes.append(entry)
    for binding in content.get("numbers", []):
        if binding["id"] in (slide_spec.get("numeric_binding_ids") or []):
            run_id = binding.get("run_id") or (binding["path"].split("/")[1] if binding["path"].startswith("runs/") else "local")
            loc = binding.get("pointer") or (json.dumps(binding.get("selector", {}), ensure_ascii=False) + "/" + str(binding.get("field", "")))
            notes.append(f"Result {binding['id']}: run {run_id}; {binding['path']}; {loc}; SHA256 {binding['sha256']}")
    return "\n\n".join(notes)


def prune_pptx_slides(pptx_path: Path, keep_1based: list[int]) -> None:
    """Keep and reorder exact 1-based slides in a PPTX archive cleanly."""
    with zipfile.ZipFile(pptx_path) as zf:
        items = {n: zf.read(n) for n in zf.namelist()}
    pres = etree.fromstring(items["ppt/presentation.xml"])
    rels = etree.fromstring(items["ppt/_rels/presentation.xml.rels"])
    sld_id_lst = pres.find(f"{{{P_NS}}}sldIdLst")
    orig_elems = list(sld_id_lst)
    for el in orig_elems:
        sld_id_lst.remove(el)
    kept_rids = set()
    for idx in keep_1based:
        el = orig_elems[idx - 1]
        sld_id_lst.append(el)
        kept_rids.add(el.get(f"{{{R_NS}}}id"))
    removed_parts = set()
    for rel in list(rels):
        rid = rel.get("Id")
        tgt = rel.get("Target") or ""
        if "slides/slide" in tgt and rid not in kept_rids:
            part = "ppt/" + tgt.replace("../", "").lstrip("/")
            removed_parts.add(part)
            rels.remove(rel)
    ct_xml = etree.fromstring(items["[Content_Types].xml"])
    for ov in list(ct_xml):
        pname = (ov.get("PartName") or "").lstrip("/")
        if pname in removed_parts:
            ct_xml.remove(ov)
    for rp in removed_parts:
        items.pop(rp, None)
        rels_p = f"{os.path.dirname(rp)}/_rels/{os.path.basename(rp)}.rels"
        items.pop(rels_p, None)
    items["ppt/presentation.xml"] = etree.tostring(pres, xml_declaration=True, encoding="UTF-8", standalone=True)
    items["ppt/_rels/presentation.xml.rels"] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8", standalone=True)
    items["[Content_Types].xml"] = etree.tostring(ct_xml, xml_declaration=True, encoding="UTF-8", standalone=True)
    with zipfile.ZipFile(pptx_path, "w", zipfile.ZIP_DEFLATED) as zo:
        for k, b in items.items():
            zo.writestr(k, b)


def add_styled_textbox(slide, text: str, x: float, y: float, w: float, h: float, *,
                       size_pt: float = 20, bold: bool = False, color_hex: str = "1F2E33",
                       font_name: str = "Microsoft YaHei", align=PP_ALIGN.LEFT):
    tb = slide.shapes.add_textbox(px(x), px(y), px(w), px(h))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run()
    run.text = text
    run.font.name = font_name
    run.font.size = Pt(size_pt)
    run.font.bold = bold
    run.font.color.rgb = rgb_of(color_hex)
    return tb


def add_native_table(slide, table_spec: dict, x: float, y: float, w: float, h: float, pal: dict, font_name: str = "Microsoft YaHei"):
    cols = table_spec["columns"]
    rows = table_spec["rows"]
    all_rows = [cols, *rows]
    if len(all_rows) > 10 or len(cols) > 7:
        raise ValueError("Slide table exceeds readable bounds (max 9 data rows, 7 columns)")
    row_h = min(44.0, max(28.0, h / len(all_rows)))
    actual_h = min(h, row_h * len(all_rows))
    shape = slide.shapes.add_table(len(all_rows), len(cols), px(x), px(y), px(w), px(actual_h))
    tbl = shape.table
    primary_rgb = rgb_of(pal["primary"])
    tint_rgb = rgb_of(palette_mod.tint(pal["primary"], 0.90))
    white_rgb = RGBColor(255, 255, 255)
    ink_rgb = RGBColor(31, 46, 51)
    font_sz = 16 if len(cols) <= 4 and len(all_rows) <= 6 else 13.5
    for r_i, row_vals in enumerate(all_rows):
        for c_i, val in enumerate(row_vals):
            cell = tbl.cell(r_i, c_i)
            cell.fill.solid()
            if r_i == 0:
                cell.fill.fore_color.rgb = primary_rgb
            elif r_i % 2 == 1:
                cell.fill.fore_color.rgb = white_rgb
            else:
                cell.fill.fore_color.rgb = tint_rgb
            tf = cell.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.CENTER if c_i > 0 else PP_ALIGN.LEFT
            run = p.add_run()
            run.text = str(val)
            run.font.name = font_name
            run.font.size = Pt(font_sz)
            run.font.bold = r_i == 0
            run.font.color.rgb = white_rgb if r_i == 0 else ink_rgb
    return shape


def build_academic0(content: dict, pres_cfg: dict, output_pptx: Path, tmp_dir: Path) -> int:
    """Compile verified content onto ppt-effects 学术导航0 (dual-axis Morph academic skeleton)."""
    slides = content["slides"]
    n_slides = len(slides)
    if not (1 <= n_slides <= 20):
        raise ValueError("academic0 supports 1 to 20 slides (5 chapters x 4 subpages)")
    pal_name = pres_cfg.get("palette", "academic-blue")
    pal = palette_mod.get(pal_name)
    font_name = pres_cfg.get("font_family", "Microsoft YaHei")
    short_header = pres_cfg.get("short_title") or content["title"][:6]

    src_ref = PPT_EFFECTS / "effects/academic/学术导航0/reference/学术导航0-纵横导航栏-偏学术.pptx"
    staged = tmp_dir / "academic0_recolored.pptx"
    recolor_mod.recolor(str(src_ref), str(staged), pal_name)

    # Group slides into <=5 chapters with <=4 subpages each so Morph highlight matches
    n_chapters = min(5, max(1, math.ceil(n_slides / 4))) if n_slides > 5 else n_slides
    if pres_cfg.get("sections"):
        chap_names = list(pres_cfg["sections"])[:5]
        n_chapters = len(chap_names)
    else:
        chap_names = []
    # Partition n_slides across n_chapters (each <= 4)
    while math.ceil(n_slides / n_chapters) > 4 and n_chapters < 5:
        n_chapters += 1
    base_per = n_slides // n_chapters
    extra = n_slides % n_chapters
    counts = [base_per + (1 if i < extra else 0) for i in range(n_chapters)]

    assignments: list[tuple[int, int]] = []  # (chap_idx 0..4, sub_idx 0..3)
    chap_slides: list[list[dict]] = []
    cursor = 0
    for c_i, cnt in enumerate(counts):
        group = slides[cursor: cursor + cnt]
        chap_slides.append(group)
        for s_i in range(cnt):
            assignments.append((c_i, s_i))
        cursor += cnt

    if not chap_names:
        default_5 = ["研究背景", "方法设计", "核心结果", "稳健分析", "结论展望"]
        for c_i, group in enumerate(chap_slides):
            raw = group[0].get("section") or (default_5[c_i] if c_i < len(default_5) else f"章节{c_i + 1}")
            chap_names.append(raw[:3])
    # Pad to 5 chapters of 3 chars for the 5 left-rail slots
    while len(chap_names) < 5:
        chap_names.append("   ")

    keep_1based = [c_i * 4 + s_i + 1 for (c_i, s_i) in assignments]
    prune_pptx_slides(staged, keep_1based)

    prs = Presentation(str(staged))
    badge_text = "演示研究 · 结论等待正式实验核验" if content["evidence_class"] == "DEMONSTRATION" else "正式研究 · 经独立内容审查"
    card_bg = palette_mod.tint(pal["primary"], 0.92)
    card_edge = palette_mod.tint(pal["primary"], 0.72)

    for idx, (slide, spec, (c_i, s_i)) in enumerate(zip(prs.slides, slides, assignments), 1):
        sub_group = chap_slides[c_i]
        top_labels = [s["title"][:6] for s in sub_group]
        while len(top_labels) < 4:
            top_labels.append("")

        # Update navigation textboxes & remove placeholder rectangles (Rectangle 33..39)
        to_remove = []
        for sh in slide.shapes:
            nm = sh.name
            if nm.startswith("Rectangle "):
                to_remove.append(sh)
            elif nm == "TextBox 13" and sh.has_text_frame:
                for p in sh.text_frame.paragraphs:
                    if p.runs:
                        p.runs[0].text = short_header[:6]
                        for r2 in p.runs[1:]:
                            r2.text = ""
                sh.width = px(480)
            elif nm in ("TextBox 14", "TextBox 15", "TextBox 16", "TextBox 17") and sh.has_text_frame:
                t_idx = int(nm.split()[-1]) - 14
                lbl = top_labels[t_idx]
                for p in sh.text_frame.paragraphs:
                    if p.runs:
                        p.runs[0].text = lbl
                        for r2 in p.runs[1:]:
                            r2.text = ""
            elif nm.startswith("TextBox ") and sh.has_text_frame:
                num = int(nm.split()[-1])
                if 18 <= num <= 32:
                    ch_slot = (num - 18) // 3
                    char_pos = (num - 18) % 3
                    cname = chap_names[ch_slot]
                    ch_val = cname[char_pos] if char_pos < len(cname) else ""
                    for p in sh.text_frame.paragraphs:
                        if p.runs:
                            p.runs[0].text = ch_val
                            for r2 in p.runs[1:]:
                                r2.text = ""
        for sh in to_remove:
            sh._element.getparent().remove(sh._element)

        # Slide Main Heading inside canvas (x=176..1232, y=104..156)
        add_styled_textbox(slide, spec["title"], 176, 102, 1050, 48,
                           size_pt=26, bold=True, color_hex=pal["dark"], font_name=font_name)

        paragraphs = spec.get("paragraphs") or []
        figure = spec.get("figure")
        table = spec.get("table")
        if figure and table:
            raise ValueError(f"Slide {idx}: specify either figure or table per slide")

        content_x = 176.0
        content_y = 162.0
        text_w = 500.0 if figure else 1052.0

        for p_idx, para_text in enumerate(paragraphs):
            est_lines = max(1, math.ceil(len(para_text) / (21 if figure else 44)))
            card_h = max(62.0, min(160.0, est_lines * 30.0 + 24.0))
            if content_y + card_h > 645.0:
                card_h = max(44.0, 645.0 - content_y)
            card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, px(content_x), px(content_y), px(text_w), px(card_h))
            card.fill.solid()
            card.fill.fore_color.rgb = rgb_of(card_bg if p_idx == 0 else "FFFFFF")
            card.line.color.rgb = rgb_of(card_edge)
            card.line.width = Pt(1.0)
            # Accent bar on left of card
            bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, px(content_x), px(content_y + 10), px(5), px(max(16, card_h - 20)))
            bar.fill.solid()
            bar.fill.fore_color.rgb = rgb_of(pal["primary"] if p_idx == 0 else pal["accent"])
            bar.line.fill.background()

            add_styled_textbox(slide, para_text, content_x + 16, content_y + 10, text_w - 28, card_h - 16,
                               size_pt=19 if not figure else 17.5, bold=(p_idx == 0 and len(paragraphs) > 2),
                               color_hex="1F2E33", font_name=font_name)
            content_y += card_h + 12.0

        if figure:
            img_path = Path(figure["absolute_path"])
            from PIL import Image as PILImage
            with PILImage.open(img_path) as im:
                iw, ih = im.size
            box_x, box_y, box_w, box_h = 696.0, 162.0, 532.0, 430.0
            scale = min(box_w / iw, box_h / ih)
            draw_w, draw_h = iw * scale, ih * scale
            draw_x = box_x + (box_w - draw_w) / 2.0
            draw_y = box_y + (box_h - draw_h) / 2.0
            slide.shapes.add_picture(str(img_path), px(draw_x), px(draw_y), width=px(draw_w), height=px(draw_h))
            if figure.get("caption"):
                add_styled_textbox(slide, figure["caption"], box_x, 600.0, box_w, 44.0,
                                   size_pt=14, color_hex="4A5A66", font_name=font_name, align=PP_ALIGN.CENTER)

        if table:
            tbl_top = max(172.0, content_y + 6.0)
            tbl_h = max(140.0, 642.0 - tbl_top)
            add_native_table(slide, table, content_x, tbl_top, 1052.0, tbl_h, pal, font_name=font_name)

        # Footer provenance badge & page counter
        add_styled_textbox(slide, badge_text, 176, 672, 820, 28, size_pt=13, color_hex="5A6872", font_name=font_name)
        add_styled_textbox(slide, f"{idx} / {n_slides}", 1110, 672, 120, 28, size_pt=13,
                           color_hex="5A6872", font_name=font_name, align=PP_ALIGN.RIGHT)
        slide.notes_slide.notes_text_frame.text = speaker_notes_for(spec, content)

    output_pptx.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_pptx))
    return n_slides


def build_nav_template(content: dict, pres_cfg: dict, tpl_id: str, output_pptx: Path, tmp_dir: Path) -> int:
    """Compile verified content onto ppt-effects 学术模板1 (学术蓝-导航栏1..6)."""
    nav_num = int(tpl_id.replace("nav", ""))
    if nav_num not in range(1, 7):
        raise ValueError(f"Unsupported nav template: {tpl_id}")
    slides = content["slides"]
    n_slides = len(slides)
    pal_name = pres_cfg.get("palette", "academic-blue")
    pal = palette_mod.get(pal_name)
    font_name = pres_cfg.get("font_family", "Microsoft YaHei")

    src_tpl = PPT_EFFECTS / f"effects/academic/templates/学术模板1/reference/学术蓝-导航栏{nav_num}-可编辑模板.pptx"
    recolored_tpl = tmp_dir / f"nav{nav_num}_recolored.pptx"
    recolor_mod.recolor(str(src_tpl), str(recolored_tpl), pal_name)

    sections = list(pres_cfg.get("sections") or ["研究背景", "方案设计", "核心结果", "讨论结论"])[:6]
    # Template pools in 学术蓝-导航栏1..6 (23 slides: S01 cover, S06 TOC, S07-S22 content, S23 closing)
    text_pool = [7, 10, 11, 14, 16, 21, 17, 22]
    img_pool = [9, 8, 15, 20, 19, 18, 12, 13]

    keep_slides: list[int] = []
    pages_spec: dict[str, dict] = {}
    post_tables: list[tuple[int, dict]] = []  # (final_1based_idx, table_spec)

    t_cursor = 0
    i_cursor = 0
    for idx, spec in enumerate(slides, 1):
        if idx == 1 and len(slides) >= 3 and not spec.get("figure") and not spec.get("table"):
            tpl_page = 1
            pages_spec[str(tpl_page)] = {
                "is_cover": True,
                "title": spec["title"],
                "subtitle": " | ".join(spec.get("paragraphs") or [])[:80],
                "clear_unused": True,
            }
        elif idx == len(slides) and len(slides) >= 4 and not spec.get("figure") and not spec.get("table") and len(spec.get("paragraphs") or []) <= 2:
            tpl_page = 23
            pages_spec[str(tpl_page)] = {
                "is_cover": True,
                "title": spec["title"],
                "subtitle": " ".join(spec.get("paragraphs") or [])[:80],
                "clear_unused": True,
            }
        elif spec.get("figure"):
            tpl_page = img_pool[i_cursor % len(img_pool)]
            i_cursor += 1
            pages_spec[str(tpl_page)] = {
                "title": spec["title"],
                "texts": list(spec.get("paragraphs") or []),
                "images": [spec["figure"]["absolute_path"]],
                "clear_unused": True,
            }
        else:
            tpl_page = text_pool[t_cursor % len(text_pool)]
            t_cursor += 1
            pages_spec[str(tpl_page)] = {
                "title": spec["title"],
                "texts": [] if spec.get("table") else list(spec.get("paragraphs") or []),
                "clear_unused": True,
            }
            if spec.get("table"):
                post_tables.append((idx, spec))
        keep_slides.append(tpl_page)

    fill_json = tmp_dir / "fill_spec.json"
    fill_payload = {
        "school": pres_cfg.get("school", ""),
        "author": pres_cfg.get("author", ""),
        "advisor": pres_cfg.get("advisor", ""),
        "date": pres_cfg.get("date", ""),
        "sections": sections,
        "nav_offset": 1 if nav_num == 6 else 0,
        "clear_unused_placeholders": True,
        "keep_slides": keep_slides,
        "pages": pages_spec,
    }
    fill_json.write_text(json.dumps(fill_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    filled_pptx = tmp_dir / "filled.pptx"
    fill_tpl_mod.fill(str(recolored_tpl), str(fill_json), str(filled_pptx))

    prs = Presentation(str(filled_pptx))
    badge_text = "演示研究 · 结论等待正式实验核验" if content["evidence_class"] == "DEMONSTRATION" else "正式研究 · 经独立内容审查"
    table_map = dict(post_tables)
    for idx, (slide, spec) in enumerate(zip(prs.slides, slides), 1):
        if idx in table_map:
            paras = spec.get("paragraphs") or []
            y_top = 148.0
            if paras:
                summary = "；".join(paras)
                add_styled_textbox(slide, summary, 88, 132, 1104, 54, size_pt=17, color_hex="1F2E33", font_name=font_name)
                y_top = 196.0
            add_native_table(slide, spec["table"], 88, y_top, 1104, 650.0 - y_top, pal, font_name=font_name)
        add_styled_textbox(slide, f"{badge_text}  |  {idx}/{n_slides}", 68, 686, 1140, 24,
                           size_pt=11.5, color_hex="5A6872", font_name=font_name, align=PP_ALIGN.RIGHT)
        slide.notes_slide.notes_text_frame.text = speaker_notes_for(spec, content)

    output_pptx.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_pptx))
    return n_slides


def main() -> int:
    if len(sys.argv) < 4:
        raise SystemExit("Usage: export_ppt_effects.py <resolved_content.json> <output.pptx> <qa_dir>")
    content_path = Path(sys.argv[1]).resolve()
    output_pptx = Path(sys.argv[2]).resolve()
    qa_dir = Path(sys.argv[3]).resolve()

    content = json.loads(content_path.read_text(encoding="utf-8"))
    pres_cfg = content.get("presentation") or {}
    template = pres_cfg.get("template", "academic0")

    with tempfile.TemporaryDirectory(prefix="epistat_pptfx_") as tmp:
        tmp_dir = Path(tmp)
        if template == "academic0":
            total = build_academic0(content, pres_cfg, output_pptx, tmp_dir)
        elif template in {"nav1", "nav2", "nav3", "nav4", "nav5", "nav6"}:
            total = build_nav_template(content, pres_cfg, template, output_pptx, tmp_dir)
        else:
            raise ValueError(f"Unsupported ppt-effects template '{template}' (choose academic0 or nav1..nav6)")

    render_info = render_pptx_headless(output_pptx, qa_dir, prefix="slide-", dpi=150, sheet_name="contact_sheet.png", project_root=ROOT)
    if len(render_info["rendered_slides"]) != total:
        raise RuntimeError(f"Rendered slide count ({len(render_info['rendered_slides'])}) != expected ({total})")
    print(json.dumps({
        "status": "rendered_awaiting_visual_review",
        "engine": "ppt-effects",
        "template": template,
        "palette": pres_cfg.get("palette", "academic-blue"),
        "slides": total,
        "output": str(output_pptx),
        "contact_sheet": render_info.get("contact_sheet"),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
