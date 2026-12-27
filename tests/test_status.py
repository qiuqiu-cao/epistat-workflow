import json
from pathlib import Path
import sys

import pytest

from epistat import cli, status


def ledger(scope, tasks):
    file = scope / 'workflow/tasks/ledger.json'
    file.parent.mkdir(parents=True)
    file.write_text(json.dumps({'schema_version': 1, 'study_id': scope.name,
                               'study_root': str(scope.resolve()), 'revision': 3,
                               'tasks': tasks}), encoding='utf-8')
    return file


def files(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()}


def test_inventory_is_read_only_and_does_not_require_simulation_config(tmp_path, monkeypatch):
    monkeypatch.setattr(status, 'resolve_rscript', lambda: {'path': 'Rscript', 'source': 'PATH'})
    study = tmp_path / 'studies/idea_only'
    ledger(tmp_path, {'a': {'state': 'accepted', 'depends_on': []}})
    ledger(study, {'a': {'state': 'stale', 'depends_on': []},
                   'b': {'state': 'planned', 'depends_on': ['a']},
                   'c': {'state': 'running', 'depends_on': []}})
    before = files(tmp_path)
    result = status.collect_status(tmp_path)
    assert files(tmp_path) == before
    assert result['scientific_approval'] == 'not_evaluated'
    assert result['scopes'][1]['counts']['running'] == 1
    assert result['scopes'][1]['attention'][1]['blocked_by'] == ['a']
    assert result['scopes'][0]['status'] == 'recorded_only'
    assert not list(tmp_path.rglob('.ledger.lock'))


def test_bad_ledger_does_not_hide_other_studies(tmp_path, monkeypatch):
    monkeypatch.setattr(status, 'resolve_rscript', lambda: {'path': 'Rscript', 'source': 'PATH'})
    file = ledger(tmp_path, {})
    file.write_text('broken', encoding='utf-8')
    (tmp_path / 'studies/new_idea').mkdir(parents=True)
    result = status.collect_status(tmp_path)
    assert result['status'] == 'attention'
    assert result['scopes'][0]['errors']
    assert result['scopes'][1]['status'] == 'no_ledger'


def test_gate_allow_never_becomes_scientific_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(status, 'resolve_rscript', lambda: {'path': 'Rscript', 'source': 'PATH'})
    protocol = tmp_path / 'protocol'
    protocol.mkdir()
    for name, allowed in [('old', False), ('new', True)]:
        (protocol / f'method_gate_{name}.json').write_text(json.dumps({'formal_allowed': allowed}), encoding='utf-8')
    result = status.collect_status(tmp_path, 'project')
    assert {g['status'] for g in result['scopes'][0]['gates']} == {'recorded_block', 'requires_formal_review'}
    assert result['scientific_approval'] == 'not_evaluated'
    assert result['status'] == 'inventory_complete'


@pytest.mark.parametrize('name', ['../escape', 'missing'])
def test_invalid_or_missing_study_is_not_created(tmp_path, name):
    with pytest.raises(ValueError):
        status.collect_status(tmp_path, name)
    assert not list(tmp_path.iterdir())


def test_cli_project_task_scope_bypasses_simulation_config(tmp_path, monkeypatch, capsys):
    from epistat import tasks
    monkeypatch.setattr(cli, 'ROOT', tmp_path)
    def reject_config(*args):
        raise AssertionError('project tasks must not load a simulation config')
    monkeypatch.setattr(cli, 'load_config', reject_config)
    seen = []
    monkeypatch.setattr(tasks, 'task_status', lambda scope, key: seen.append((scope, key)) or {})
    monkeypatch.setattr(sys, 'argv', ['epistat', 'task', 'status', 'project'])
    cli.main()
    assert seen == [(tmp_path, None)]


def test_cli_status_reports_error_exit_without_new_files(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'ROOT', tmp_path)
    def unavailable():
        raise RuntimeError('R missing')
    monkeypatch.setattr(status, 'resolve_rscript', unavailable)
    monkeypatch.setattr(sys, 'argv', ['epistat', 'status', '--json'])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    assert json.loads(capsys.readouterr().out)['r']['status'] == 'unavailable'
    assert not list(tmp_path.iterdir())
