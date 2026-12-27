#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Workspace Adapter Bridge for `hugohe3/ppt-master` (v6.9.0, MIT).

Preserves 100% official `ppt-master` files and `attribution_guard.py` integrity
without modifying any upstream file, while wiring workspace runtimes from
`config/tool_runtime.json` (Document Python + `.tools/doc-pydeps` + LibreOffice/Poppler QA).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
REPO_ROOT = SKILL_DIR.parents[2]


def load_runtime() -> dict:
    cfg_p = REPO_ROOT / "config" / "tool_runtime.json"
    cfg = json.loads(cfg_p.read_text(encoding="utf-8")) if cfg_p.is_file() else {}
    py_exe = Path(cfg.get("python") or sys.executable)
    pydeps = Path(cfg.get("doc_pydeps") or (REPO_ROOT / ".tools" / "doc-pydeps"))
    env = os.environ.copy()
    parts = [str(SCRIPTS_DIR)]
    if pydeps.is_dir():
        parts.insert(0, str(pydeps))
    if env.get("PYTHONPATH"):
        parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    env["PYTHONUTF8"] = "1"
    return {"cfg": cfg, "python": str(py_exe), "env": env}


def run_pm_script(rt: dict, script_name: str, args: list[str]) -> subprocess.CompletedProcess[str]:
    cmd = [rt["python"], "-X", "utf8", str(SCRIPTS_DIR / script_name), *args]
    return subprocess.run(cmd, env=rt["env"], capture_output=True, text=True, encoding="utf-8", errors="replace")


def cmd_doctor(rt: dict) -> int:
    g = run_pm_script(rt, "attribution_guard.py", [])
    if g.returncode != 0:
        print(json.dumps({"status": "error", "gate_stderr": g.stderr}, ensure_ascii=False), file=sys.stderr)
        return g.returncode
    chk = subprocess.run(
        [
            rt["python"],
            "-c",
            "import json, yaml, pptx, PIL, lxml, xlsxwriter, numpy; "
            "print(json.dumps({'pptx': pptx.__version__, 'yaml': yaml.__name__}))",
        ],
        env=rt["env"],
        capture_output=True,
        text=True,
        check=True,
    )
    print(
        json.dumps(
            {
                "status": "ok",
                "skill": "ppt-master v6.9.0 (MIT)",
                "attribution_guard": "PASSED (exit 0)",
                "runtime_python": rt["python"],
                "modules": json.loads(chk.stdout.strip()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_decompile(rt: dict, pptx_path: Path, out_dir: Path, roundtrip: bool = True) -> int:
    args = [str(pptx_path.resolve()), "-o", str(out_dir.resolve())]
    if roundtrip:
        args.append("--roundtrip")
    r = run_pm_script(rt, "pptx_to_svg.py", args)
    if r.returncode != 0:
        print(r.stdout + "\n" + r.stderr, file=sys.stderr)
        return r.returncode

    svg_dir = out_dir / ("authoring-svg-flat" if roundtrip else "")
    svgs = sorted(svg_dir.glob("*.svg")) if svg_dir.is_dir() else sorted(out_dir.rglob("*.svg"))
    print(
        json.dumps(
            {
                "status": "ok",
                "action": "pptx_to_svg_decompile",
                "source_pptx": str(pptx_path.resolve()),
                "output_dir": str(out_dir.resolve()),
                "roundtrip": roundtrip,
                "svg_slides_generated": len(svgs),
                "cli_stdout": r.stdout.strip()[-1200:],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_compile(rt: dict, project_dir: Path, out_pptx: Path | None, roundtrip: bool, qa_dir: Path | None) -> int:
    args = [str(project_dir.resolve())]
    if roundtrip:
        args.append("--roundtrip")
    if out_pptx is not None:
        args.extend(["-o", str(out_pptx.resolve())])
    r = run_pm_script(rt, "svg_to_pptx.py", args)
    if r.returncode != 0:
        print(r.stdout + "\n" + r.stderr, file=sys.stderr)
        return r.returncode

    # Locate generated pptx
    target_pptx = out_pptx
    if target_pptx is None or not target_pptx.is_file():
        found = sorted(project_dir.rglob("*.pptx"), key=lambda p: p.stat().st_mtime, reverse=True)
        found = [f for f in found if "sources" not in f.parts]
        if found:
            target_pptx = found[0]

    opc_ok = None
    if target_pptx and target_pptx.is_file():
        v = run_pm_script(rt, "pptx_opc_validation.py", [str(target_pptx)])
        opc_ok = v.returncode == 0

    qa_info = None
    if qa_dir is not None and target_pptx and target_pptx.is_file():
        ppt_fx_tools = REPO_ROOT / ".agents" / "skills" / "ppt-effects" / "tools"
        sys.path.insert(0, str(ppt_fx_tools))
        from headless_render import render_pptx_headless

        qa_info = render_pptx_headless(
            target_pptx,
            qa_dir,
            prefix="pm_slide_",
            dpi=150,
            sheet_name="contact_sheet.png",
            project_root=REPO_ROOT,
        )

    print(
        json.dumps(
            {
                "status": "ok",
                "action": "svg_to_pptx_compile",
                "project_dir": str(project_dir.resolve()),
                "output_pptx": str(target_pptx.resolve()) if target_pptx else None,
                "opc_validation_passed": opc_ok,
                "qa_render": qa_info,
                "cli_stdout": r.stdout.strip()[-1200:],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Antigravity Workspace Bridge for PPT Master (v6.9.0)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="Verify attribution_guard and workspace runtime dependencies")

    p_dec = sub.add_parser("decompile", help="Reverse-engineer a .pptx into editable SVGs & OOXML structure")
    p_dec.add_argument("pptx", type=Path)
    p_dec.add_argument("-o", "--output", type=Path, required=True)
    p_dec.add_argument("--no-roundtrip", action="store_true")

    p_cmp = sub.add_parser("compile", help="Compile SVG project folder into native editable .pptx")
    p_cmp.add_argument("project_dir", type=Path)
    p_cmp.add_argument("-o", "--output", type=Path)
    p_cmp.add_argument("--roundtrip", action="store_true")
    p_cmp.add_argument("--qa-dir", type=Path)

    args = ap.parse_args()
    rt = load_runtime()
    if args.cmd == "doctor":
        return cmd_doctor(rt)
    if args.cmd == "decompile":
        return cmd_decompile(rt, args.pptx, args.output, roundtrip=not args.no_roundtrip)
    if args.cmd == "compile":
        return cmd_compile(rt, args.project_dir, args.output, roundtrip=args.roundtrip, qa_dir=args.qa_dir)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
