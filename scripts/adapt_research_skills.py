"""Retain verified method resources; remove unused upstream platforms safely."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import fnmatch
import hashlib
import json
from pathlib import Path
import shutil
import stat
import tempfile
import uuid
import zipfile

from research_skills import (STORE, bounded_path, filesystem_path, sha256, write_json,
                            validate_manifest, extract_archive, download, safe_member_path,
                            make_portable_archive)


def remove_owned_tree(project: Path, path: Path) -> None:
    store = (project / STORE).resolve()
    target = path.resolve()
    if target == store or not target.is_relative_to(store):
        raise ValueError("Removal target outside the research source store")
    if filesystem_path(target).exists():
        shutil.rmtree(filesystem_path(target))


def pack_bytes(archive: Path, root_name: str, contents: dict[str, bytes]) -> None:
    filesystem_path(archive.parent).mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(filesystem_path(archive), "w") as zipped:
        for relative in sorted(contents):
            safe_member_path(root_name + "/" + relative, root_name)
            info = zipfile.ZipInfo(root_name + "/" + relative, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = zipfile.ZIP_STORED
            zipped.writestr(info, contents[relative])


def curate(project: Path, manifest: dict) -> dict:
    """Whole-batch preflight, recovery preparation, then bounded replacement."""
    store_root = (project / STORE).resolve()
    for source in manifest["sources"]:
        target = bounded_path(project, source["directory"])
        if target == store_root or not target.is_relative_to(store_root):
            raise ValueError("Curation target outside the research source store: " + source["id"])
    original = copy.deepcopy(manifest)
    for source in original["sources"]:
        if source.get("curated_archive_sha256"):
            continue
        receipt_path = project / STORE / (source["id"] + ".receipt.json")
        receipt = json.loads(filesystem_path(receipt_path).read_text(encoding="utf-8"))
        if (source.get("retention") == "provenance_only" and receipt.get("retention") == "provenance_only"
                and not filesystem_path(bounded_path(project, source["directory"])).exists()):
            continue
        source.pop("retention", None)
    checked = validate_manifest(project, original, deep=True)
    if not checked["ok"]:
        raise ValueError("Source preflight failed; nothing removed: " + "; ".join(checked["errors"][:8]))
    selections, receipts = {}, {}
    for source in manifest["sources"]:
        receipt_path = project / STORE / (source["id"] + ".receipt.json")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        receipts[source["id"]] = receipt
        files = receipt["files"]
        selected = sorted(p for p in files if any(fnmatch.fnmatchcase(p, g) for g in source.get("keep_globs", [])))
        if source.get("retention") == "provenance_only":
            selected = []
        elif not selected:
            raise ValueError("No method resources selected: " + source["id"])
        required = set(source.get("entries", []))
        for stage in manifest.get("stages", {}).values():
            for selection in stage.get("sources", []) + [s for p in stage.get("optional_sources", {}).values() for s in p]:
                if selection["id"] == source["id"]:
                    required.update(selection["entries"])
        if source.get("retention") == "provenance_only":
            if any(selection["id"] == source["id"] for stage in manifest.get("stages", {}).values()
                   for selection in stage.get("sources", []) + [s for group in stage.get("optional_sources", {}).values() for s in group]):
                raise ValueError("Provenance-only source cannot be an active route")
        elif not required.issubset(selected):
            raise ValueError("Selection omits required entries: " + source["id"] + ": " + str(sorted(required - set(selected))))
        selections[source["id"]] = selected
    store = project / STORE
    before_bytes = sum(p.stat().st_size for p in filesystem_path(store).rglob("*") if p.is_file())
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    history = project / "tests/evidence/research_skills_history" / stamp
    write_json(history / "manifest_before.json", manifest)
    # Recoverable source receipts are prepared before any source tree changes.
    prepared = []
    for source in manifest["sources"]:
        sid = source["id"]
        old = receipts[sid]
        write_json(history / (sid + ".receipt.json"), old)
        new = copy.deepcopy(old)
        new["files"] = {p: old["files"][p] for p in selections[sid]}
        new["skill_file_count"] = sum(p.endswith("SKILL.md") for p in new["files"])
        new["retention"] = source.get("retention", "curated")
        new["curated_at"] = datetime.now(timezone.utc).isoformat()
        if source.get("retention") != "provenance_only":
            directory = bounded_path(project, source["directory"])
            contents = {p: filesystem_path(bounded_path(directory, p)).read_bytes() for p in selections[sid]}
            archive = store / ".archives" / f"{sid}-{source['commit']}.curated.zip"
            pack_bytes(archive, sid + "-" + source["commit"], contents)
            source["curated_archive"] = archive.relative_to(project).as_posix()
            source["curated_archive_sha256"] = sha256(archive)
            new["curated_archive_sha256"] = source["curated_archive_sha256"]
            stage = directory.with_name(directory.name + ".curating-" + uuid.uuid4().hex[:8])
            hashes = extract_archive(archive, stage)
            if hashes != new["files"]:
                raise ValueError("Prepared recovery content differs from original files")
            prepared.append((source, stage, new))
        else:
            prepared.append((source, None, new))
    # Shallower parents first; child resources already exist in independent ZIPs.
    for source, stage, receipt in sorted(prepared, key=lambda x: len(Path(x[0]["directory"]).parts)):
        directory = bounded_path(project, source["directory"])
        remove_owned_tree(project, directory)
        if stage:
            # A parent's replacement may remove a nested child's staging path.
            if not filesystem_path(stage).exists():
                extract_archive(project / source["curated_archive"], stage)
            filesystem_path(directory.parent).mkdir(parents=True, exist_ok=True)
            filesystem_path(stage).rename(filesystem_path(directory))
        write_json(store / (source["id"] + ".receipt.json"), receipt)
    write_json(project / "config/research_skills.json", manifest)
    # Delete only manifest-owned original archives after curated replacements exist.
    removed_archives = []
    for source in manifest["sources"]:
        original_archive = store / ".archives" / f"{source['id']}-{source['commit']}.zip"
        for archive in (original_archive, original_archive.with_suffix(".portable.zip")):
            if archive.resolve().is_relative_to((store / ".archives").resolve()) and archive.is_file():
                archive.unlink()
                removed_archives.append(archive.name)
    report = validate_manifest(project, manifest, deep=True)
    after_bytes = sum(p.stat().st_size for p in filesystem_path(store).rglob("*") if p.is_file())
    result = {"ok": report["ok"], "before_bytes": before_bytes, "after_bytes": after_bytes,
              "history": str(history), "retained_files": sum(len(r[2]["files"]) for r in prepared),
              "removed_archives": removed_archives, "validation": report}
    write_json(project / "tests/evidence/research_skills_curation.json", result)
    if not report["ok"]:
        raise ValueError("Curated copies need recovery: " + "; ".join(report["errors"][:5]))
    return result


def restore_curated(project: Path, source: dict) -> None:
    """Restore just the allowlisted files, never the upstream platform."""
    receipt = json.loads((project / STORE / (source["id"] + ".receipt.json")).read_text(encoding="utf-8"))
    for field in ("commit", "archive_sha256", "curated_archive_sha256"):
        if receipt.get(field) != source.get(field):
            raise ValueError("Curated recovery receipt metadata mismatch: " + field)
    archive = bounded_path(project, source["curated_archive"])
    if not archive.is_file():
        with tempfile.TemporaryDirectory(prefix="epistat-skills-") as temporary:
            full_archive = Path(temporary) / "upstream.zip"
            download(source["archive_url"], full_archive, source["archive_sha256"])
            portable = Path(temporary) / "portable.zip"
            aliases = make_portable_archive(full_archive, portable)
            contents = {}
            with zipfile.ZipFile(portable if aliases else full_archive) as zipped:
                members = {m.filename.split("/", 1)[1]: m for m in zipped.infolist() if "/" in m.filename}
                for relative, expected in receipt["files"].items():
                    member = members.get(relative)
                    if not member or stat.S_ISLNK(member.external_attr >> 16):
                        raise ValueError("Missing/nonregular allowlisted upstream file: " + relative)
                    data = zipped.read(member)
                    if hashlib.sha256(data).hexdigest() != expected:
                        raise ValueError("Upstream allowlisted file checksum mismatch")
                    contents[relative] = data
            pack_bytes(archive, source["id"] + "-" + source["commit"], contents)
    if sha256(archive) != source["curated_archive_sha256"]:
        raise ValueError("Curated recovery archive checksum mismatch")
    directory = bounded_path(project, source["directory"])
    stage = directory.with_name(directory.name + ".restore-" + uuid.uuid4().hex[:8])
    hashes = extract_archive(archive, stage)
    if hashes != receipt["files"]:
        raise ValueError("Restored contents differ from the curated receipt; staging preserved")
    filesystem_path(directory.parent).mkdir(parents=True, exist_ok=True)
    filesystem_path(stage).rename(filesystem_path(directory))
