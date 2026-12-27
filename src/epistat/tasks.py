"""Durable Codex task handoffs; task acceptance is never formal study approval.

The coordinator owns this ledger and canonical-file promotion. Workers write only
their attempt output directory. Locks serialize local processes; expected_revision
provides compare-and-swap protection for clients holding an older ledger snapshot.
"""
from __future__ import annotations

from _thread import LockType
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Iterator
import uuid

from . import core, isolation

SCHEMA_VERSION = 1
ROLES = ("literature", "protocol", "experiment", "writing", "quality_control")
STATES = {"planned", "running", "submitted", "accepted", "failed", "interrupted",
          "revision_requested", "revision_exhausted", "stale"}
_LOCKS: dict[str, LockType] = {}
_LOCKS_GUARD = threading.Lock()


class TaskConflict(ValueError):
    """A stale revision, output or canonical target cannot be committed."""


def _study(study):
    path = isolation.require_study(study)
    project = Path(core.ROOT).resolve()
    if path.is_relative_to(project):
        if path == project or path == project / "studies":
            raise ValueError("A task requires a separate study or work directory")
        isolation.require_output(path / "workflow/tasks/ledger.json", project)
    if not path.is_dir():
        raise ValueError(f"Study directory does not exist: {path}")
    return path


def _within(root, value):
    root = Path(root).resolve()
    path = Path(value)
    path = (path if path.is_absolute() else root / path).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Path escapes its allocated directory: {value}")
    return path


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value):
        raise ValueError("Task IDs use 1–64 lowercase ASCII letters, digits, '_' or '-'")
    return value


