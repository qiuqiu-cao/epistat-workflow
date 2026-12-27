"""Evidence-state and preflight regressions for the capability interface."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

import pytest


@pytest.fixture(scope='module')
def capability_module():
    scripts = Path(__file__).resolve().parents[1]/'scripts'
    sys.path.insert(0, str(Path.cwd()/'scripts'))
    spec = importlib.util.spec_from_file_location('capability_quality_candidate', scripts/'research_capabilities.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def row_for(capability, state='VERIFIED'):
    common = {'evidence_state': state, 'evidence': []}
    if capability == 'idea-development':
        common.update({k: 'bounded' for k in ('public_health_significance', 'estimand', 'limitation',
                     'suspected_cause', 'design_principle', 'method_definition', 'closest_competitors',
                     'decisive_experiment', 'falsifier', 'boundaries')})
        return {'contributions': [common]}
    common.update({k: 'bounded' for k in ('query', 'search_date', 'source_id', 'task', 'assumptions',
                  'original_algorithm_location', 'difference', 'alternative_explanations', 'decision')})
    return {'comparisons': [common]}


@pytest.mark.parametrize('capability,key', [('idea-development','contributions'), ('innovation-audit','comparisons')])
def test_verified_requires_valid_binding_but_never_grants_science(capability_module,tmp_path,capability,key):
    row = row_for(capability)
    result = capability_module.check_capability(tmp_path, capability, row)
    assert not result['structure_valid'] and any('VERIFIED needs' in e for e in result['issues'])
    source=tmp_path/'source.txt'; source.write_text('actual local source',encoding='utf-8')
    row[key][0]['evidence']=[{'path':str(source),'sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'location':'section 1'}]
    result = capability_module.check_capability(tmp_path, capability, row)
    assert result['structure_valid'] and len(result['checked_file_bindings']) == 1
    assert result['scientific_review_status']=='UNVERIFIED' and result['completion_effect']=='none'
    source.write_text('changed',encoding='utf-8')
    assert not capability_module.check_capability(tmp_path, capability, row)['structure_valid']


@pytest.mark.parametrize('state', ['UNKNOWN','UNVERIFIED','PROVISIONAL','INFERRED','PROVIDED'])
def test_uncertain_states_without_sources_remain_gaps(capability_module,tmp_path,state):
    result=capability_module.check_capability(tmp_path,'idea-development',row_for('idea-development',state))
    assert result['structure_valid'] and result['gaps']
    assert result['scientific_review_status']=='UNVERIFIED'


@pytest.mark.parametrize('state', ['MADE_UP', 'verified', None, [], {}])
def test_invalid_state_is_an_issue_not_a_crash(capability_module,tmp_path,state):
    result=capability_module.check_capability(tmp_path,'idea-development',row_for('idea-development',state))
    assert not result['structure_valid'] and any('invalid evidence_state' in e for e in result['issues'])


@pytest.mark.parametrize('missing', ['workflow.md','template.json','config/research_tools.json'])
def test_missing_capability_resource_is_checked_before_route(capability_module,tmp_path,monkeypatch,missing):
    for rel in ('config/research_capabilities.json','config/research_tools.json','workflow.md','template.json'):
        p=tmp_path/rel; p.parent.mkdir(parents=True,exist_ok=True); p.write_text('{}',encoding='utf-8')
    (tmp_path/missing).unlink()
    called=[]
    monkeypatch.setattr(capability_module,'route',lambda *args: called.append(args))
    catalog={'capabilities': {'demo': {'stage':'idea','conditions':[], 'workflow_reference':'workflow.md',
                                      'templates':['template.json'],'title':'t','purpose':'p','boundary':'b','commands':[]}}}
    with pytest.raises((ValueError,OSError)):
        capability_module.capability_route(tmp_path,{},catalog,'demo','example')
    assert called==[] and not (tmp_path/'studies').exists()


@pytest.mark.parametrize('field,value', [('commands',None),('commands',['']),('conditions','bad'),('templates','bad'),('title','')])
def test_invalid_capability_spec_cannot_leave_partial_packet(capability_module,tmp_path,monkeypatch,field,value):
    item={'stage':'idea','conditions':[], 'title':'t','purpose':'p','boundary':'b','commands':[]}
    item[field]=value
    called=[]; monkeypatch.setattr(capability_module,'route',lambda *args: called.append(args))
    with pytest.raises(ValueError):
        capability_module.capability_route(tmp_path,{}, {'capabilities':{'demo':item}}, 'demo','example')
    assert not called


def test_verified_cannot_bind_source_outside_project(capability_module,tmp_path):
    project=tmp_path/'project';project.mkdir()
    source=tmp_path/'outside.txt';source.write_text('other',encoding='utf-8')
    artifact=row_for('idea-development'); artifact['contributions'][0]['evidence']=[
        {'path':str(source),'sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'location':'x'}]
    result=capability_module.check_capability(project,'idea-development',artifact)
    assert not result['structure_valid'] and not result['checked_file_bindings']


@pytest.mark.parametrize('capability,key', [('idea-development','contributions'),('innovation-audit','comparisons')])
@pytest.mark.parametrize('location', ['', '   ', None, {}, ['p1']])
def test_verified_binding_requires_meaningful_string_location(capability_module,tmp_path,capability,key,location):
    source=tmp_path/'source.txt';source.write_text('known evidence',encoding='utf-8')
    artifact=row_for(capability);artifact[key][0]['evidence']=[
        {'path':str(source),'sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'location':location}]
    result=capability_module.check_capability(tmp_path,capability,artifact)
    assert not result['structure_valid'] and not result['checked_file_bindings']


@pytest.mark.parametrize('contents', ['{broken', '[]', 'null', '{"schema_version": 2}'])
def test_malformed_tool_registry_fails_before_route(capability_module,tmp_path,monkeypatch,contents):
    config=tmp_path/'config';config.mkdir()
    (config/'research_capabilities.json').write_text('{}',encoding='utf-8')
    (config/'research_tools.json').write_text(contents,encoding='utf-8')
    catalog={'capabilities':{'demo':{'stage':'idea','conditions':[],'title':'t','purpose':'p','boundary':'b','commands':[]}}}
    called=[];monkeypatch.setattr(capability_module,'route',lambda *args: called.append(args))
    with pytest.raises(ValueError): capability_module.capability_route(tmp_path,{},catalog,'demo','example')
    assert not called


@pytest.mark.parametrize('which', ['research_capabilities.json','research_tools.json'])
@pytest.mark.parametrize('version', [True, False, 1.0, '1', 2, None])
def test_registry_version_is_exact_integer_not_boolean(capability_module,tmp_path,monkeypatch,which,version):
    config=tmp_path/'config';config.mkdir()
    for name in ['research_capabilities.json','research_tools.json']:
        (config/name).write_text('{}',encoding='utf-8')
    (config/which).write_text(json.dumps({'schema_version':version}),encoding='utf-8')
    catalog={'capabilities':{'demo':{'stage':'idea','conditions':[],'title':'t','purpose':'p','boundary':'b','commands':[]}}}
    called=[];monkeypatch.setattr(capability_module,'route',lambda *args: called.append(args))
    with pytest.raises(ValueError,match='schema_version'):
        capability_module.capability_route(tmp_path,{},catalog,'demo','example')
    assert not called
