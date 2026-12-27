"""Acquire the explicitly selected GitHub additions inside this project.

No upstream installer except the separately invoked official notebook installer,
no service startup, no global PATH changes and no statistical implementation change.
"""
from __future__ import annotations

import concurrent.futures
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import requests

from adapt_research_skills import pack_bytes
from research_skills import download, extract_archive, sha256, validate_manifest, write_json

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "third_party/research-skills"
SCI_COMMIT = "92ace75ac21efe19a620434e0ca4e356081fe807"
NOTEBOOK_COMMIT = "49f948faa9258a0c61caceaf225e179651397431"
CSL_COMMIT = "0151fd1ed467ec54f4f2554d68fce9ccc6ff0118"
SCI_PREFIXES = ["skills/exploratory-data-analysis/", "skills/citation-management/",
                "skills/scientific-critical-thinking/"]
STYLE_FILES = ["nlm-citation-sequence.csl", "apa.csl",
               "china-national-standard-gb-t-7714-2015-numeric.csl", "README.md"]


def raw_bytes(repo, commit, path, blob=None):
    url = f"https://raw.githubusercontent.com/{repo}/{commit}/{path}"
    response = requests.get(url, timeout=45, headers={"User-Agent": "epistat-github-capabilities/1.0"})
    response.raise_for_status()
    data = response.content
    if blob and hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() != blob:
        raise ValueError(f"Pinned Git blob differs: {path}")
    return data, {"url": url, "git_blob_sha1": blob, "sha256": hashlib.sha256(data).hexdigest(),
                  "bytes": len(data), "format": Path(path).suffix, "downloaded_at": datetime.now(timezone.utc).isoformat()}


def pack_source(source, receipt):
    directory = ROOT / source["directory"]
    contents = {name: (directory / name).read_bytes() for name in sorted(receipt["files"])}
    archive = STORE / ".archives" / f"{source['id']}-{source['commit']}.curated.zip"
    pack_bytes(archive, source["id"] + "-" + source["commit"], contents)
    source["curated_archive"] = archive.relative_to(ROOT).as_posix()
    source["curated_archive_sha256"] = sha256(archive)
    receipt.update(retention="curated", curated_archive_sha256=source["curated_archive_sha256"],
                   skill_file_count=sum(name.endswith("SKILL.md") for name in contents))
    write_json(STORE / (source["id"] + ".receipt.json"), receipt)


