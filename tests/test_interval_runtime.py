"""Meaningful foundation guards, exact scientific replay and numerical references."""
import copy,json,os,shutil,subprocess
from pathlib import Path
import pytest
from epistat import interval_runtime as rt
rt.LEGACY_ENGINE=Path(os.environ.get('INTERVAL_LEGACY_ENGINE',rt.LEGACY_ENGINE))

def config():
    return dict(schema_version=2,phase='development',seed=7241,estimand='finite_population_linear_projection_coefficient_x',confidence=.95,
      methods=['complete_reference','complete_case','mean_imputation','mi_simple','mi_design'],mi=dict(imputations=2,iterations=1),
      scenarios=[dict(id='a',repetitions=2,population=dict(strata=3,clusters_per_stratum=11,cluster_size=9,sampled_clusters=[4,5,6],cluster_sd=.7),missingness=dict(mechanism='MAR',rate=.3))])

@pytest.mark.parametrize('method',['multilevel_mi','design_bootstrap_mi','new_interval','mi_multilevel','mi_design_bootstrap','mi_interval_candidate','unknown'])
def test_unsupported_requested_method_is_refused_without_output(tmp_path,method):
    cfg=config();cfg['methods'].append(method)
    with pytest.raises(rt.GuardError,match='Unsupported requested'):rt.run(cfg,tmp_path/'unused')
    assert not (tmp_path/'unused').exists()

@pytest.mark.parametrize('case',['duplicates','alias_duplicates','missing_methods','scenario_duplicate','workers9','bool_seed','nonlinear','bad_psus','bool_rate','wrong_estimand'])
def test_invalid_config_is_not_silently_changed(case):
    cfg=config();workers=1
    if case=='duplicates':cfg['methods'].append('mi_design')
    elif case=='alias_duplicates':cfg['methods'].append('complete_ref')
    elif case=='missing_methods':cfg.pop('methods')
    elif case=='scenario_duplicate':cfg['scenarios']*=2
    elif case=='workers9':workers=9
    elif case=='bool_seed':cfg['seed']=True
    elif case=='nonlinear':cfg['scenarios'][0]['nonlinear_model']='unspecified'
    elif case=='bad_psus':cfg['scenarios'][0]['population']['sampled_clusters']=[2]
    elif case=='bool_rate':cfg['scenarios'][0]['missingness']['rate']=True
    else:cfg['estimand']='structural_coefficient'
    with pytest.raises(rt.GuardError):rt.preflight(cfg,workers)

def test_formal_closed_is_real_refusal_not_new_approval_adapter(tmp_path):
    cfg=config();cfg['phase']='formal'
    with pytest.raises(rt.GuardError,match='FORMAL_CLOSED_FOUNDATION_V1'):rt.run(cfg,tmp_path/'formal')
    assert not (tmp_path/'formal').exists()

@pytest.fixture(scope='module')
def runs(tmp_path_factory):
    work=tmp_path_factory.mktemp('i');cfg=config()
    serial=rt.run(cfg,work/'s',workers=1)
    reordered=copy.deepcopy(cfg);reordered['methods'].reverse()
    parallel=rt.run(reordered,work/'p',workers=2)
    partial=rt.run(cfg,work/'r',workers=2,max_tasks=1)
    before={p.name:rt.file_sha(p) for p in (work/'r/c').glob('*.json')}
    resumed=rt.run(cfg,work/'r',workers=2,resume=True)
    assert all(rt.file_sha(work/'r/c'/name)==h for name,h in before.items())
    return dict(work=work,cfg=cfg,serial=serial,parallel=parallel,partial=partial,resumed=resumed)

def test_serial_parallel_resume_exact_science_and_rng(runs):
    assert runs['serial']['science']==runs['parallel']['science']==runs['resumed']['science']
    assert runs['partial']['status']=='incomplete' and len(runs['partial']['science'])==1
    assert runs['resumed']['status']=='complete'
    assert runs['serial']['binding_sha256']==runs['parallel']['binding_sha256']==runs['resumed']['binding_sha256']
    assert len(runs['serial']['science'])==2
    assert all(len(row['records'])==5 for row in runs['serial']['science'])

def test_measured_R_child_cpu_peak_and_threads(runs):
    for name in ['serial','parallel']:
        resource=runs[name]['resource']
        assert resource['cpu_seconds']>0 and resource['max_R_process_peak_rss_bytes']>30*1024*1024
        assert resource['threads_per_R_worker']==1
        assert all(any(d.get('parent_pid') and d['cpu_seconds']>0 for d in m['process_tree']) for m in resource['measurements'])

def test_task_and_component_streams_distinct(runs):
    rows=runs['serial']['science']
    vectors=[tuple(row['rng']['components'][c]) for row in rows for c in rt.COMPONENTS]
    assert len(set(vectors))==len(vectors)
    assert all(len(v)==7 and v[0]==10407 for v in vectors)

def test_single_explicit_method_has_dynamic_complete_set(tmp_path):
    cfg=config();cfg['methods']=['complete_ref'];cfg['scenarios'][0]['repetitions']=1
    result=rt.run(cfg,tmp_path/'one')
    assert result['status']=='complete' and result['resource']['expected_method_records']==1
    assert [r['method'] for r in result['science'][0]['records']]==['complete_reference']

