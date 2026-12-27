import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
from epistat import core, runtime


def health_module():
    spec = importlib.util.spec_from_file_location('current_health_test', core.ROOT / 'scripts/health_current.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def environment_fixture(tmp_path, monkeypatch):
    module = health_module()
    monkeypatch.setattr(sys, 'prefix', str(tmp_path / '.venv'))
    (tmp_path / 'requirements.lock').write_text('pytest==1.0\n', encoding='utf-8')
    monkeypatch.setattr(module.importlib.metadata, 'version', lambda n: '1.0')
    packages = ['survey', 'mice', 'mitools', 'jsonlite', 'renv']
    (tmp_path / 'renv.lock').write_text(json.dumps({'R': {'Version': '4.4.1'},
        'Packages': {p: {'Version': '1.0'} for p in packages}}), encoding='utf-8')
    skill = tmp_path / '.agents/skills/epistat-research/SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text('Current legitimate changed skill', encoding='utf-8')
    monkeypatch.setattr(runtime, 'resolve_rscript', lambda: {'path': 'Rscript', 'source': 'PATH'})
    output = 'R=4.4.1\n' + ''.join(p + '=1.0\n' for p in packages)
    monkeypatch.setattr(module.subprocess, 'run', lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, output, ''))
    return module


def test_current_health_ignores_frozen_legacy_snapshot(tmp_path, monkeypatch):
    module = environment_fixture(tmp_path, monkeypatch)
    report = module.current_health(tmp_path)
    assert report['status'] == 'checked_dependencies_match'
    assert report['scientific_approval'] == 'not_evaluated'
    assert not any(f['category'] == 'evidence_corrupt' for f in report['findings'])


@pytest.mark.parametrize('failure', ['timeout', 'exit', 'empty'])
def test_failed_r_probe_cannot_pass_health(tmp_path, monkeypatch, failure):
    module = environment_fixture(tmp_path, monkeypatch)
    def fail(*args, **kwargs):
        if failure == 'timeout':
            raise subprocess.TimeoutExpired('Rscript', 30)
        return subprocess.CompletedProcess(args[0], 1 if failure == 'exit' else 0, '', 'broken' if failure == 'exit' else '')
    monkeypatch.setattr(module.subprocess, 'run', fail)
    assert module.current_health(tmp_path)['status'] == 'failed'


def test_health_reads_current_document_config_not_dated_config(tmp_path, monkeypatch):
    module = environment_fixture(tmp_path, monkeypatch)
    config = tmp_path / 'config'
    config.mkdir()
    (config / 'tool_runtime.json').write_text('{}', encoding='utf-8')
    (config / 'tool_runtime_20261101.json').write_text('invalid historical json', encoding='utf-8')
    report = module.current_health(tmp_path, all_tools=True)
    assert any(f['name'] == 'document_render_docx' for f in report['findings'])
    assert not any('historical json' in f['detail'] for f in report['findings'])


@pytest.mark.skipif(os.name != 'nt', reason='Windows PowerShell launcher')
@pytest.mark.parametrize('arguments,expected,code', [([], ['status'], 0),
    (['search', 'study', '中文 phrase with spaces', '--limit', '2'],
     ['search', 'study', '中文 phrase with spaces', '--limit', '2'], 7)])
def test_launcher_from_other_cwd_keeps_arguments_and_exit_code(tmp_path, arguments, expected, code):
    shell = shutil.which('pwsh') or shutil.which('powershell')
    if not shell:
        pytest.skip('PowerShell unavailable')
    project = tmp_path / 'project with spaces'
    scripts = project / 'scripts'
    scripts.mkdir(parents=True)
    shutil.copyfile(core.ROOT / 'scripts/run.ps1', scripts / 'run.ps1')
    venv = project / '.venv'
    (venv / 'Scripts').mkdir(parents=True)
    shutil.copyfile(sys.executable, venv / 'Scripts/python.exe')
    (venv / 'pyvenv.cfg').write_text(f'home = {sys.base_prefix}\ninclude-system-site-packages = false\n', encoding='utf-8')
    package = project / 'epistat'
    package.mkdir()
    (package / '__init__.py').write_text('', encoding='utf-8')
    (package / '__main__.py').write_text('import os,sys,json\nprint(json.dumps({"cwd":os.getcwd(),"args":sys.argv[1:]}))\nsys.exit(int(os.environ["TEST_EXIT"]))\n', encoding='utf-8')
    env = os.environ.copy()
    env['TEST_EXIT'] = str(code)
    env.pop('PYTHONPATH', None)
    ps_flags = ['-NoProfile', *(['-ExecutionPolicy', 'Bypass'] if os.name == 'nt' else []), '-File', str(scripts / 'run.ps1')]
    result = subprocess.run([shell, *ps_flags, *arguments],
                            cwd=tmp_path, env=env, capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert result.returncode == code, result.stderr
    payload = json.loads(result.stdout)
    assert Path(payload['cwd']) == project
    assert payload['args'] == expected


@pytest.mark.parametrize('broken', ['python_empty', 'python_bad', 'r_empty'])
def test_broken_lock_cannot_pass_health(tmp_path, monkeypatch, broken):
    module = environment_fixture(tmp_path, monkeypatch)
    if broken.startswith('python'):
        (tmp_path / 'requirements.lock').write_text('# comment only\n' if broken == 'python_empty' else '==1.0\n', encoding='utf-8')
    else:
        (tmp_path / 'renv.lock').write_text(json.dumps({'R': {'Version': '4.4.1'}, 'Packages': {}}), encoding='utf-8')
    report = module.current_health(tmp_path)
    assert report['status'] == 'failed'
    assert any(f['category'] == 'invalid_lock' for f in report['findings'])


@pytest.mark.skipif(os.name != 'nt', reason='Windows batch launcher')
@pytest.mark.parametrize('arguments,expected,code', [
    ([], ['status'], 0),
    (['status', 'example', '--json'], ['status', 'example', '--json'], 5),
])
def test_cmd_launcher_works_without_powershell_policy_and_keeps_exit_code(tmp_path, arguments, expected, code):
    project = tmp_path / 'project with spaces'
    scripts = project / 'scripts'
    scripts.mkdir(parents=True)
    shutil.copyfile(core.ROOT / 'scripts/run.cmd', scripts / 'run.cmd')
    venv = project / '.venv'
    (venv / 'Scripts').mkdir(parents=True)
    shutil.copyfile(sys.executable, venv / 'Scripts/python.exe')
    (venv / 'pyvenv.cfg').write_text(f'home = {sys.base_prefix}\ninclude-system-site-packages = false\n', encoding='utf-8')
    package = project / 'epistat'
    package.mkdir()
    (package / '__init__.py').write_text('', encoding='utf-8')
    (package / '__main__.py').write_text('import os,sys,json\nprint(json.dumps({"cwd":os.getcwd(),"args":sys.argv[1:]}))\nsys.exit(int(os.environ["TEST_EXIT"]))\n', encoding='utf-8')
    env = os.environ.copy()
    env['TEST_EXIT'] = str(code)
    env.pop('PYTHONPATH', None)
    result = subprocess.run(['cmd', '/c', str(scripts / 'run.cmd'), *arguments],
                            cwd=tmp_path, env=env, capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert result.returncode == code, result.stderr
    payload = json.loads(result.stdout)
    assert Path(payload['cwd']) == project
    assert payload['args'] == expected