def acquire_skills():
    manifest_path = ROOT / "config/research_skills.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    source = next(item for item in manifest["sources"] if item["id"] == "scientific-agent")
    if source["commit"] != SCI_COMMIT:
        raise ValueError("Scientific source pin changed; rescreen before acquiring")
    if any(item["id"] == "openai-notebooks" for item in manifest["sources"]):
        report = validate_manifest(ROOT, manifest, deep=True)
        if not report["ok"]:
            raise ValueError(report["errors"])
        return {"status": "preserved", "validation": report}
    # The notebook folder was installed explicitly with skill-installer --dest.
    # It is not in this registry yet; all already-registered sources are preflighted.
    checked = validate_manifest(ROOT, manifest, deep=True)
    if not checked["ok"]:
        raise ValueError(checked["errors"])
    history = ROOT / "workflow/github_upgrade_inputs/retention_before"
    history.mkdir(parents=True, exist_ok=True)
    for path in [manifest_path, STORE / "scientific-agent.receipt.json", ROOT / source["curated_archive"]]:
        target = history / path.name
        if target.exists() and sha256(target) != sha256(path):
            raise ValueError("Retained baseline already differs")
        if not target.exists():
            shutil.copyfile(path, target)
    tree_path = ROOT / "workflow/github_upgrade_inputs/github_api/scientific_tree.json"
    tree = json.loads(tree_path.read_text(encoding="utf-8"))
    # This tree was fetched from main only after the commit query confirmed its pin.
    commit_info = json.loads((ROOT / "workflow/github_upgrade_inputs/github_api/scientific_commit.json").read_text(encoding="utf-8"))
    if commit_info.get("sha") != SCI_COMMIT or tree.get("sha") not in {SCI_COMMIT, commit_info["commit"]["tree"]["sha"]} or tree.get("truncated"):
        raise ValueError("Unpinned or incomplete scientific Git tree")
    items = [item for item in tree["tree"] if item["type"] == "blob"
             and any(item["path"].startswith(prefix) for prefix in SCI_PREFIXES)]
    staging = ROOT / "workflow/github_upgrade_inputs/acquired_scientific"
    def fetch(item):
        data, provenance = raw_bytes(source["repo"], SCI_COMMIT, item["path"], item["sha"])
        target = staging / item["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return item["path"], provenance
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        acquired = dict(pool.map(fetch, items))
    receipt_path = STORE / "scientific-agent.receipt.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    for name, provenance in acquired.items():
        target = ROOT / source["directory"] / name
        if target.exists() and sha256(target) != provenance["sha256"]:
            raise ValueError("Existing retained file differs; preserved: " + name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(staging / name, target)
        receipt["files"][name] = provenance["sha256"]
    receipt["supplemental_downloads"] = acquired
    source["keep_globs"] = list(dict.fromkeys(source["keep_globs"] + [p + "**" for p in SCI_PREFIXES]))
    source["entries"] = list(dict.fromkeys(source["entries"] + [p + "SKILL.md" for p in SCI_PREFIXES]))
    pack_source(source, receipt)

    repo = "openai/skills"
    prefix = "skills/.curated/jupyter-notebook/"
    directory = ROOT / "third_party/research-skills/openai-notebooks"
    tree = json.loads((ROOT / "workflow/github_upgrade_inputs/github_api/openai_tree.json").read_text(encoding="utf-8"))
    commit_info = json.loads((ROOT / "workflow/github_upgrade_inputs/github_api/openai_commit.json").read_text(encoding="utf-8"))
    if commit_info.get("sha") != NOTEBOOK_COMMIT or tree.get("sha") not in {NOTEBOOK_COMMIT, commit_info["commit"]["tree"]["sha"]} or tree.get("truncated"):
        raise ValueError("Unpinned or incomplete OpenAI Git tree")
    files, provenance = {}, {}
    for item in tree["tree"]:
        if item["type"] == "blob" and item["path"].startswith(prefix):
            path = directory / item["path"]
            data = path.read_bytes()
            if hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() != item["sha"]:
                raise ValueError("Installed notebook differs from pinned Git blob")
            files[item["path"]] = hashlib.sha256(data).hexdigest()
    archive_url = f"https://codeload.github.com/{repo}/zip/{NOTEBOOK_COMMIT}"
    archive = STORE / ".archives" / f"openai-notebooks-{NOTEBOOK_COMMIT}.zip"
    archive_digest = download(archive_url, archive, None)
    new = {"id": "openai-notebooks", "repo": repo, "commit": NOTEBOOK_COMMIT,
           "directory": directory.relative_to(ROOT).as_posix(), "archive_url": archive_url,
           "archive_sha256": archive_digest, "license": "Apache-2.0 (skill-local LICENSE.txt)",
           "entries": [prefix + "SKILL.md"], "identity_status": "verified_original",
           "execution_mode": "codex_method_reference", "retention": "curated", "keep_globs": [prefix + "**"]}
    receipt = {**{k: new[k] for k in ["id", "repo", "commit", "archive_url", "archive_sha256"]},
               "downloaded_at": datetime.now(timezone.utc).isoformat(), "files": files,
               "installation": "Official skill-installer, pinned ref and project-only --dest"}
    pack_source(new, receipt)
    manifest["sources"].append(new)
    manifest["verified_at"] = "2026-10-08"
    write_json(manifest_path, manifest)
    checked = validate_manifest(ROOT, manifest, deep=True)
    if not checked["ok"]:
        raise ValueError(checked["errors"])
    return {"status": "acquired", "scientific_files_added": len(acquired), "notebook_files": len(files),
            "scientific_bytes_added": sum(p["bytes"] for p in acquired.values()), "validation": checked}


def acquire_tools():
    api = ROOT / "workflow/github_upgrade_inputs/github_api/pandoc_release.json"
    release = json.loads(api.read_text(encoding="utf-8"))
    if release["tag_name"] != "3.12":
        raise ValueError("Release changed; rescreen before acquiring")
    asset = next(a for a in release["assets"] if a["name"] == "pandoc-3.12-windows-x86_64.zip")
    expected = asset["digest"].removeprefix("sha256:")
    archive = ROOT / ".tools/downloads" / asset["name"]
    digest = download(asset["browser_download_url"], archive, expected)
    destination = ROOT / ".tools/pandoc/3.12"
    if not destination.exists():
        files = extract_archive(archive, destination)
    else:
        with zipfile.ZipFile(archive) as package:
            files = {m.filename.split("/", 1)[1]: hashlib.sha256(package.read(m)).hexdigest()
                     for m in package.infolist() if not m.is_dir()}
        actual = {p.relative_to(destination).as_posix(): sha256(p) for p in destination.rglob("*") if p.is_file()}
        if actual != files:
            raise ValueError("Existing Pandoc package differs from its verified ZIP; preserved")
    exe = destination / "pandoc.exe"
    probe = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=15, check=True)
    if not probe.stdout.startswith("pandoc 3.12"):
        raise ValueError("Unexpected Pandoc executable")
    csl = ROOT / "third_party/research-tools/csl"
    sources = {}
    for name in STYLE_FILES:
        data, provenance = raw_bytes("citation-style-language/styles", CSL_COMMIT, name)
        path = csl / name
        if path.exists() and sha256(path) != provenance["sha256"]:
            raise ValueError("Existing CSL file differs; preserved")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        sources[name] = provenance
    config = {"schema_version": 1, "pandoc": {"version": "3.12", "release_url": release["html_url"],
              "archive_url": asset["browser_download_url"], "archive_sha256": digest,
              "published_at": release["published_at"], "downloaded_at": datetime.now(timezone.utc).isoformat(),
              "archive_bytes": archive.stat().st_size, "format": "ZIP", "executable": exe.relative_to(ROOT).as_posix(),
              "files": files, "license": "GPL-2.0-or-later", "probe": probe.stdout.strip()},
              "csl": {"repo": "citation-style-language/styles", "commit": CSL_COMMIT,
              "license": "CC-BY-SA-3.0", "attribution": "Citation Style Language project, https://citationstyles.org/; style authors/contributors retained unchanged",
              "directory": csl.relative_to(ROOT).as_posix(), "files": sources,
              "styles": {"vancouver": "nlm-citation-sequence.csl", "apa": "apa.csl", "gbt7714": "china-national-standard-gb-t-7714-2015-numeric.csl"}}}
    write_json(ROOT / "config/research_tools.json", config)
    return {"status": "ready", "pandoc": "3.12", "archive_bytes": archive.stat().st_size, "csl_files": len(sources)}


def main():
    for stream in [sys.stdout, sys.stderr]:
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    skills = acquire_skills()
    print(json.dumps({"skills": skills}, ensure_ascii=False), flush=True)
    tools = acquire_tools()
    print(json.dumps({"tools": tools}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
