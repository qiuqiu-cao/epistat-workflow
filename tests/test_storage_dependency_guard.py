"""Cleanup must preserve the exact files still required by the task ledger."""
import importlib.util
import json
import os
from pathlib import Path
import time

import pytest
from epistat import tasks

spec=importlib.util.spec_from_file_location('cleanup_candidate',Path(__file__).resolve().parents[1]/'scripts/storage_cleanup.py')
cleanup=importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)


def old(path):
    os.utime(path,(time.time()-172800,time.time()-172800))


@pytest.mark.parametrize('target', [None, 'reports/result.md'])
def test_cleanup_keeps_accepted_candidate_even_if_target_was_promoted(tmp_path,target):
    root=tmp_path/'project';root.mkdir()
    item={'id':'accepted','role':'quality_control','goal':'Check a fixed candidate',
          'acceptance':['Evidence remains'],'inputs':[],'targets':[] if target is None else [target]}
    tasks.plan_tasks(root,[item]); ledger=tasks.task_start(root,'accepted','/root/author')
    out=Path(ledger['tasks']['accepted']['attempts'][-1]['output_dir'])
    protected=out/'pytest-temp'/'candidate.txt';protected.parent.mkdir(parents=True);protected.write_text('reviewed')
    removable=out/'pytest-temp'/'unused.txt';removable.write_text('unused')
    tasks.task_submit(root,'accepted','/root/author',[{'path':'pytest-temp/candidate.txt','target':target}],['test'])
    tasks.task_review(root,'accepted',reviewer='/root/reviewer',decision='accept',
                      checks=[{'criterion':'Evidence remains','passed':True,'evidence':'test'}],coordinator='current_codex')
    old(protected);old(removable)
    plan=cleanup.make_plan(root)
    entries={x['path'] for x in plan['entries']}
    assert protected.relative_to(root).as_posix() not in entries
    assert removable.relative_to(root).as_posix() in entries
    cleanup.apply_plan(root,plan)
    assert protected.exists() and not removable.exists()
    assert tasks.task_status(root,refresh=False)['tasks']['accepted']['state']=='accepted'


def test_apply_rechecks_newly_registered_planned_input(tmp_path):
    root=tmp_path/'project';root.mkdir()
    candidate=root/'workflow'/'pytest-temp'/'needed.txt';candidate.parent.mkdir(parents=True);candidate.write_text('later input');old(candidate)
    plan=cleanup.make_plan(root)
    assert candidate.relative_to(root).as_posix() in {x['path'] for x in plan['entries']}
    tasks.plan_tasks(root,[{'id':'new','role':'quality_control','goal':'Use this file',
                            'acceptance':['Evidence present'],'inputs':[str(candidate)],'targets':[]}])
    with pytest.raises(ValueError,match='task dependency'):
        cleanup.apply_plan(root,plan)
    assert candidate.exists()


def test_latest_attempt_dependency_on_older_attempt_is_protected(tmp_path):
    root=tmp_path/'project';root.mkdir()
    old_candidate=root/'workflow/tasks/source/attempt-old/outputs/pytest-temp/old.txt'
    old_candidate.parent.mkdir(parents=True);old_candidate.write_text('old referenced candidate');old(old_candidate)
    ignored=root/'workflow/tasks/source/attempt-old/outputs/pytest-temp/unused.txt';ignored.write_text('unused');old(ignored)
    ledger=root/'workflow/tasks/ledger.json'
    ledger.write_text(json.dumps({'tasks':{
       'source':{'state':'accepted','inputs':[],'attempts':[{'attempt_id':'old','artifacts':[{'path':str(old_candidate)}]},
                       {'attempt_id':'new','artifacts':[]}]},
       'downstream':{'state':'accepted','inputs':[],'attempts':[{'attempt_id':'down','dependency_attempts':{'source':'old'},'artifacts':[]}]}}}),encoding='utf-8')
    plan=cleanup.make_plan(root); entries={x['path'] for x in plan['entries']}
    assert old_candidate.relative_to(root).as_posix() not in entries
    assert ignored.relative_to(root).as_posix() in entries


def test_a_retained_revision_review_keeps_its_previous_candidate(tmp_path):
    root=tmp_path/'project';root.mkdir()
    item={'id':'work','role':'quality_control','goal':'Compare attempts',
          'acceptance':['Correct'],'inputs':[],'targets':[]}
    tasks.plan_tasks(root,[item]);state=tasks.task_start(root,'work','/root/author')
    first=Path(state['tasks']['work']['attempts'][-1]['output_dir'])/'pytest-temp'/'candidate.txt'
    first.parent.mkdir(parents=True);first.write_text('reviewed but revised')
    tasks.task_submit(root,'work','/root/author',[{'path':'pytest-temp/candidate.txt','target':None}],['initial'])
    tasks.task_review(root,'work',reviewer='/root/reviewer',decision='revise',
       checks=[{'criterion':'Correct','passed':False,'evidence':str(first)}],findings=['fix the evidence'])
    state=tasks.task_start(root,'work','/root/author')
    out=Path(state['tasks']['work']['attempts'][-1]['output_dir']);(out/'candidate.txt').write_text('fixed')
    tasks.task_submit(root,'work','/root/author',[{'path':'candidate.txt','target':None}],['revision'])
    tasks.task_review(root,'work',reviewer='/root/reviewer',decision='accept',
       checks=[{'criterion':'Correct','passed':True,'evidence':'fixed'}],coordinator='current_codex')
    old(first); plan=cleanup.make_plan(root)
    assert first.relative_to(root).as_posix() not in {e['path'] for e in plan['entries']}
    cleanup.apply_plan(root,plan);assert first.is_file()


@pytest.mark.parametrize('submitted',[False,True])
def test_active_target_baseline_is_not_selected_or_deleted(tmp_path,submitted):
    root=tmp_path/'project';root.mkdir();target='workflow/pytest-temp/canonical.txt'
    current=root/target;current.parent.mkdir(parents=True);current.write_text('baseline');old(current)
    item={'id':'active','role':'quality_control','goal':'Replace target',
          'acceptance':['Done'],'inputs':[],'targets':[target]}
    tasks.plan_tasks(root,[item]);state=tasks.task_start(root,'active','/root/author')
    out=Path(state['tasks']['active']['attempts'][-1]['output_dir']);(out/'candidate.txt').write_text('replacement')
    if submitted: tasks.task_submit(root,'active','/root/author',[{'path':'candidate.txt','target':target}],['update'])
    plan=cleanup.make_plan(root)
    assert target not in {e['path'] for e in plan['entries']}
    cleanup.apply_plan(root,plan);assert current.read_text()=='baseline'
    if not submitted: tasks.task_submit(root,'active','/root/author',[{'path':'candidate.txt','target':target}],['update'])
    tasks.task_review(root,'active',reviewer='/root/reviewer',decision='accept',
       checks=[{'criterion':'Done','passed':True,'evidence':'test'}],coordinator='current_codex')
    assert current.read_text()=='replacement'
