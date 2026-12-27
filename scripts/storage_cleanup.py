"""Preview or remove replaceable project artifacts; never infer manuscript quality."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time

ROOT = Path(__file__).resolve().parents[1]
LOCAL = timezone(timedelta(hours=8))


def fs(path):
    """Windows file operations must support historical deep test directories."""
    path = Path(path).absolute()
    if os.name == 'nt' and not str(path).startswith('\\\\?\\'):
        return Path('\\\\?\\' + str(path))
    return path


def safe(root, path):
    root = Path(root).resolve(strict=True)
    path = Path(path)
    if not path.is_absolute():
        path = root / path
    if not path.is_relative_to(root) or path == root:
        raise ValueError(f"Outside project or project root: {path}")
    for part in [path, *path.parents]:
        if part == root:
            break
        if part.is_symlink() or part.is_junction():
            raise ValueError(f"Link/junction is not a cleanup target: {part}")
    resolved = path.resolve()
    if not resolved.is_relative_to(root) or resolved == root:
        raise ValueError(f"Resolved target escapes project: {path}")
    return resolved


def sha(path):
    with fs(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read(path):
    return json.loads(fs(path).read_text(encoding='utf-8-sig'))


def files(root, start):
    start = safe(root, start)
    if start.is_file():
        yield start
    elif start.is_dir():
        for folder, dirs, names in os.walk(start, followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(folder)/d).is_symlink()
                       and not (Path(folder)/d).is_junction()]
            for name in names:
                p = Path(folder)/name
                if not p.is_symlink():
                    yield safe(root, p)


def task_ledgers(root):
    """Enumerate only project and direct-study ledgers; never scan input data."""
    return [p for p in [root/'workflow/tasks/ledger.json',
                        *root.glob('studies/*/workflow/tasks/ledger.json')] if p.is_file()]


def ledger_marks(root):
    """Notice added or changed ledgers without parsing them for every unlink."""
    return {str(p): (fs(p).stat().st_mtime_ns, fs(p).stat().st_size) for p in task_ledgers(root)}


def active_paths(root):
    protected = []
    for ledger in task_ledgers(root):
        for key, task in read(safe(root, ledger)).get('tasks', {}).items():
            if task.get('state') in {'running', 'submitted', 'awaiting_review'}:
                protected.append(safe(root, ledger.parent/key))
    return protected


def task_dependencies(root):
    """Protect recorded file dependencies of the latest and referenced attempts.

    An accepted candidate with target=None can still be review evidence; a
    promoted candidate can still be required by tasks._refresh. No inference
    is made from filenames or whether a task has a canonical target. Older
    attempts are protected when the ledger names them as dependencies or as
    sources of retained review records.
    """
    protected = set()
    for ledger in task_ledgers(root):
        data = read(safe(root, ledger))
        study = ledger.parent.parent.parent
        tasks = data.get('tasks', {})
        referenced = {attempt_id for task in tasks.values()
                      for attempt in task.get('attempts', [])[-1:]
                      for attempt_id in attempt.get('dependency_attempts', {}).values()}
        referenced.update(review.get('attempt_id') for task in tasks.values()
                          for review in task.get('reviews', []) if review.get('attempt_id'))

        def keep(value):
            if not isinstance(value, str) or not value.strip():
                return
            path = Path(value)
            path = path if path.is_absolute() else study/path
            # External skill files are outside cleanup scope. Links and
            # junctions are also excluded by safe() and are never followed.
            try:
                protected.add(safe(root, path))
            except (ValueError, OSError):
                pass

        for task in tasks.values():
            for path in task.get('inputs', []):
                keep(path)
            attempts = task.get('attempts', [])
            chosen = [a for i, a in enumerate(attempts)
                      if i == len(attempts)-1 or a.get('attempt_id') in referenced]
            for attempt in chosen:
                for name in ('inputs_sha256', 'post_acceptance_inputs_sha256', 'planned_inputs_sha256'):
                    for path in attempt.get(name, {}):
                        keep(path)
                for record in attempt.get('artifacts', []):
                    keep(record.get('path'))
                for path in attempt.get('promoted_sha256', {}):
                    keep(path)
                for path in attempt.get('target_baselines', {}):
                    keep(path)
                for source in attempt.get('skill_usage', {}).get('read_sources', []):
                    if isinstance(source, dict):
                        keep(source.get('path'))
    return protected


def make_plan(root=ROOT):
    root = Path(root).resolve()
    active = active_paths(root)
    dependencies = task_dependencies(root)
    selected = {}
    bindings = {}
    skipped = []
    cutoff = time.time() - 86400

    def bind(path):
        path = safe(root, path)
        bindings[path.relative_to(root).as_posix()] = sha(path)

    def add(path, reason):
        for p in files(root, path):
            if p in dependencies or any(p.is_relative_to(a) for a in active):
                continue
            if fs(p).stat().st_mtime > cutoff:
                continue
            rel = p.relative_to(root).as_posix()
            selected[rel] = {'path': rel, 'bytes': fs(p).stat().st_size,
                             'sha256': sha(p), 'reason': reason}

    # Caches are disposable, but do not touch live work or bytecode without source.
    for base in ['src', 'scripts', 'tests', 'workflow', 'studies', '.venv', '.venv-knowledge', '.development-runs']:
        start = root/base
        if not start.is_dir():
            continue
        for folder, dirs, names in os.walk(start, followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(folder)/d).is_symlink()
                       and not (Path(folder)/d).is_junction()]
            p = Path(folder)
            if any(p.is_relative_to(a) for a in active):
                dirs[:] = []
                continue
            if p.name == '__pycache__':
                for name in names:
                    if name.endswith('.pyc') and (p.parent/(name.split('.')[0]+'.py')).is_file():
                        add(p/name, 'rebuildable_python_bytecode')
            elif p.name == '.pytest_cache':
                add(p, 'pytest_cache')
                dirs[:] = []
            elif ('workflow' in p.parts or '.development-runs' in p.parts) and re.fullmatch(r'pytest[-_]temp|pytest-compatibility-temp|pytest_tmp_v\d+|evreg[234]', p.name):
                add(p, 'historical_test_temporary_files')
                dirs[:] = []
    add(root/'.pytest_cache', 'pytest_cache')

    # A ready, integrity-checked latest index must exist before old payloads go.
    for pointer in root.glob('studies/*/knowledge/latest.json'):
        latest = read(safe(root, pointer))
        build_id = latest['build_id']
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', build_id):
            raise ValueError('Invalid build id')
        current = safe(root, pointer.parent/'builds'/build_id)
        meta_path = current/'manifest.json'
        meta = read(safe(root, meta_path))
        valid = sha(meta_path) == latest['manifest_sha256'] and meta.get('status') == 'ready'
        for name, key in [('index.sqlite3', 'index_sha256'), ('vectors.npy', 'vectors_sha256'), ('vector_ids.json', 'vector_ids_sha256')]:
            if key in meta:
                p = safe(root, current/name)
                valid = valid and p.is_file() and sha(p) == meta[key]
        if not valid:
            skipped.append({'path': str(pointer.relative_to(root)), 'reason': 'Latest index is not usable; keep prior builds'})
            continue
        bind(pointer)
        bind(meta_path)
        for p in files(root, current):
            bind(p)
        for old in current.parent.iterdir():
            if old.is_dir() and old != current:
                for name in ['index.sqlite3', 'vectors.npy', 'vector_ids.json']:
                    add(old/name, 'superseded_index_payload')

    policy = root/'config/storage_retention.json'
    if policy.exists():
        bind(policy)
        for entry in read(policy).get('superseded_exports', []):
            old, replacement = safe(root, entry['old']), safe(root, entry['replacement'])
            # Only direct study exports; never arbitrary user-selected directories.
            for p in [old, replacement]:
                rel = p.relative_to(root)
                if len(rel.parts) != 4 or rel.parts[0] != 'studies' or rel.parts[2] != 'exports':
                    raise ValueError('Expected a direct study export folder')
            prior, new = read(old/'export_record.json'), read(replacement/'export_record.json')
            if (old == replacement or old.parent != replacement.parent
                or prior.get('status') != 'generated_unverified' or new.get('status') != 'accepted'
                or prior.get('format') != new.get('format')
                or prior.get('evidence_class') != new.get('evidence_class')
                or new.get('created_at', '') <= prior.get('created_at', '')
                or not new.get('outputs')):
                skipped.append({'path': entry['old'], 'reason': 'Replacement conditions not met'})
                continue
            bind(old/'export_record.json')
            bind(replacement/'export_record.json')
            for name, expected in new['outputs'].items():
                p = safe(root, replacement/name)
                if not p.is_relative_to(replacement) or sha(p) != expected:
                    raise ValueError('Replacement output integrity failure')
                bind(p)
            for part in ['build', 'output', 'qa']:
                add(old/part, 'superseded_unverified_export: '+entry['replacement'])

    # An installed renderer no longer needs its downloaded installer.
    for receipt in root.glob('config/renderer_receipt*.json'):
        meta = read(safe(root, receipt))
        package = safe(root, str(meta['package']).replace('\\', '/'))
        target = safe(root, str(meta['target']).replace('\\', '/'))
        if not package.is_relative_to(root/'.tools/downloads'):
            continue
        executable = safe(root, target/'App/libreoffice/program/soffice.exe')
        if package.is_file() and executable.is_file() and sha(package) == meta.get('sha256'):
            bind(receipt)
            bind(executable)
            add(package, 'verified_installer_already_extracted')
    return {'schema_version': 1, 'created_at': datetime.now(LOCAL).isoformat(), 'root': str(root),
            'entries': sorted(selected.values(), key=lambda e: e['path']), 'bindings': bindings,
            'skipped': skipped, 'protected_active_tasks': [str(a.relative_to(root)) for a in active]}


def apply_plan(root, plan):
    root = Path(root).resolve()
    if str(root) != plan['root']:
        raise ValueError('Plan belongs to another project')
    active = active_paths(root)
    dependencies = task_dependencies(root)
    marks = ledger_marks(root)
    for rel, expected in plan['bindings'].items():
        if sha(safe(root, rel)) != expected:
            raise ValueError(f'Cleanup dependency changed: {rel}')
    # Validate the complete batch before the first unlink.
    for entry in plan['entries']:
        p = safe(root, entry['path'])
        if any(p.is_relative_to(a) for a in active):
            raise ValueError(f'Task became active: {p}')
        if p in dependencies:
            raise ValueError(f'File became a task dependency: {p}')
        if not fs(p).is_file() or fs(p).stat().st_size != entry['bytes'] or sha(p) != entry['sha256']:
            raise ValueError(f'Cleanup target changed: {p}')
    removed = []
    for entry in plan['entries']:
        p = safe(root, entry['path'])
        # Detect changes during the batch too. No recursive deletion is used.
        current_marks = ledger_marks(root)
        if current_marks != marks:
            active = active_paths(root)
            dependencies = task_dependencies(root)
            marks = current_marks
        if p in dependencies or any(p.is_relative_to(a) for a in active):
            raise ValueError(f'Task dependency changed during apply: {p}')
        if sha(p) != entry['sha256']:
            raise ValueError(f'Cleanup target changed during apply: {p}')
        fs(p).unlink()
        removed.append(entry)
    prune_empty(root, removed)
    return removed


def prune_empty(root, removed):
    """Remove only empty ancestors of deleted files, never recursively."""
    root = Path(root).resolve()
    parents = set()
    active = active_paths(root)
    for entry in removed:
        for parent in safe(root, entry['path']).parents:
            if parent == root:
                break
            parents.add(parent)
    for parent in sorted(parents, key=lambda p: len(p.parts), reverse=True):
        safe(root, parent)
        if any(parent.is_relative_to(a) or a.is_relative_to(parent) for a in active):
            continue
        try:
            fs(parent).rmdir()
        except (FileNotFoundError, OSError):
            pass  # A non-empty or locked directory must be retained.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    plan = make_plan()
    counts = Counter()
    for entry in plan['entries']:
        counts[entry['reason']] += entry['bytes']
    plan['summary'] = {'files': len(plan['entries']), 'bytes': sum(counts.values()), 'bytes_by_reason': dict(counts)}
    if args.apply:
        plan['status'] = 'applying'
        target = safe(ROOT, ROOT/'workflow/tasks/storage-maintenance/current.json')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
        try:
            apply_plan(ROOT, plan)
            plan['status'] = 'completed'
        except Exception as exc:
            plan['status'] = 'incomplete'
            plan['error'] = str(exc)
            raise
        finally:
            plan['deleted_paths'] = [e['path'] for e in plan['entries'] if not fs(ROOT/e['path']).exists()]
            target.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'mode': 'apply' if args.apply else 'preview', **plan['summary'],
                      'skipped': plan['skipped'], 'protected_active_tasks': plan['protected_active_tasks']}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