@pytest.mark.parametrize('mutation',['duplicate','missing','unexpected','rng','task','digest','variance','status'])
def test_checkpoint_adversarial_content_refused(runs,mutation):
    folder=runs['work']/'s';manifest=rt.read(folder/'manifest.json')
    path=next((folder/'c').glob('*.json'));envelope=rt.read(path);data=envelope['science']
    task=next(t for t in rt.tasks_for(rt.normalize_config(runs['cfg'])) if t['task_id']==data['task_id'])
    rng=copy.deepcopy(data['rng'])
    if mutation=='duplicate':data['records'].append(copy.deepcopy(data['records'][0]))
    elif mutation=='missing':data['records'].pop()
    elif mutation=='unexpected':data['records'][0]['method']='new_interval'
    elif mutation=='rng':data['rng']['components']['sample'][1]+=1
    elif mutation=='task':data['task_id']='forged:task'
    elif mutation=='digest':data['truth']+=.1
    elif mutation=='variance':data['records'][0]['se']*=2
    else:data['records'][0]['status']='invented'
    if mutation!='digest':envelope['science_sha256']=rt.value_sha(data)
    with pytest.raises(rt.CheckpointError):rt.validate_checkpoint(envelope,rt.normalize_config(runs['cfg']),task,rng,manifest['binding_sha256'])

@pytest.mark.parametrize('mutation',['missing_file','corrupt_bytes','unregistered','changed_config','changed_source','changed_validation','snapshot'])
def test_real_resume_rejects_changed_or_forged_inputs_and_preserves_evidence(runs,tmp_path,mutation):
    original=runs['work']/'s';folder=tmp_path/'bad';shutil.copytree(original,folder)
    cfg=copy.deepcopy(runs['cfg']);extra={}
    first=next((folder/'c').glob('*.json'))
    if mutation=='missing_file':first.rename(first.with_suffix('.preserved'))
    elif mutation=='corrupt_bytes':first.write_text('broken',encoding='utf-8')
    elif mutation=='unregistered':(folder/'c/forged.json').write_text('{}')
    elif mutation=='changed_config':cfg['seed']+=1
    elif mutation=='changed_source':
        legacy=tmp_path/'legacy.R';legacy.write_bytes(rt.LEGACY_ENGINE.read_bytes()+b'\n# source change\n');extra['legacy_engine']=legacy
    elif mutation=='changed_validation':
        validation=tmp_path/'validation.json';validation.write_text('{}');extra['validation_files']=[validation]
    else:(folder/'code/runtime.R').write_text('changed')
    before={str(p.relative_to(folder)):rt.file_sha(p) for p in folder.rglob('*') if p.is_file() and 'w' not in p.relative_to(folder).parts}
    with pytest.raises(rt.GuardError):rt.run(cfg,folder,resume=True,**extra)
    assert before=={str(p.relative_to(folder)):rt.file_sha(p) for p in folder.rglob('*') if p.is_file() and 'w' not in p.relative_to(folder).parts}

def test_old_checkpoint_read_only_no_rng_upgrade(tmp_path):
    value=dict(scenario='MCAR_30',replicate=1,sample_seed=2137,records=[dict(method='complete_case',status='failed',error='preserved')])
    path=tmp_path/'legacy.json';path.write_text(json.dumps(value));before=rt.file_sha(path)
    result=rt.read_legacy_checkpoint(path)
    assert result['legacy']==value and result['read_only'] and result['rng_verified'] is False
    assert rt.file_sha(path)==before

def test_requested_failure_records_count_in_attempt_denominator(tmp_path):
    cfg=config();cfg['scenarios'][0]['repetitions']=1
    cfg['scenarios'][0]['missingness']=dict(mechanism='MCAR',rate=.999999)
    value=rt.run(cfg,tmp_path/'fail')
    records=value['science'][0]['records']
    assert len(records)==5 and value['resource']['expected_method_records']==5
    assert value['resource']['successful_records']+value['resource']['failed_records']==5
    assert any(r['status']=='failed' and r['coverage_indicator']==0 and r['estimate'] is None for r in records)
    assert next(r for r in records if r['method']=='complete_reference')['status']=='ok'
    assert value['status']=='complete'

def test_bound_validation_byte_change_refuses_resume(tmp_path):
    cfg=config();cfg['methods']=['complete_reference'];cfg['scenarios'][0]['repetitions']=1
    evidence=tmp_path/'validation.json';evidence.write_text('{"status":"test fixture"}')
    folder=tmp_path/'valid';rt.run(cfg,folder,validation_files=[evidence]);before=rt.file_sha(folder/'manifest.json')
    evidence.write_text('{"status":"changed fixture"}')
    with pytest.raises(rt.GuardError,match='binding changed'):rt.run(cfg,folder,resume=True,validation_files=[evidence])
    assert rt.file_sha(folder/'manifest.json')==before

@pytest.fixture(scope='module')
def numerical_reference(tmp_path_factory):
    work=tmp_path_factory.mktemp('n');output=work/'e.json';script=Path(__file__).parent/'reference_interval_runtime.R'
    proc=subprocess.run([rt._rscript(),'--vanilla',str(script),str(rt.R_ENGINE),str(rt.LEGACY_ENGINE),str(output)],
        env=rt._r_env(rt.PROJECT),capture_output=True)
    assert proc.returncode==0,proc.stdout.decode('utf-8',errors='replace')+proc.stderr.decode('utf-8',errors='replace')
    assert b'ALL_INTERVAL_INDEPENDENT_REFERENCES_PASSED' in proc.stdout
    return rt.read(output)

@pytest.mark.parametrize('name',['cmrg','finite_truth','independent_design','enumerated_fpc','no_missing','independent_pooling','failure_boundaries'])
def test_independent_R_numerical_reference(numerical_reference,name):
    assert name in numerical_reference
