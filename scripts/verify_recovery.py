"""Read-only recovery check for a separately downloaded archive. No upload, extraction to project or deletion."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import stat
import tempfile
import zipfile

from epistat import core, isolation


def _name(name):
    if (not isinstance(name, str) or "\\" in name or ":" in name or any(
            x in ("", ".", "..") or x.startswith(" ") or x != x.rstrip(" .") or
            x.partition(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", "CLOCK$"} |
            {f"{s}{i}" for s in ("COM", "LPT") for i in range(1, 10)}
            for x in name.split("/"))):
        raise ValueError("Unsafe recovery member")
    return name.casefold()


def check(archive, manifest, *, expected_id, expected_sha256):
    """Use a trusted local manifest and the file id observed through the provider."""
    if not isinstance(expected_id, str) or not expected_id.strip() or manifest["file_id"] != expected_id:
        raise ValueError("Wrong cloud file")
    if (archive.resolve() != archive.absolute() or archive.stat().st_nlink != 1
            or core.digest(archive) != expected_sha256 or expected_sha256 != manifest["sha256"]):
        raise ValueError("Cloud archive fingerprint mismatch")
    members = manifest["files"]
    if not members or len({_name(x) for x in members}) != len(members):
        raise ValueError("Ambiguous inventory")
    with zipfile.ZipFile(archive) as z, tempfile.TemporaryDirectory(prefix="recovery-") as empty:
        entries = z.infolist()
        if len(entries) != len(members) or {i.filename for i in entries} != set(members):
            raise ValueError("Unexpected, duplicate or missing recovery member")
        for info in entries:
            spec = members[info.filename]
            if (stat.S_ISLNK(info.external_attr >> 16) or info.is_dir()
                    or type(spec["size"]) is not int or info.file_size != spec["size"]):
                raise ValueError("Unexpected member type or size")
            target = isolation.evidence_path(Path(empty), Path(empty) / info.filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            if core.digest(target) != spec["sha256"] or target.stat().st_size != info.file_size:
                raise ValueError("Restored content differs")
        if core.digest(archive) != expected_sha256:
            raise ValueError("Archive changed during restore")
    return dict(file_id=expected_id, verified_members=len(entries), sha256=expected_sha256,
                scope="byte recovery only", cleanup_performed=False, scientific_approval="none")


def inventory(folder):
    """Only for an explicitly staged, already authorized delivery directory."""
    folder = folder.absolute()
    if folder.resolve() != folder or not folder.is_dir():
        raise ValueError("Invalid delivery directory")
    result = {}
    for path in sorted(folder.rglob("*")):
        isolation.evidence_path(folder, path)
        if path.is_file():
            key = path.relative_to(folder).as_posix()
            _name(key)
            result[key] = dict(size=path.stat().st_size, sha256=core.digest(path))
    if not result or len({x.casefold() for x in result}) != len(result):
        raise ValueError("Invalid inventory")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("readback", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--file-id", required=True)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(check(args.readback, core.json_read(args.manifest),
                           expected_id=args.file_id, expected_sha256=args.sha256)))