def _actor(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("A named Codex actor/reviewer is required")
    return value.strip()


def _atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    handle, temporary = tempfile.mkstemp(prefix=".tmp-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def exclusive_file_lock(path: Path, *, busy_message: str) -> Iterator[None]:
    """Serialize writers across threads and processes; a dead process releases its lock."""
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = str(path)
    with _LOCKS_GUARD:
        local = _LOCKS.setdefault(key, threading.Lock())
    if not local.acquire(timeout=10):
        raise TaskConflict(busy_message)
    try:
        with path.open("a+b") as stream:
            if stream.seek(0, os.SEEK_END) == 0:
                stream.write(b"0")
                stream.flush()
            started = time.monotonic()
            while True:
                try:
                    stream.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() - started >= 10:
                        raise TaskConflict(busy_message)
                    time.sleep(0.025)
            try:
                yield
            finally:
                stream.seek(0)
                if os.name == "nt":
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    finally:
        local.release()


@contextmanager
def _locked(study):
    folder = _within(study, "workflow/tasks")
    # OS locks release when a process dies: a crashed worker cannot strand a
    # mkdir/O_EXCL sentinel and prevent interrupted-task recovery.
    with exclusive_file_lock(folder / ".ledger.lock", busy_message="Task ledger is busy; retry with a fresh revision"):
        yield folder


def _load(folder):
    path = folder / "ledger.json"
    if not path.is_file():
        raise ValueError("No task ledger; run task plan first")
    value = core.json_read(path)
    if value.get("schema_version") != SCHEMA_VERSION or not isinstance(value.get("revision"), int):
        raise ValueError("Unsupported or invalid task ledger")
    study = folder.parents[1]
    if value.get("study_id") != study.name or value.get("study_root") != str(study):
        raise ValueError("Task ledger belongs to a different study directory")
    return value


def _cas(ledger, expected):
    if expected is not None and (type(expected) is not int or expected != ledger["revision"]):
        raise TaskConflict(f"Ledger revision changed: expected {expected}, actual {ledger['revision']}")


def _event(ledger, action, task_id=None, **detail):
    ledger["events"].append({"event_id": uuid.uuid4().hex, "recorded_at": core.now(),
                             "action": action, "task_id": task_id, **detail})


def _save(folder, ledger):
    ledger["revision"] += 1
    ledger["updated_at"] = core.now()
    _atomic_json(folder / "ledger.json", ledger)


def _task(ledger, task_id):
    try:
        return ledger["tasks"][_id(task_id)]
    except KeyError as exc:
        raise ValueError(f"Unknown task: {task_id}") from exc


def _input(study, value):
    # Absolute method/source files may be in the project, but never another
    # study. Relative inputs are always relative to this study.
    candidate = Path(value)
    path = (candidate if candidate.is_absolute() else study / candidate).resolve()
    project = Path(core.ROOT).resolve()
    if not path.is_relative_to(study) and not path.is_relative_to(project):
        raise ValueError("Task input escapes this study and project")
    if path.is_relative_to(project / "studies") and not path.is_relative_to(study):
        raise ValueError("Task input belongs to another study")
    if path.is_relative_to(study / "workflow/tasks"):
        raise ValueError("Task logs cannot be task inputs: they would invalidate themselves")
    return path


def _skill_source(study, value):
    """Bound actually-read method files without widening research input scope.

    Native artifact skills live outside the project in Codex's installed skill
    directories. Only those directories and project sources are accepted here;
    participant-data/metadata additional inputs still use _input exclusively.
    """
    candidate = Path(value)
    original = candidate if candidate.is_absolute() else study / candidate
    path = original.resolve()
    project = Path(core.ROOT).resolve()
    if original.absolute() != path or (path.is_file() and path.stat().st_nlink > 1):
        raise ValueError("Method sources must not alias another file")
    if path.is_relative_to(project):
        parts = isolation.normalized_parts(path.relative_to(project).parts)
        if (parts[:1] in {("src",), ("scripts",), ("templates",), ("config",), ("docs",)}
                or parts[:2] in {("third_party", "research-skills"), (".agents", "skills")}
                or parts in {("agents.md",), ("readme.md",)}):
            return path
        raise ValueError("Study data, manuscripts and outputs cannot be registered as method sources")
    codex_root = (Path.home() / ".codex").resolve()
    personal = codex_root / "skills"
    if path.is_relative_to(personal) and personal.resolve().is_relative_to(codex_root):
        return path
    cache = codex_root / "plugins/cache"
    if path.is_relative_to(cache) and cache.resolve().is_relative_to(codex_root):
        # Approve installed .../<plugin>/<version>/skills/... trees, not
        # arbitrary cache metadata or a sibling file elsewhere in .codex.
        for ancestor in path.parents:
            if not ancestor.is_relative_to(cache):
                break
            if ancestor.name.casefold() == "skills" and ancestor != cache:
                return path
    raise ValueError("Actually-read skill source is outside project and approved Codex skill directories")


def _target(study, value):
    path = _within(study, value)
    try:
        isolation.require_result(path, core.ROOT, owner=study)
    except isolation.WriteBoundary as exc:
        raise ValueError(str(exc)) from exc
    if path.exists() and not path.is_file():
        raise ValueError("Promotion target must be a regular file")
    return path


def _fingerprint(path):
    if path.is_file():
        return core.digest(path)
    if path.exists():
        raise ValueError(f"Expected a regular file: {path}")
    return None


def _descendants(ledger, seeds):
    affected = set(seeds)
    while True:
        more = {key for key, task in ledger["tasks"].items() if set(task["depends_on"]) & affected}
        if more <= affected:
            return affected - set(seeds)
        affected |= more


def _invalidate(ledger, seeds, reason):
    for key in sorted(_descendants(ledger, seeds)):
        task = ledger["tasks"][key]
        if task["state"] not in {"planned", "stale", "revision_exhausted"}:
            task["state"] = "stale"
            task["stale_reason"] = reason
            _event(ledger, "downstream_invalidated", key, upstream=list(seeds), reason=reason)


def _outdated(resolve, study, name, expected):
    # Historical ledgers may reference a method or target no longer eligible under current rules.
    # Retain their original evidence and invalidate only the affected task and its dependents.
    try:
        return _fingerprint(resolve(study, name)) != expected
    except (ValueError, OSError):
        return True


def _refresh(study, ledger):
    changed = False
    for key, task in ledger["tasks"].items():
        if task["state"] not in {"running", "submitted", "accepted"} or not task["attempts"]:
            continue
        attempt = task["attempts"][-1]
        effective_inputs = attempt.get("post_acceptance_inputs_sha256", attempt["inputs_sha256"])
        mismatches = [p for p, sha in effective_inputs.items()
                      if _outdated(_input, study, p, sha)]
        mismatches += [f"skill:{source['path']}" for source in attempt.get("skill_usage", {}).get("read_sources", [])
                       if _outdated(_skill_source, study, source["path"], source.get("sha256"))]
        for dependency, attempt_id in attempt["dependency_attempts"].items():
            upstream = ledger["tasks"][dependency]
            if upstream["state"] != "accepted" or upstream["attempts"][-1]["attempt_id"] != attempt_id:
                mismatches.append(f"dependency:{dependency}")
        if task["state"] == "accepted":
            mismatches += [f"output:{p}" for p, sha in attempt.get("promoted_sha256", {}).items()
                           if _outdated(_target, study, p, sha)]
            output_root = _within(study / "workflow/tasks", attempt["output_dir"])
            mismatches += [f"candidate:{r['path']}" for r in attempt["artifacts"]
                           if _fingerprint(_within(output_root, r["path"])) != r["sha256"]]
        if mismatches:
            task["state"] = "stale"
            task["stale_reason"] = {"changed_inputs_or_outputs": mismatches}
            _event(ledger, "inputs_invalidated", key, paths=mismatches)
            _invalidate(ledger, [key], f"Upstream task {key} no longer matches its accepted inputs")
            changed = True
    return changed


def _default_specs():
    goals = (
        "Audit literature sources and exact evidence positions; retain unread/support gaps",
        "Compare candidate contributions and protocol assumptions; novelty remains unverified",
        "Validate demonstration runs, statistical provenance and failure accounting",
        "Prepare methods/results, limitations and evidence-linked export content",
        "Independently review evidence, numerical provenance, workflow and rendered outputs",
    )
    criteria = (
        ["Evidence positions and verification states are explicit"],
        ["Estimand, assumptions, comparators and unresolved novelty are explicit"],
        ["Numbers link to actual runs and demonstration/formal scope is explicit"],
        ["Claims and citations agree with the reviewed inputs"],
        ["Independent review reports checks and unresolved issues"],
    )
    return [{"id": role, "role": role, "goal": goal, "depends_on": [ROLES[i - 1]] if i else [],
             "acceptance": criteria[i], "inputs": [], "targets": []}
            for i, (role, goal) in enumerate(zip(ROLES, goals))]


def plan_tasks(study, specifications=None, *, max_running=3, max_revision_rounds=None,
               actor="current_codex", expected_revision=None, dry_experiment=False):
    """Create or append an acyclic task plan. Existing tasks are never overwritten."""
    study, actor = _study(study), _actor(actor)
    if type(max_running) is not int or not 1 <= max_running <= 3:
        raise ValueError("At most three worker tasks may run concurrently")
    if type(dry_experiment) is not bool:
        raise ValueError("dry_experiment must be a boolean")
    if max_revision_rounds is None:
        max_revision_rounds = 7 if dry_experiment else 2
    ceiling = 11 if dry_experiment else 2
    if type(max_revision_rounds) is not int or not 0 <= max_revision_rounds <= ceiling:
        raise ValueError(f"Maximum revision rounds for this workflow: {ceiling}")
    specs = _default_specs() if specifications is None else deepcopy(specifications)
    if not isinstance(specs, list) or not specs:
        raise ValueError("Task specifications must be a non-empty list")
    with _locked(study) as folder:
        exists = (folder / "ledger.json").exists()
        ledger = _load(folder) if exists else {
            "schema_version": SCHEMA_VERSION, "study_id": study.name, "study_root": str(study), "revision": 0,
            "created_at": core.now(), "coordinator": actor, "max_running": max_running,
            "max_revision_rounds": max_revision_rounds, "tasks": {}, "events": [],
            "scientific_approval": "not_automatically_determined", "formal_review_effect": "none",
        }
        _cas(ledger, expected_revision)
        if exists and (ledger["coordinator"] != actor or ledger["max_running"] != max_running
                       or ledger["max_revision_rounds"] != max_revision_rounds):
            raise ValueError("Existing coordinator and limits cannot be silently changed")
        for spec in specs:
            key = _id(spec["id"])
            if key in ledger["tasks"]:
                raise ValueError(f"Task already exists: {key}")
            if spec.get("role") not in ROLES or not str(spec.get("goal", "")).strip():
                raise ValueError("Each task needs a known role and substantive goal")
            acceptance = spec.get("acceptance")
            if not isinstance(acceptance, list) or not acceptance or any(
                    not isinstance(item, str) or not item.strip() for item in acceptance):
                raise ValueError("Each task needs non-empty acceptance criteria")
            if len(set(acceptance)) != len(acceptance):
                raise ValueError("Duplicate acceptance criteria")
            inputs = [str(_input(study, item)) for item in spec.get("inputs", [])]
            targets = [_target(study, item).relative_to(study).as_posix() for item in spec.get("targets", [])]
            optional = [_target(study, item).relative_to(study).as_posix() for item in spec.get("optional_targets", [])]
            if not set(optional) <= set(targets):
                raise ValueError("Optional targets must also appear in targets")
            deps = [_id(item) for item in spec.get("depends_on", [])]
            if len(set(deps)) != len(deps) or len(set(targets)) != len(targets):
                raise ValueError("Duplicate dependencies or targets")
            ledger["tasks"][key] = {"id": key, "role": spec["role"], "goal": spec["goal"],
                "depends_on": deps, "acceptance": acceptance, "inputs": inputs, "targets": targets, "optional_targets": optional,
                "planned_skill_usage": deepcopy(spec.get("skill_usage", {})), "state": "planned",
                "revision_rounds": 0, "attempts": [], "reviews": [], "unresolved": []}
        visiting, visited = set(), set()
        def visit(key):
            if key in visiting:
                raise ValueError("Task dependencies contain a cycle")
            if key in visited:
                return
            if key not in ledger["tasks"]:
                raise ValueError(f"Unknown dependency: {key}")
            visiting.add(key)
            for dep in ledger["tasks"][key]["depends_on"]:
                visit(dep)
            visiting.remove(key)
            visited.add(key)
        for key in ledger["tasks"]:
            visit(key)
        _event(ledger, "planned", actor=actor, task_ids=[s["id"] for s in specs])
        _save(folder, ledger)
        return deepcopy(ledger)


def _status_view(ledger, task_id):
    result = deepcopy(ledger)
    if task_id:
        result["tasks"] = {task_id: deepcopy(_task(ledger, task_id))}
    for task in result["tasks"].values():
        task["blocked_by"] = [d for d in task["depends_on"] if ledger["tasks"][d]["state"] != "accepted"]
    return result


def project_status(root, task_id=None):
    """Read one atomic, recorded project snapshot without a writer lock or any implicit promotion."""
    project = Path(root).absolute()
    folder = project / "workflow/tasks"
    path = folder / "ledger.json"
    if project != Path(core.ROOT).resolve() or path.resolve() != path or not path.is_file():
        raise ValueError("No local project task ledger or unexpected redirect")
    result = _status_view(_load(folder), task_id)
    return dict(result, freshness="recorded_only", read_only=True)


def task_status(study, task_id=None, *, refresh=True):
    """Return current freshness; refresh=False detects changes without persisting.

    Normal status refresh persists invalidation. A read-only dashboard instead
    receives computed stale states/events on an isolated copy, with the stored
    revision unchanged, and does not create false accepted states from old hashes.
    The project ledger always returns recorded status only, with no lock or refresh.
    """
    if Path(study).resolve() == Path(core.ROOT).resolve():
        return project_status(study, task_id)
    study = _study(study)
    with _locked(study) as folder:
        ledger = _load(folder)
        if refresh and _refresh(study, ledger):
            _save(folder, ledger)
        elif not refresh:
            ledger = deepcopy(ledger)
            _refresh(study, ledger)
        return _status_view(ledger, task_id)


def _start(study, folder, ledger, task, actor, resumed_from=None):
    if task["state"] not in {"planned", "revision_requested", "stale", "failed", "interrupted"}:
        raise ValueError(f"Task cannot start from {task['state']}")
    blocked = [d for d in task["depends_on"] if ledger["tasks"][d]["state"] != "accepted"]
    if blocked:
        raise ValueError("Dependencies have not been accepted: " + ", ".join(blocked))
    if sum(t["state"] == "running" for t in ledger["tasks"].values()) >= ledger["max_running"]:
        raise ValueError("Concurrent worker limit reached")
    inputs = {p: _fingerprint(_input(study, p)) for p in task["inputs"]}
    if any(sha is None for sha in inputs.values()):
        raise ValueError("Task input is missing")
    attempt_id = f"attempt-{len(task['attempts']) + 1:03d}-{uuid.uuid4().hex[:12]}"
    attempt_dir = _within(folder, f"{task['id']}/{attempt_id}")
    (attempt_dir / "outputs").mkdir(parents=True, exist_ok=False)
    attempt = {"attempt_id": attempt_id, "actor": actor, "started_at": core.now(), "state": "running",
        "output_dir": str(attempt_dir / "outputs"), "inputs_sha256": inputs,
        "planned_inputs_sha256": deepcopy(inputs), "additional_input_registrations": [],
        "dependency_attempts": {d: ledger["tasks"][d]["attempts"][-1]["attempt_id"] for d in task["depends_on"]},
        "target_baselines": {p: _fingerprint(_target(study, p)) for p in task["targets"]},
        "revision_round": task["revision_rounds"], "artifacts": [], "operations": [], "evidence": [], "gaps": [],
        "skill_usage": {}, "resumed_from": resumed_from}
    task["attempts"].append(attempt)
    task["state"] = "running"
    task.pop("stale_reason", None)
    _atomic_json(attempt_dir / "assignment.json", {"task_id": task["id"], "goal": task["goal"],
        "role": task["role"], "acceptance": task["acceptance"], **attempt,
        "instruction": "Write candidate artifacts only in output_dir. Coordinator reviews and promotes."})
    _event(ledger, "started", task["id"], actor=actor, attempt_id=attempt_id, resumed_from=resumed_from)
    return attempt


def task_start(study, task_id, actor, *, expected_revision=None):
    study, actor = _study(study), _actor(actor)
    with _locked(study) as folder:
        ledger = _load(folder)
        _cas(ledger, expected_revision)
        refreshed = _refresh(study, ledger)
        try:
            _start(study, folder, ledger, _task(ledger, task_id), actor)
        except Exception:
            if refreshed:
                _save(folder, ledger)
            raise
        _save(folder, ledger)
        return deepcopy(ledger)


def _list(value, name, *, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f"{name} must be a {'non-empty ' if nonempty else ''}list")
    return deepcopy(value)


def task_submit(study, task_id, actor, artifacts, operations, *, evidence=None, gaps=None,
                skill_usage=None, additional_inputs=None, expected_revision=None):
    """Fingerprint actual worker files. Submission does not promote or accept them."""
    study, actor = _study(study), _actor(actor)
    with _locked(study) as folder:
        ledger = _load(folder)
        _cas(ledger, expected_revision)
        if _refresh(study, ledger):
            _save(folder, ledger)
        task = _task(ledger, task_id)
        if task["state"] != "running":
            raise TaskConflict(f"Only an unchanged running task may submit; state={task['state']}")
        attempt = task["attempts"][-1]
        if actor != attempt["actor"]:
            raise ValueError("Only the assigned worker may submit this attempt")
        # Workers may discover authoritative metadata after dispatch. Register
        # the exact bytes actually read; never replace the planned input baseline
        # with an updated file in order to hide an invalidated assignment.
        additions = _list([] if additional_inputs is None else additional_inputs, "additional_inputs")
        registered, seen_inputs = [], set()
        combined_inputs = deepcopy(attempt["inputs_sha256"])
        for item in additions:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item.get("path"):
                raise ValueError("Each additional input needs a bounded path and actual SHA-256")
            path = _input(study, item["path"])
            name = str(path)
            if name in seen_inputs:
                raise ValueError("Duplicate additional input registration")
            seen_inputs.add(name)
            observed = _fingerprint(path)
            supplied = item.get("sha256")
            if not observed or supplied != observed:
                raise TaskConflict(f"Additional read input fingerprint is missing or changed: {name}")
            if name in combined_inputs and combined_inputs[name] != supplied:
                raise TaskConflict("Additional input cannot override a previously registered input baseline")
            registered.append({"path": name, "sha256": supplied, "registered_at": core.now(),
                               "actor": actor, "already_registered": name in combined_inputs,
                               "provenance": "Worker attests these file bytes were actually read after dispatch"})
            combined_inputs[name] = supplied
        output_dir = _within(folder, attempt["output_dir"])
        records, targets_seen = [], set()
        for record in _list(artifacts, "artifacts", nonempty=True):
            if not isinstance(record, dict) or not record.get("path"):
                raise ValueError("Each artifact needs its path inside the attempt output directory")
            path = _within(output_dir, record["path"])
            if not path.is_file():
                raise ValueError(f"Candidate artifact is missing: {path}")
            target = record.get("target")
            if target is not None:
                target = _target(study, target).relative_to(study).as_posix()
                if target not in attempt["target_baselines"] or target in targets_seen:
                    raise ValueError("Artifact target was not declared or is duplicated")
                targets_seen.add(target)
            records.append({"path": str(path), "sha256": core.digest(path), "target": target,
                            "kind": record.get("kind", "candidate"), "note": record.get("note", "")})
        usage = deepcopy(skill_usage or {})
        if not isinstance(usage, dict):
            raise ValueError("skill_usage must be an object")
        for source in usage.get("read_sources", []):
            path = _skill_source(study, source["path"])
            observed = _fingerprint(path)
            if not observed or observed != source.get("sha256"):
                raise TaskConflict("Actually-read skill source fingerprint is missing or changed")
        if usage.get("primary") and not usage.get("read_sources"):
            raise ValueError("A used primary skill needs actually-read source hashes")
        attempt.update(state="submitted", submitted_at=core.now(), artifacts=records,
                       operations=_list(operations, "operations", nonempty=True),
                       evidence=_list(evidence or [], "evidence"), gaps=_list(gaps or [], "gaps"), skill_usage=usage)
        attempt.setdefault("planned_inputs_sha256", deepcopy(attempt["inputs_sha256"]))
        attempt["inputs_sha256"] = combined_inputs
        attempt.setdefault("additional_input_registrations", []).extend(registered)
        for registration in registered:
            _event(ledger, "additional_input_registered", task_id, **registration)
        task.update(state="submitted", unresolved=deepcopy(attempt["gaps"]))
        _atomic_json(output_dir.parent / "submission.json", deepcopy(attempt))
        _event(ledger, "submitted", task_id, actor=actor, attempt_id=attempt["attempt_id"])
        _save(folder, ledger)
        return deepcopy(ledger)


def _promote(study, attempt):
    records = attempt["artifacts"]
    for record in records:
        if _fingerprint(Path(record["path"])) != record["sha256"]:
            raise TaskConflict("Submitted candidate changed after submission")
        if record["target"] is not None:
            path = _target(study, record["target"])
            if _fingerprint(path) != attempt["target_baselines"][record["target"]]:
                raise TaskConflict(f"Canonical target changed since dispatch: {record['target']}")
    staged, promoted = [], []
    try:
        for record in records:
            if record["target"] is None:
                continue
            path = _target(study, record["target"])
            path.parent.mkdir(parents=True, exist_ok=True)
            previous = path.read_bytes() if path.is_file() else None
            handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".task", dir=path.parent)
            with os.fdopen(handle, "wb") as stream:
                stream.write(Path(record["path"]).read_bytes())
                stream.flush()
                os.fsync(stream.fileno())
            staged.append((path, temporary, previous, record))
        # Recheck every target immediately before commit. Other task clients use
        # the same lock; external edits that precede promotion are never overwritten.
        for path, temporary, previous, record in staged:
            if _fingerprint(path) != attempt["target_baselines"][record["target"]]:
                raise TaskConflict(f"Canonical target changed during review: {record['target']}")
        for path, temporary, previous, record in staged:
            os.replace(temporary, path)
            promoted.append((path, previous, record))
    except BaseException:
        for path, previous, record in reversed(promoted):
            # Roll back only our own still-unchanged write, never a subsequent edit.
            if _fingerprint(path) == record["sha256"]:
                if previous is None:
                    path.unlink()
                else:
                    handle, temp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".rollback", dir=path.parent)
                    with os.fdopen(handle, "wb") as stream:
                        stream.write(previous)
                    os.replace(temp, path)
        raise
    finally:
        for _, temporary, _, _ in staged:
            if os.path.exists(temporary):
                os.unlink(temporary)
    attempt["promoted_sha256"] = {r["target"]: r["sha256"] for r in records if r["target"] is not None}


