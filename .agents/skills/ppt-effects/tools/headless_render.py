# -*- coding: utf-8 -*-
"""Headless PPTX -> PNG + contact sheet renderer using project LibreOffice Portable + Poppler.

Replaces desktop PowerPoint COM requirement so slide rendering works deterministically
in headless, server, and CI environments without modal GUI popups.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

LIB_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = LIB_ROOT.parents[2]


def resolve_render_tools(project_root: Path = PROJECT_ROOT) -> tuple[Path, Path]:
    """Locate soffice (.com/.exe) and pdftoppm.exe from config/tool_runtime.json or local .tools."""
    soffice = None
    poppler_bin = None
    cfg_path = project_root / "config/tool_runtime.json"
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if cfg.get("soffice"):
                cand = Path(cfg["soffice"])
                soffice = cand.with_suffix(".com") if cand.with_suffix(".com").is_file() else cand
            if cfg.get("poppler_bin"):
                poppler_bin = Path(cfg["poppler_bin"])
        except Exception:
            pass
    if not soffice or not soffice.is_file():
        local_lo = project_root / ".tools/LibreOfficePortable/App/libreoffice/program/soffice.com"
        if not local_lo.is_file():
            local_lo = local_lo.with_suffix(".exe")
        soffice = local_lo
    if not soffice.is_file():
        raise FileNotFoundError(f"LibreOffice headless binary not found: {soffice}")
    pdftoppm = (poppler_bin / ("pdftoppm.exe" if os.name == "nt" else "pdftoppm")) if poppler_bin else None
    if not pdftoppm or not pdftoppm.is_file():
        which_ppm = shutil.which("pdftoppm")
        if which_ppm:
            pdftoppm = Path(which_ppm)
    if not pdftoppm or not pdftoppm.is_file():
        raise FileNotFoundError("Poppler pdftoppm executable not found in tool_runtime.json or PATH")
    return soffice, pdftoppm


def build_contact_sheet(png_paths: list[Path], out_path: Path, cols: int = 3, cell_w: int = 640, cell_h: int = 360) -> Path | None:
    from PIL import Image, ImageDraw

    valid = [p for p in png_paths if p.is_file()]
    if not valid:
        return None
    cols = max(1, min(cols, len(valid)))
    rows = (len(valid) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell_w, rows * (cell_h + 24)), (24, 28, 34))
    draw = ImageDraw.Draw(sheet)
    for idx, img_path in enumerate(valid):
        with Image.open(img_path) as im:
            rgb = im.convert("RGB").resize((cell_w, cell_h))
        x = (idx % cols) * cell_w
        y = (idx // cols) * (cell_h + 24)
        sheet.paste(rgb, (x, y))
        draw.text((x + 8, y + cell_h + 4), img_path.stem, fill=(225, 230, 235))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return out_path


def render_pptx_headless(
    pptx_path: str | Path,
    out_dir: str | Path,
    *,
    pages: list[int] | None = None,
    prefix: str = "slide-",
    dpi: int = 150,
    sheet_name: str = "contact_sheet.png",
    project_root: Path = PROJECT_ROOT,
) -> dict:
    pptx = Path(pptx_path).resolve()
    if not pptx.is_file():
        raise FileNotFoundError(f"PPTX not found: {pptx}")
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    soffice, pdftoppm = resolve_render_tools(project_root)

    with tempfile.TemporaryDirectory(prefix="epistat_lo_") as tmp:
        tmp_path = Path(tmp)
        profile_uri = (tmp_path / "lo_profile").as_uri()
        pdf_dir = tmp_path / "pdf"
        pdf_dir.mkdir(parents=True, exist_ok=True)
        # Copy input with ASCII filename so LibreOffice CLI never chokes on CJK temp paths
        staged_pptx = tmp_path / "deck.pptx"
        shutil.copy2(pptx, staged_pptx)

        env = os.environ.copy()
        env["PATH"] = os.pathsep.join([str(soffice.parent), str(pdftoppm.parent), env.get("PATH", "")])
        lo_cmd = [
            str(soffice),
            f"-env:UserInstallation={profile_uri}",
            "--headless",
            "--norestore",
            "--nolockcheck",
            "--convert-to",
            "pdf",
            "--outdir",
            str(pdf_dir),
            str(staged_pptx),
        ]
        res = subprocess.run(lo_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=300)
        pdf_path = pdf_dir / "deck.pdf"
        if res.returncode != 0 or not pdf_path.is_file():
            raise RuntimeError(f"LibreOffice PDF conversion failed ({res.returncode}): {res.stdout}\n{res.stderr}")

        raw_prefix = tmp_path / "page"
        ppm_cmd = [str(pdftoppm), "-png", "-r", str(dpi), str(pdf_path), str(raw_prefix)]
        res2 = subprocess.run(ppm_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=300)
        if res2.returncode != 0:
            raise RuntimeError(f"pdftoppm failed ({res2.returncode}): {res2.stdout}\n{res2.stderr}")

        rendered_raw = sorted(tmp_path.glob("page-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
        total = len(rendered_raw)
        selected_indices = [i for i in pages if 1 <= i <= total] if pages else list(range(1, total + 1))

        written: list[Path] = []
        pad = max(2, len(str(total)))
        for idx in selected_indices:
            src_png = rendered_raw[idx - 1]
            if prefix == "slide-":
                # Keep slide-1.png .. slide-N.png naming compatible with epistat exports when <=9 or padded
                dst_png = out / f"slide-{idx}.png"
            else:
                dst_png = out / f"{prefix}{idx:0{pad}d}.png"
            shutil.copy2(src_png, dst_png)
            written.append(dst_png)

    sheet = build_contact_sheet(written, out / sheet_name) if sheet_name else None
    return {
        "pptx": str(pptx),
        "total_slides": total,
        "rendered_slides": [str(p) for p in written],
        "contact_sheet": str(sheet) if sheet else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pptx", help="Input .pptx file")
    ap.add_argument("--out", required=True, help="Output directory for rendered PNGs")
    ap.add_argument("--pages", default="", help="Optional comma-separated 1-based slide numbers")
    ap.add_argument("--prefix", default="slide-", help="Filename prefix ('slide-' or 'p')")
    ap.add_argument("--dpi", type=int, default=150)
    args = ap.parse_args()
    pages = [int(x) for x in args.pages.split(",") if x.strip()] if args.pages else None
    info = render_pptx_headless(args.pptx, args.out, pages=pages, prefix=args.prefix, dpi=args.dpi)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
