"""Register Codex bundled document runtimes and prepare a private portable renderer."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import requests

ROOT = Path(__file__).resolve().parents[1]
PORTABLE_URL = "https://download.documentfoundation.org/libreoffice/portable/26.2.4/LibreOfficePortable_26.2.4_MultilingualStandard.paf.exe"
PORTABLE_SHA = "4bde93374aef4409243505b20d16561a4628ac7591457dd01fc6e1ccf571ba65"
EXTRACTORS = {
    "7zr.exe": ("https://github.com/ip7z/7zip/releases/download/26.04/7zr.exe", "256feca8e274e5da655e2a284fabafd9f554365eb164862089dacd4e8276d282"),
    "7z2301-x64.exe": ("https://www.7-zip.org/a/7z2301-x64.exe", "26cb6e9f56333682122fafe79dbcdfd51e9f47cc7217dccd29ac6fc33b5598cd")
}

def extract_portable(package, target):
    """Extract the checked installer as an archive; no system installation."""
    tools = ROOT / ".tools/sevenzip"
    tools.mkdir(parents=True, exist_ok=True)
    for name, (url, expected) in EXTRACTORS.items():
        file = tools / name
        if not file.is_file() or sha(file) != expected:
            response = requests.get(url, timeout=120)
            response.raise_for_status()
            file.write_bytes(response.content)
        if sha(file) != expected:
            raise ValueError("Archive extractor SHA mismatch; not executed")
    subprocess.run([str(tools / "7zr.exe"), "x", str(tools / "7z2301-x64.exe"),
                    "-o" + str(tools / "full"), "-y", "-bso0"], check=True)
    seven = tools / "full/7z.exe"
    # 7-Zip otherwise emits the Windows console code page for the archive path;
    # decode errors on non-ASCII project directories happen before extraction.
    listing = subprocess.check_output([str(seven), "l", "-slt", "-sccUTF-8", str(package)], text=True, encoding="utf-8")
    members = listing.split("----------", 1)[-1]
    for line in members.splitlines():
        if line.startswith("Path = "):
            name = Path(line[7:])
            if name.is_absolute() or ".." in name.parts or not (target / name).resolve().is_relative_to(target):
                raise ValueError("Archive member escapes renderer target")
    subprocess.run([str(seven), "x", str(package), "-o" + str(target), "-y", "-bso0"], check=True)

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for part in iter(lambda: f.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle-root", type=Path, required=True, help="dependencies directory returned by Codex load_workspace_dependencies")
    parser.add_argument("--skill-root", type=Path, required=True, help="openai-primary-runtime plugin cache root")
    parser.add_argument("--renderer", action="store_true")
    parser.add_argument("--bundle-version", default="auto", help="Exact version reported by the workspace dependency loader, or 'auto'")
    parser.add_argument("--config", type=Path, default=ROOT / "config/tool_runtime.json", help="Output runtime JSON; use a new path to preserve historical config")
    parser.add_argument("--receipt", type=Path, default=ROOT / "config/renderer_receipt.json", help="Output renderer receipt")
    args = parser.parse_args()
    bundle = args.bundle_root.resolve()
    skill_root = args.skill_root.resolve()
    bundle_version = args.bundle_version
    if bundle_version == "auto" or not (skill_root / f"documents/{bundle_version}/skills/documents/render_docx.py").is_file():
        candidates = sorted(
            [p.parent.parent.parent.name for p in (skill_root / "documents").glob("*/skills/documents/render_docx.py") if p.is_file()],
            key=lambda v: [int(x) if x.isdigit() else x for x in v.split(".")]
        )
        if candidates:
            bundle_version = candidates[-1]
    target = (ROOT / ".tools/LibreOfficePortable").resolve()
    if not target.is_relative_to(ROOT.resolve()):
        raise ValueError("Renderer target escapes workspace")
    present_dir = skill_root / f"presentations/{bundle_version}/skills/presentations"
    ppt_effects_dir = ROOT / ".agents/skills/ppt-effects"
    config = {"schema_version": 1, "bundle_version": bundle_version,
              "python": str(bundle / "python/python.exe"), "node": str(bundle / "node/bin/node.exe"),
              "node_modules": str(bundle / "node/node_modules"),
              "render_docx": str(skill_root / f"documents/{bundle_version}/skills/documents/render_docx.py"),
              "presentation_skill": str(present_dir) if present_dir.is_dir() else "",
              "ppt_effects_root": str(ppt_effects_dir) if ppt_effects_dir.is_dir() else "",
              "soffice": str(target / "App/libreoffice/program/soffice.exe"),
              "poppler_bin": str(bundle / "native/poppler/Library/bin")}
    for key in ["python", "node", "node_modules", "render_docx"]:
        if not Path(config[key]).exists():
            raise ValueError(f"Bundled runtime missing: {key}")
    if args.renderer and not Path(config["soffice"]).exists():
        package = ROOT / ".tools/downloads/LibreOfficePortable_26.2.4.paf.exe"
        package.parent.mkdir(parents=True, exist_ok=True)
        if not package.is_file() or sha(package) != PORTABLE_SHA:
            temp = package.with_suffix(".partial")
            with requests.get(PORTABLE_URL, stream=True, timeout=(30, 120)) as response:
                response.raise_for_status()
                with temp.open("wb") as f:
                    for part in response.iter_content(1024 * 1024):
                        f.write(part)
            if sha(temp) != PORTABLE_SHA:
                raise ValueError("Portable renderer download SHA mismatch; not executed")
            temp.replace(package)
        print("Renderer package verified; extracting inside project", flush=True)
        extract_portable(package, target)
        if not Path(config["soffice"]).is_file():
            raise ValueError("Portable renderer extraction did not create soffice.exe")
    package = ROOT / ".tools/downloads/LibreOfficePortable_26.2.4.paf.exe"
    if Path(config["soffice"]).is_file() and package.is_file() and sha(package) == PORTABLE_SHA:
        receipt = {"url": PORTABLE_URL, "sha256": PORTABLE_SHA,
                   "version": "26.2.4", "downloaded_at": datetime.now(timezone.utc).isoformat(),
                   "package": str(package.relative_to(ROOT)), "target": str(target.relative_to(ROOT)),
                   "publisher": "The Document Foundation / PortableApps.com",
                   "provenance": "https://portableapps.com/apps/office/libreoffice_portable",
                   "extraction": "Checked archive members extracted by project-local 7-Zip; no system install",
                   "extractors": {k:{"url":v[0],"sha256":v[1]} for k,v in EXTRACTORS.items()}}
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    args.config.parent.mkdir(parents=True, exist_ok=True)
    args.config.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "ready" if Path(config["soffice"]).exists() else "renderer_missing", "config": str(args.config)}))

if __name__ == "__main__":
    main()