def task_review(study, task_id, reviewer, decision, checks, *, findings=None, affected_tasks=None,
                coordinator=None, expected_revision=None):
    """Review submitted work independently; only the named coordinator promotes it."""
    study, reviewer = _study(study), _actor(reviewer)
    if decision not in {"accept", "revise", "reject"}:
        raise ValueError("Review decision must be accept, revise or reject")
    checks = _list(checks, "checks", nonempty=True)
    findings = _list(findings or [], "findings")
    with _locked(study) as folder:
        ledger = _load(folder)
        _cas(ledger, expected_revision)
        if _refresh(study, ledger):
            _save(folder, ledger)
        task = _task(ledger, task_id)
        if task["state"] != "submitted":
            raise TaskConflict("Only an unchanged submitted task may be reviewed")
        attempt = task["attempts"][-1]
        if reviewer == attempt["actor"]:
            raise ValueError("Acceptance requires an independent-context reviewer identity")
        if any(not isinstance(c, dict) or not c.get("criterion") or not isinstance(c.get("passed"), bool)
               or not c.get("evidence") for c in checks):
            raise ValueError("Each review check needs criterion, Boolean passed and substantive evidence")
        criteria = [c["criterion"] for c in checks]
        if len(set(criteria)) != len(criteria) or set(criteria) != set(task["acceptance"]):
            raise ValueError("Review checks must cover each declared acceptance criterion exactly once")
        record = {"review_id": uuid.uuid4().hex, "reviewer": reviewer, "reviewed_at": core.now(),
                  "decision": decision, "checks": checks, "findings": findings,
                  "attempt_id": attempt["attempt_id"], "scientific_approval": "not_automatically_determined",
                  "formal_review_effect": "none"}
        if decision == "accept":
            if not all(c["passed"] for c in checks):
                raise ValueError("Failed acceptance checks cannot be accepted")
            submitted = {item.get("target") for item in attempt["artifacts"]}
            missing = set(task["targets"]) - set(task.get("optional_targets", [])) - submitted
            if missing:
                raise ValueError("Missing required delivery targets: " + ", ".join(sorted(missing)))
            if _actor(coordinator or "") != ledger["coordinator"]:
                raise ValueError("Only the named coordinator may promote accepted artifacts")
            try:
                _promote(study, attempt)
            except (TaskConflict, OSError, ValueError) as exc:
                task["state"] = "stale"
                task["stale_reason"] = {"promotion_failed": str(exc)}
                record.update(decision="promotion_blocked", failure=str(exc))
                task["reviews"].append(record)
                _atomic_json(_within(folder, attempt["output_dir"]).parent /
                             f"review-{record['review_id']}.json", record)
                _event(ledger, "promotion_failed", task_id, reason=str(exc))
                _invalidate(ledger, [task_id], f"Upstream task {task_id} promotion failed")
                _save(folder, ledger)
                raise
            task["state"] = attempt["state"] = "accepted"
            attempt["accepted_at"] = core.now()
            # Input baselines remain the auditable pre-transformation inputs.
            # A task that deliberately replaces one of its own inputs should
            # remain fresh until that accepted output is changed again.
            promoted_absolute = {str(_target(study, p)): sha for p, sha in attempt["promoted_sha256"].items()}
            attempt["post_acceptance_inputs_sha256"] = {
                p: promoted_absolute.get(str(_input(study, p)), sha) for p, sha in attempt["inputs_sha256"].items()}
            _invalidate(ledger, [task_id], f"Upstream task {task_id} accepted a new attempt")
        elif decision == "reject":
            task["state"] = attempt["state"] = "failed"
            task["unresolved"] = deepcopy(findings or ["Review rejected this submission"])
            _invalidate(ledger, [task_id], f"Upstream task {task_id} failed review")
        else:
            affected = list(dict.fromkeys(affected_tasks or [task_id]))
            ancestors = {task_id}
            pending = [task_id]
            while pending:
                for dep in ledger["tasks"][pending.pop()]["depends_on"]:
                    if dep not in ancestors:
                        ancestors.add(dep)
                        pending.append(dep)
            if not findings or any(key not in ancestors for key in affected):
                raise ValueError("Revision findings must name this task or an affected upstream dependency")
            record["affected_tasks"] = affected
            for key in affected:
                upstream = ledger["tasks"][key]
                if upstream["revision_rounds"] >= ledger["max_revision_rounds"]:
                    upstream["state"] = "revision_exhausted"
                else:
                    upstream["revision_rounds"] += 1
                    upstream["state"] = "revision_requested"
                upstream["unresolved"] = deepcopy(findings)
                _event(ledger, "revision_requested", key, review_id=record["review_id"],
                       revision_round=upstream["revision_rounds"], state=upstream["state"])
            attempt["state"] = "revision_requested"
            _invalidate(ledger, affected, f"Review {record['review_id']} requires upstream revision")
        task["reviews"].append(record)
        _atomic_json(_within(folder, attempt["output_dir"]).parent / f"review-{record['review_id']}.json", record)
        _event(ledger, "reviewed", task_id, reviewer=reviewer, decision=decision, review_id=record["review_id"])
        _save(folder, ledger)
        return deepcopy(ledger)


