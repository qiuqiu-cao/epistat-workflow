"""Deletion guards must fail before changing any project file."""
import importlib.util
import json
import os
from pathlib import Path
import time

import pytest

SPEC = importlib.util.spec_from_file_location('storage_cleanup', Path(__file__).parents[1]/'scripts/storage_cleanup.py')
cleanup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cleanup)


def write(root, rel, value='old'):
    p = root/rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(value) if isinstance(value, dict) else value, encoding='utf-8')
    os.utime(p, (time.time()-172800, time.time()-172800))
    return p


def test_raw_and_runtime_are_preserved(tmp_path):
    raw = write(tmp_path, 'studies/a/data/raw/original.xpt')
    dll = write(tmp_path, '.venv/runtime.dll')
    source = write(tmp_path, 'src/example.py')
    cached = write(tmp_path, 'src/__pycache__/example.cpython-313.pyc')
    orphan = write(tmp_path, 'src/__pycache__/binary_only.cpython-313.pyc')
    plan = cleanup.make_plan(tmp_path)
    cleanup.apply_plan(tmp_path, plan)
    assert not cached.exists()
    assert all(p.exists() for p in [raw, dll, source, orphan])


def test_changed_file_aborts_whole_batch(tmp_path):
    a = write(tmp_path, 'src/__pycache__/a.cpython-313.pyc')
    write(tmp_path, 'src/a.py')
    b = write(tmp_path, 'src/__pycache__/b.cpython-313.pyc')
    write(tmp_path, 'src/b.py')
    plan = cleanup.make_plan(tmp_path)
    b.write_text('changed')
    with pytest.raises(ValueError, match='changed'):
        cleanup.apply_plan(tmp_path, plan)
    assert a.exists() and b.exists()


def test_newly_active_task_blocks_deletion(tmp_path):
    target = write(tmp_path, 'workflow/tasks/task/attempt/outputs/pytest-temp/fixture.json')
    ledger = write(tmp_path, 'workflow/tasks/ledger.json', {'tasks': {'task': {'state': 'accepted'}}})
    plan = cleanup.make_plan(tmp_path)
    ledger.write_text(json.dumps({'tasks': {'task': {'state': 'running'}}}))
    with pytest.raises(ValueError, match='active'):
        cleanup.apply_plan(tmp_path, plan)
    assert target.exists()
    assert not cleanup.make_plan(tmp_path)['entries']


@pytest.mark.parametrize('path', ['../outside', '.', 'a/../../outside'])
def test_path_boundary(tmp_path, path):
    with pytest.raises(ValueError):
        cleanup.safe(tmp_path, path)


def test_failed_latest_preserves_old_index(tmp_path):
    old = write(tmp_path, 'studies/a/knowledge/builds/old/index.sqlite3')
    meta = write(tmp_path, 'studies/a/knowledge/builds/new/manifest.json', {'status': 'failed'})
    write(tmp_path, 'studies/a/knowledge/latest.json', {'build_id': 'new', 'manifest_sha256': cleanup.sha(meta)})
    plan = cleanup.make_plan(tmp_path)
    assert not plan['entries']
    assert plan['skipped']
    assert old.exists()


def test_ready_latest_preserved_and_bound(tmp_path):
    old = write(tmp_path, 'studies/a/knowledge/builds/old/index.sqlite3')
    new = write(tmp_path, 'studies/a/knowledge/builds/new/index.sqlite3', 'new')
    meta = write(tmp_path, 'studies/a/knowledge/builds/new/manifest.json', {'status': 'ready', 'index_sha256': cleanup.sha(new)})
    write(tmp_path, 'studies/a/knowledge/latest.json', {'build_id': 'new', 'manifest_sha256': cleanup.sha(meta)})
    plan = cleanup.make_plan(tmp_path)
    cleanup.apply_plan(tmp_path, plan)
    assert not old.exists() and new.exists() and meta.exists()


def test_unaccepted_newer_export_cannot_replace(tmp_path):
    old = 'studies/a/exports/old'
    new = 'studies/a/exports/new'
    artifact = write(tmp_path, old+'/output/manuscript.docx')
    write(tmp_path, old+'/export_record.json', {'status': 'generated_unverified'})
    write(tmp_path, new+'/export_record.json', {'status': 'generated_unverified'})
    write(tmp_path, 'config/storage_retention.json', {'superseded_exports': [{'old': old, 'replacement': new}]})
    plan = cleanup.make_plan(tmp_path)
    assert not plan['entries'] and plan['skipped'] and artifact.exists()
