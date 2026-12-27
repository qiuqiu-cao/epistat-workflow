"""DOCX authoring worker, executed with the Codex bundled Python only.

The coordinator validates and resolves scientific content before invoking this
worker. No external services or statistical calculations occur here.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


def _font(style, name="Times New Roman", size=11):
    style.font.name = name
    style.font.size = Pt(size)
    style.font.color.rgb = RGBColor(0, 0, 0)
    style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")


def _border(cell, edge, width=5):
    properties = cell._tc.get_or_add_tcPr()
    borders = properties.find(qn("w:tcBorders"))
    if borders is None:
        borders = OxmlElement("w:tcBorders")
        properties.append(borders)
    node = OxmlElement("w:" + edge)
    node.set(qn("w:val"), "single")
    node.set(qn("w:sz"), str(width))
    node.set(qn("w:color"), "D9D9D9")
    borders.append(node)


def _cell_style(cell, *, header=False, numeric=False):
    properties = cell._tc.get_or_add_tcPr()
    padding = OxmlElement("w:tcMar")
    for edge, amount in (("top", 100), ("bottom", 100), ("left", 120), ("right", 120)):
        item = OxmlElement("w:" + edge)
        item.set(qn("w:w"), str(amount))
        item.set(qn("w:type"), "dxa")
        padding.append(item)
    properties.append(padding)
    if header:
        shade = OxmlElement("w:shd")
        shade.set(qn("w:fill"), "D9EAF7")
        properties.append(shade)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    for edge in ("top", "bottom", "left", "right"):
        _border(cell, edge)
    for paragraph in cell.paragraphs:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER if numeric else WD_ALIGN_PARAGRAPH.LEFT
        paragraph.paragraph_format.line_spacing = 1.05
        paragraph.paragraph_format.space_after = Pt(2)
        paragraph.paragraph_format.space_before = Pt(2)
        for run in paragraph.runs:
            run.font.size = Pt(10)
            run.font.color.rgb = RGBColor(0, 0, 0)
            run.bold = header


def _short_value(value):
    value = str(value).strip()
    return len(value) <= 30 and (bool(re.fullmatch(r"[0-9.,+\-\s%\[\]();eE]+", value))
                                 or value in {"NA", "N/A", "Yes", "No"})


def _table_widths(spec):
    """Honor width hints, using spare page width for long header words.

    Narrow cells otherwise split labels such as ``Mechanism`` mid-word in
    Word and LibreOffice. This changes geometry only, never table content.
    The one-inch floor fits an eight/nine-character label at the 10-point
    header font with the explicit cell padding. Wider hints stay intact.
    """
    widths = spec.get("column_widths_inches")
    if not widths:
        weights = [max(10, min(36, max(len(str(row[column])) for row in [spec["columns"], *spec["rows"]])))
                   for column in range(len(spec["columns"]))]
        widths = [6.5 * weight / sum(weights) for weight in weights]
    widths = list(widths)
    if len(widths) != len(spec["columns"]) or any(width <= 0 for width in widths) or sum(widths) > 6.500001:
        raise ValueError("DOCX table widths exceed the usable page width")
    fitted = [max(width, 1.0) if max((len(word) for word in str(label).split()), default=0) >= 8 else width
              for width, label in zip(widths, spec["columns"])]
    return fitted if sum(fitted) <= 6.500001 else widths


def build_document(content, output):
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(1)
    section.left_margin = section.right_margin = Inches(1)
    _font(document.styles["Normal"], size=11)
    document.styles["Normal"].paragraph_format.space_after = Pt(7)
    document.styles["Normal"].paragraph_format.line_spacing = 1.15
    _font(document.styles["Title"], size=20)
    # python-docx's default Word template contains a blue Title bottom rule.
    # Removing it from the style prevents inherited decoration in renderers.
    title_properties = document.styles["Title"].element.find(qn("w:pPr"))
    if title_properties is not None:
        for border in list(title_properties.findall(qn("w:pBdr"))):
            title_properties.remove(border)
    for name in ("Heading 1", "Heading 2"):
        _font(document.styles[name], size=13 if name == "Heading 1" else 11)
        document.styles[name].font.bold = True
        document.styles[name].paragraph_format.space_before = Pt(12)
        document.styles[name].paragraph_format.space_after = Pt(5)
        document.styles[name].paragraph_format.keep_with_next = True
    _font(document.styles["Caption"], size=10)
    document.styles["Caption"].font.italic = False
    document.add_paragraph(content["title"], "Title")
    subtitle = content["document"].get("subtitle", "")
    if subtitle:
        paragraph = document.add_paragraph(subtitle)
        paragraph.runs[0].italic = True
    for item in content["document"]["sections"]:
        heading = document.add_heading(item["heading"], level=1)
        if item.get("page_break"):
            # A standalone break paragraph can overflow a full table page,
            # then apply its break on the next page and leave that page blank.
            heading.paragraph_format.page_break_before = True
        for text in item.get("paragraphs", []):
            document.add_paragraph(text)
        for spec in item.get("tables", []):
            caption = document.add_paragraph(spec.get("caption", ""), "Caption")
            caption.paragraph_format.keep_with_next = True
            table = document.add_table(rows=1, cols=len(spec["columns"]))
            table.autofit = False
            widths = _table_widths(spec)
            for column, width in zip(table.columns, widths):
                column.width = Inches(width)
            for column, label in enumerate(spec["columns"]):
                cell = table.rows[0].cells[column]
                cell.width = Inches(widths[column])
                cell.text = str(label)
                _cell_style(cell, header=True, numeric=all(_short_value(row[column]) for row in spec["rows"]))
            header = OxmlElement("w:tblHeader")
            table.rows[0]._tr.get_or_add_trPr().append(header)
            for values in spec["rows"]:
                row = table.add_row()
                for column, (cell, value) in enumerate(zip(row.cells, values)):
                    cell.width = Inches(widths[column])
                    cell.text = str(value)
                    _cell_style(cell, numeric=_short_value(value))
                no_split = OxmlElement("w:cantSplit")
                row._tr.get_or_add_trPr().append(no_split)
            if spec.get("note"):
                paragraph = document.add_paragraph(spec["note"])
                for run in paragraph.runs:
                    run.font.size = Pt(9)
        for spec in item.get("figures", []):
            paragraph = document.add_paragraph()
            paragraph.paragraph_format.keep_with_next = True
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            width = spec.get("width_inches", 6.0)
            if not 1 <= width <= 6.5:
                raise ValueError("DOCX figure width is outside the usable page range")
            paragraph.add_run().add_picture(spec["absolute_path"], width=Inches(width))
            document.add_paragraph(spec.get("caption", ""), "Caption")
    if content.get("references"):
        document.add_heading("References", level=1)
        for reference in content["references"]:
            paragraph = document.add_paragraph(f"{reference['number']}. {reference['text']}")
            paragraph.paragraph_format.left_indent = Inches(0.22)
            paragraph.paragraph_format.first_line_indent = Inches(-0.22)
            paragraph.paragraph_format.space_after = Pt(5)
            for run in paragraph.runs:
                run.font.size = Pt(10)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    document.core_properties.title = content["title"]
    document.core_properties.subject = content["evidence_class"]
    document.core_properties.author = "EpiStat research"
    document.save(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("content")
    parser.add_argument("output")
    args = parser.parse_args()
    build_document(json.loads(Path(args.content).read_text(encoding="utf-8")), Path(args.output))
