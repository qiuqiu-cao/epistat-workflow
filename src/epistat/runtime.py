"""Shared, read-only R discovery; usable before Python dependencies are installed.

Discovery reports a candidate executable, not its version or package readiness.
All environment changes are confined to the returned child-process environment.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import sys


def _executable(value):
    path = Path(value).expanduser()
    if path.is_file() and (sys.platform == "win32" or os.access(path, os.X_OK)):
        return str(path.resolve())
    return None


def _requested(value, source, env):
    if not isinstance(value, (str, os.PathLike)) or not str(value).strip():
        raise RuntimeError(f"Invalid Rscript from {source}: supply an executable path")
    value = str(value)
    try:
        found = _executable(value)
        if not found:
            on_path = shutil.which(value, path=env.get("PATH", ""))
            found = _executable(on_path) if on_path else None
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Invalid Rscript from {source}: {value!r}: {exc}") from exc
    if not found:
        raise RuntimeError(
            f"Rscript from {source} is missing or not executable: {value!r}. "
            "Correct this override or unset it to use automatic discovery; "
            "no alternative R installation was selected."
        )
    return {"path": found, "source": source}


def _windows_candidates(env):
    # Preserve the established local installation before looking at bounded
    # standard installation roots. No recursive drive scan or registry writes.
    yield Path("D:/R/bin/Rscript.exe"), "legacy_windows"
    roots = []
    for key in ("ProgramFiles", "ProgramFiles(x86)"):
        if env.get(key):
            roots.append(Path(env[key]) / "R")
    if env.get("LOCALAPPDATA"):
        roots.append(Path(env["LOCALAPPDATA"]) / "Programs/R")
    seen = set()
    for root in roots:
        identity = str(root).casefold()
        if identity in seen:
            continue
        seen.add(identity)
        yield root / "bin/Rscript.exe", "windows_install"
        try:
            installations = [p for p in root.glob("R-*") if p.is_dir()]
        except OSError:
            continue
        installations.sort(
            key=lambda p: (tuple(int(n) for n in re.findall(r"\d+", p.name)), p.name),
            reverse=True,
        )
        for installation in installations:
            for binary in ("bin/Rscript.exe", "bin/x64/Rscript.exe"):
                yield installation / binary, "windows_install"


def resolve_rscript(config=None, *, explicit=None, environ=None):
    """Return ``{path, source}`` without launching R or changing any settings.

    Priority: explicit argument, EPISTAT_RSCRIPT, study runtime.rscript, PATH,
    then Windows installation roots. Invalid overrides fail rather than falling
    back to a different R. Relative overrides retain current-directory semantics.
    Callers must probe the selected executable to establish runtime readiness.
    """
    env = os.environ if environ is None else environ
    if explicit is not None:
        return _requested(explicit, "argument", env)
    if env.get("EPISTAT_RSCRIPT"):
        return _requested(env["EPISTAT_RSCRIPT"], "environment", env)
    configured = (config or {}).get("runtime", {}).get("rscript")
    if configured:
        return _requested(configured, "study_config", env)
    found = shutil.which("Rscript", path=env.get("PATH", ""))
    if found:
        return _requested(found, "PATH", env)
    if sys.platform == "win32":
        for candidate, source in _windows_candidates(env):
            try:
                found = _executable(candidate)
            except (OSError, ValueError):
                continue
            if found:
                return {"path": found, "source": source}
    raise RuntimeError(
        "Rscript not found in PATH or known installation locations. "
        "Set EPISTAT_RSCRIPT or study runtime.rscript to its executable path; "
        "bootstrap also accepts --rscript PATH. No system PATH change is needed."
    )


def build_r_environment(root, *, environ=None):
    """Return a child environment with project R packages and UTF-8 locale."""
    env = dict(os.environ if environ is None else environ)
    env["R_LIBS_USER"] = str(Path(root).resolve() / ".r-library")
    if sys.platform == "win32":
        env.update(LC_ALL="English_United States.utf8", LANG="English_United States.utf8")
    return env
