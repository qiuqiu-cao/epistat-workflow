"""Inspect local research tools without starting servers or installing packages."""
from __future__ import annotations
import json
from pathlib import Path
import subprocess
from . import core

def tool_capabilities():
    result = {"schema_version": 1, "executor": "current_codex", "external_model_api": False}
    try:
        from .exports import _resolve_runtime_paths
        config = _resolve_runtime_paths(core.json_read(core.ROOT / "config/tool_runtime.json"))
        probe = subprocess.run([config["python"], "-c", "import json,importlib.metadata as m;print(json.dumps({p:m.version(p) for p in ['python-docx','pypdf','python-pptx','Pillow','lxml']}))"],
                               capture_output=True, text=True, timeout=30)
        if probe.returncode:
            raise RuntimeError(probe.stderr[-1500:])
        js_probe = subprocess.run([config["node"], "-e", "const fs=require('fs');const p=process.argv[1];console.log(fs.existsSync(p))", str(Path(config["node_modules"]) / "@oai/artifact-tool")],
                                  capture_output=True, text=True, timeout=30)
        renderer = Path(config["soffice"])
        pkgs = json.loads(probe.stdout)
        result["documents"] = {"status": "ready", "packages": pkgs,
                               "render_script_exists": Path(config["render_docx"]).is_file(),
                               "renderer_exists": renderer.is_file(), "poppler_exists": (Path(config["poppler_bin"]) / "pdftoppm.exe").exists()}
        ppt_fx_dir = core.ROOT / ".agents/skills/ppt-effects"
        ppt_fx_ready = (ppt_fx_dir / "SKILL.md").is_file() and (ppt_fx_dir / "tools/headless_render.py").is_file()
        result["slides"] = {
            "status": "ready" if js_probe.returncode == 0 and js_probe.stdout.strip() == "true" else "missing",
            "runtime": "bundled_artifact_tool",
            "ppt_effects": {
                "status": "ready" if ppt_fx_ready else "missing",
                "templates": ["academic0", "nav1", "nav2", "nav3", "nav4", "nav5", "nav6"],
                "motion_effects": 17,
                "palettes": 11,
            },
        }
        if renderer.is_file():
            # Windows soffice.com owns the console; the GUI launcher can detach.
            version_executable = renderer.with_suffix(".com") if renderer.with_suffix(".com").is_file() else renderer
            checked = subprocess.run([str(version_executable), "--headless", "--version"], capture_output=True, timeout=15)
            result["documents"]["renderer_version"] = checked.stdout.decode("utf-8", errors="replace").strip()
            result["documents"]["renderer_works"] = checked.returncode == 0
        if not all(result["documents"][key] for key in ["render_script_exists", "renderer_exists", "poppler_exists"]) or not result["documents"].get("renderer_works"):
            result["documents"]["status"] = "missing_renderer"
    except Exception as exc:
        result["documents"] = {"status": "unavailable", "error": str(exc)}
        result.setdefault("slides", {"status": "unavailable"})
    try:
        from .embeddings import embedding_request
        result["knowledge"] = {"status": "ready", "identity": embedding_request(core.ROOT, "identity")}
    except Exception as exc:
        result["knowledge"] = {"status": "unavailable", "error": str(exc), "setup": "scripts/setup_knowledge.py"}
    result["status"] = "ready" if all(result[x]["status"] == "ready" for x in ["documents", "slides", "knowledge"]) else "incomplete"
    return result