def task_resume(study, task_id, actor, *, actor_state="interrupted", reason="Native actor context interrupted",
                expected_revision=None):
    """Register observed native actor state and resume in a new isolated attempt.

    No elapsed-time/file-presence completion inference is used. actor_state must
    come from the coordinator's actual native-agent status check. Earlier outputs
    remain immutable and are linked via resumed_from for the new worker to inspect.
    """
    study, actor = _study(study), _actor(actor)
    if actor_state not in {"running", "interrupted", "failed"}:
        raise ValueError("actor_state must be an observed running/interrupted/failed state")
    with _locked(study) as folder:
        ledger = _load(folder)
        _cas(ledger, expected_revision)
        if _refresh(study, ledger):
            _save(folder, ledger)
        task = _task(ledger, task_id)
        if task["state"] not in {"running", "interrupted", "failed"} or not task["attempts"]:
            raise TaskConflict("Only an unchanged running, interrupted or failed task may resume")
        if actor_state == "running":
            if task["state"] != "running" or actor != task["attempts"][-1]["actor"]:
                raise ValueError("Observed running actor differs from this task assignment")
            return deepcopy(ledger)
        prior = task["attempts"][-1]
        task["state"] = prior["state"] = actor_state
        prior["interruption"] = {"observed_actor_state": actor_state, "reason": str(reason), "recorded_at": core.now()}
        _event(ledger, actor_state, task_id, prior_actor=prior["actor"], reason=str(reason))
        if actor_state == "failed":
            _save(folder, ledger)
            return deepcopy(ledger)
        _start(study, folder, ledger, task, actor, resumed_from=prior["attempt_id"])
        _save(folder, ledger)
        return deepcopy(ledger)
