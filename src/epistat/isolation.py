"""Separate the local research CLI from maintenance of its own controls.

This prevents ordinary accidental writes by the Python workflow. It is not a
security sandbox for hostile programs, native extensions, or other processes.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import sys
from threading import Lock

# Data, evidence and drafts cannot register a new command or a new agent policy.
_PROJECT_DIRS = frozenset({"src", "scripts", "tests", "docs", "config", "templates", "third_party",
                           ".agents", ".codex", ".git", ".github", ".r-library", ".models", ".tools"})
_INSTRUCTIONS = frozenset({"agents.md", "agents.override.md", "skill.md", ".agents", ".codex", ".git",
                           ".rprofile", ".renviron", ".env", "sitecustomize.py", "usercustomize.py"})
_PROJECT_FILES = frozenset({"readme.md", "pyproject.toml", "setup.cfg", "setup.py", "renv.lock"})
# Study-managed paths are writable by their own dedicated commands only.
# A generic export, task promotion or analysis must never act as one of those commands.
_RECORD_DIRS = frozenset({"data/raw", "data/receipts", "runs", "protocol/provenance", "protocol/reviews",
                          "protocol/empirical_reviews", "workflow/empirical", "exports/empirical",
                          "workflow/tasks", "workflow/dry", "workflow/dry_runs", "workflow/finish",
                          "workflow/challenges", "workflow/discovery", "workflow/memory",
                          "workflow/skills", "workflow/verification", "workflow/snapshots",
                          "workflow/evidence_snapshots", "workflow/manuscript", "knowledge/builds",
                          "knowledge/vectors", "literature/documents", "literature/fulltext"})
_RECORD_FILES = frozenset({"status.md", "config/study.yaml", "workflow/latest.json",
                           "knowledge/latest.json", "literature/attachments.json", "literature/publication_alerts.json",
                           "literature/records.json", "literature/review_matrix.csv", "literature/retrieved_ids.json"})
_WRITING = os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_CREAT | os.O_APPEND
_OPERATIONS = {"os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.chmod": (0,),
               "os.rename": (0, 1), "os.link": (0, 1), "os.symlink": (1,), "os.truncate": (0,),
               "os.utime": (0,), "os.chown": (0,)}


class WriteBoundary(PermissionError):
    """Prevent an experiment output from silently changing common controls."""


@dataclass
class _Command:
    root: Path
    owner: Path | None = None
    generic: bool = False
    inputs: set[Path] = field(default_factory=set)


_active: ContextVar[_Command | None] = ContextVar("research_command", default=None)
_hook_lock = Lock()
_installed = False


def _absolute(path: Path) -> Path:
    """Use the same owner for ordinary and extended-length Windows paths."""
    value = Path(path).absolute()
    if os.name == "nt":
        name = str(value)
        if name[:8].casefold() == "\\\\?\\unc\\":
            return Path("\\\\" + name[8:])
        if name.startswith("\\\\?\\") and len(name) > 6 and name[5:7] == ":\\":
            return Path(name[4:])
    return value


def normalized_parts(parts):
    # Case, trailing periods and NTFS stream suffixes cannot change file roles.
    return tuple(part.casefold().partition(":")[0].rstrip(" .") for part in parts)


def require_tool_path(value, root, *, directory=False, missing=False, bundled=False, rscript=False):
    """Keep programs and loader directories separate from evidence and study outputs."""
    if not isinstance(value, (str, os.PathLike)) or not Path(value).is_absolute():
        raise ValueError("Tool paths must be absolute")
    project = _absolute(root).resolve()
    path = _absolute(value)
    resolved = path.resolve()
    for candidate in (path, resolved):
        if candidate.is_relative_to(project):
            relative = normalized_parts(candidate.relative_to(project).parts)
            installed = (relative[:1] in {(".tools",), (".venv-documents",), (".venv-doc",), (".venv-knowledge",)}
                         or (bundled and relative[:2] == (".agents", "skills"))
                         or (rscript and relative in {("rscript",), ("rscript.exe",)}))
            if not installed:
                raise WriteBoundary("Research files and project outputs cannot supply runtime programs or dependencies")
        elif {"studies", "manuscript", "manuscripts", "dry_runs", "runs"}.intersection(normalized_parts(candidate.parts)):
            raise WriteBoundary("A runtime cannot be loaded from research material")
    if path != resolved and (path.is_relative_to(project) or resolved.is_relative_to(project)):
        raise WriteBoundary("A project runtime must not redirect")
    if missing and not resolved.exists():
        return resolved
    if directory:
        if not resolved.is_dir():
            raise ValueError("Missing tool directory")
    elif not resolved.is_file() or resolved.stat().st_nlink != 1:
        raise ValueError("Missing or ambiguously linked tool file")
    return resolved


def require_study(directory: Path, parent: Path | None = None) -> Path:
    """A study is a directory, never a redirect to a sibling study or the application."""
    path = Path(directory).absolute()
    if parent is not None and path.parent != Path(parent).absolute():
        raise ValueError("Expected a direct study directory")
    if path.resolve() != path:
        raise ValueError("Study directory must not redirect to another location")
    return path


def evidence_path(root: Path, path: Path) -> Path:
    """An approved evidence location must not stand in for raw inputs or another study."""
    supplied = _absolute(path)
    target = supplied.resolve()
    if not target.is_relative_to(_absolute(root).resolve()) or target != supplied:
        raise ValueError("Evidence path escapes or redirects from its registered location")
    if target.is_file() and target.stat().st_nlink != 1:
        raise ValueError("Ambiguous ownership of linked evidence file")
    return target


def containing_study(path: Path, root: Path) -> Path | None:
    base = _absolute(root).resolve() / "studies"
    original = _absolute(path)
    resolved = original.resolve()

    def owner(value):
        if value.is_relative_to(base) and value != base:
            return base / value.relative_to(base).parts[0]
        return None

    lexical, actual = owner(original), owner(resolved)
    if lexical != actual:
        raise ValueError("Research path redirects across study boundaries")
    return actual


def bind_study(directory):
    """Pin the first explicit study. Secondary read-only comparisons remain possible."""
    active = _active.get()
    if active and active.owner is None:
        active.owner = containing_study(directory, active.root)


def require_output(path: Path, root: Path, *, owner: Path | None = None) -> Path:
    """Validate a proposed destination before making a directory or opening a file."""
    original = _absolute(path)
    resolved = original.resolve()
    root = _absolute(root).resolve()
    for candidate in (original, resolved):
        if _INSTRUCTIONS.intersection(normalized_parts(candidate.parts)):
            raise WriteBoundary("Study output cannot modify an agent, startup or skill file")
        if not candidate.is_relative_to(root):
            continue
        parts = normalized_parts(candidate.relative_to(root).parts)
        if (not parts or parts[0] in _PROJECT_DIRS or parts[0].startswith(".venv")
                or parts[0] in _PROJECT_FILES or parts[0].startswith("requirements")
                or (len(parts) == 1 and parts[0].endswith((".py", ".pyw", ".pyd", ".pth", ".r", ".ps1", ".cmd",
                                                         ".bat", ".exe", ".dll", ".com")))
                or parts[:2] in {("workflow", "memory"), ("workflow", "tasks")}):
            raise WriteBoundary("Research commands cannot modify workflow code, configuration or shared state")
    target = containing_study(original, root)
    if target is not None and owner is not None and target != _absolute(owner).resolve():
        raise WriteBoundary("Study output belongs to another study")
    if resolved.is_file() and resolved.stat().st_nlink > 1:
        raise WriteBoundary("Refusing to change a file with multiple hard links")
    return resolved


def require_related(source, root, *companions):
    """No other study may supply a proposal, dictionary or execution specification."""
    owner = containing_study(source, root)
    for path in companions:
        if path is None:
            continue
        other = containing_study(path, root)
        if other is not None and other != owner:
            raise ValueError("Analysis input belongs to another study")
    return owner


def _is_active_output(study, target, parts):
    if len(parts) < 5 or parts[:2] != ("workflow", "tasks") or parts[4] != "outputs":
        return False
    ledger = study / "workflow/tasks/ledger.json"
    if ledger.resolve() != ledger or not ledger.is_file() or ledger.stat().st_nlink != 1:
        return False
    try:
        row = json.loads(ledger.read_text("utf-8"))
        task = row["tasks"][parts[2]]
        active = task["attempts"][-1]
        expected = study.joinpath(*parts[:5])
        return (row["study_id"] == study.name and Path(row["study_root"]) == study
                and task["state"] == active["state"] == "running" and active["attempt_id"] == parts[3]
                and Path(active["output_dir"]) == expected and target.is_relative_to(expected))
    except (ValueError, IndexError, KeyError, TypeError, OSError):
        return False


def require_result(path: Path, root: Path, *, owner: Path | None = None, attempt=False) -> Path:
    """Separate a generic output from records created by authorized workflow operations."""
    final = require_output(path, root, owner=owner)
    if final.is_relative_to(_absolute(root).resolve() / "library"):
        raise WriteBoundary("Generic output cannot replace registered public library objects")
    study = _absolute(owner).resolve() if owner is not None else containing_study(final, root)
    if study is not None:
        if not final.is_relative_to(study):
            raise WriteBoundary("Research output must stay in its study")
        parts = normalized_parts(final.relative_to(study).parts)
        if attempt and _is_active_output(study, final, parts):
            return final
        if (not parts or "/".join(parts) in _RECORD_FILES
                or (len(parts) >= 4 and parts[:2] == ("protocol", "idea_cycles") and parts[3] == "bindings")
                or any("/".join(parts[:i]) in _RECORD_DIRS for i in (1, 2))):
            raise WriteBoundary("Generic output cannot replace raw data, study controls or execution records")
    return final


def check_io(root, *inputs, output=None, attempt=True):
    """Bind files before opening them, including scripts, ancillary inputs and draft sections.

    Explicit public and standalone files remain usable. All project study paths in a single
    operation must refer to the same study. Explicit comparisons use their own read-only path.
    """
    root = _absolute(root).resolve()
    run = _active.get()
    owner = run.owner if run and run.root == root else None
    sources = set()
    for name in inputs:
        if name is None:
            continue
        path = _absolute(name)
        study = containing_study(path, root)
        if study is not None:
            if owner is not None and study != owner:
                raise WriteBoundary("Input belongs to another study")
            owner = study
        if path.is_file() and path.stat().st_nlink > 1:
            raise WriteBoundary("An input with multiple hard links has ambiguous ownership")
        sources.add(path.resolve())
    if output is not None:
        final = require_result(output, root, owner=owner, attempt=attempt)
        if final != _absolute(Path(os.path.abspath(output))):
            raise WriteBoundary("Refusing a redirected result path")
        if final in sources:
            raise WriteBoundary("Output cannot replace an input")
        owner = owner or containing_study(final, root)
    if run and run.root == root:
        run.owner = owner
        run.inputs.update(sources)
    return owner


def _check_event(event, args):
    run = _active.get()
    if run is None:
        return
    if event == "open":
        if not (args[2] & _WRITING):
            return
        positions = (0,)
    else:
        positions = _OPERATIONS.get(event, ())
    for pos in positions:
        name = args[pos]
        if not isinstance(name, (str, bytes, os.PathLike)):
            continue
        path = Path(os.fsdecode(name))
        if event == "os.mkdir" and path.is_dir():
            continue
        guard_write(path)


def guard_write(path):
    """Check before any retrying temporary-file allocator, and at the actual write."""
    run = _active.get()
    if run is None:
        return
    final = require_output(path, run.root, owner=run.owner)
    if final in run.inputs:
        raise WriteBoundary("Research command cannot change an input")
    target = containing_study(final, run.root)
    if run.generic and target is not None:
        require_result(final, run.root, owner=run.owner, attempt=True)
    if run.owner is None:
        run.owner = target


@contextmanager
def research_command(root, *, generic=False):
    """Activate only for the lifetime of an epistat command, including its error paths."""
    global _installed
    with _hook_lock:
        if not _installed:
            sys.addaudithook(_check_event)
            _installed = True
    token = _active.set(_active.get() or _Command(_absolute(root).resolve(), generic=generic))
    try:
        yield
    finally:
        _active.reset(token)


def control_fingerprints(root):
    """Hash shared workflow files by role, including templates, binary fixtures and script modules."""
    root = _absolute(root).resolve()
    files = {root / name for name in ("AGENTS.md", "AGENTS.override.md", "README.md", "pyproject.toml", "renv.lock")}
    files.update(root.glob("requirements*.lock"))

    def collect(folder):
        if folder.resolve() != folder:
            raise WriteBoundary("Shared controls must not be redirected")
        for path in folder.iterdir():
            if path.resolve() != path:
                raise WriteBoundary("Shared controls must not be redirected")
            name = path.name.casefold()
            if path.is_dir():
                if name in {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}:
                    continue
                if folder == root / "src" and name.endswith(".egg-info"):
                    continue
                collect(path)
            elif name == ".env" or name.startswith(".env."):
                continue
            elif name.endswith("pytest_result.txt") and path.is_relative_to(root / "tests/evidence"):
                continue
            else:
                files.add(path)

    for name in ("src", "scripts", "config", "templates", "docs", "tests", ".agents/skills/epistat-research"):
        folder = root / name
        if folder.exists() or folder.is_symlink():
            collect(folder)
    records = {}
    for path in sorted(files):
        if path.resolve() != path or (path.is_file() and path.stat().st_nlink != 1):
            raise WriteBoundary("Shared controls must not be redirected or multiply linked")
        if path.is_file():
            with path.open("rb") as stream:
                records[path.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return records


@contextmanager
def unchanged_controls(root):
    """Withhold the result on any drift. Never restore, silently re-seal or adopt the changed code."""
    before = control_fingerprints(root)
    try:
        yield
    finally:
        if before != control_fingerprints(root):
            raise WriteBoundary("Shared workflow changed during analysis. Check original sources before use.")
