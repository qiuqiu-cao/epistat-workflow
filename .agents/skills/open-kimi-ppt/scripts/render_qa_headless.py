#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-Chrome Offline Visual QA for `open-kimi-ppt`: `.pptd -> .pptx -> PNG + Contact Sheet`.

Uses the local patched WASM exporter (`export_pptx.py`) followed by the workspace
LibreOfficePortable + Poppler headless renderer (`ppt-effects/tools/headless_render.py`).
Requires zero background debug browsers and zero global npm packages.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

SKILL_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = SKILL_DIR.parents[2]
PPT_EFFECTS_TOOLS = REPO_ROOT / ".agents" / "skills" / "ppt-effects" / "tools"
DOC_PYDEPS = REPO_ROOT / ".tools" / "doc-pydeps"

for p in (DOC_PYDEPS, SKILL_DIR / "scripts", PPT_EFFECTS_TOOLS):
    if p.is_dir() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import export_pptx  # noqa: E402
from headless_render import render_pptx_headless  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Export .pptd to .pptx offline and render headless PNG QA sheet.")
    ap.add_argument("input", type=Path, help=".pptd manifest or project folder")
    ap.add_argument("-o", "--output-pptx", type=Path, help="Output .pptx path (default: beside .pptd)")
    ap.add_argument("--qa-dir", type=Path, help="Output directory for PNG slides & contact_sheet.png")
    ap.add_argument("--dpi", type=int, default=150, help="Render DPI (default: 150)")
    ap.add_argument("--transition", choices=("fade", "none"), default="fade")
    args = ap.parse_args()

    manifest = export_pptx.find_manifest(args.input)
    out_pptx = args.output_pptx or manifest.with_suffix(".pptx")
    qa_dir = args.qa_dir or (manifest.parent / ".qa-headless")

    exp_summary = export_pptx.export_pptx(
        manifest,
        out_pptx,
        transition=args.transition,
        embed_fonts=False,
        force=True,
        prefer_local=True,
    )
    render_summary = render_pptx_headless(
        out_pptx,
        qa_dir,
        prefix="pptd_slide_",
        dpi=args.dpi,
        sheet_name="contact_sheet.png",
        project_root=REPO_ROOT,
    )
    print(
        json.dumps(
            {
                "status": "ok",
                "manifest": str(manifest),
                "pptx": str(out_pptx),
                "export": exp_summary,
                "qa_render": render_summary,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
