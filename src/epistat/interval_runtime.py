"""Isolated development runtime; no scientific or formal approval is supplied.

The checkpoint set is scenario x replicate x explicit method, not a fixed five.
CMRG streams are allocated by stable task ID before scheduling any R process.
"""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
from ctypes import wintypes
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import threading
import time

VERSION = 2
PROJECT = Path(os.environ.get('EPISTAT_ROOT', Path(__file__).resolve().parents[2])).resolve()
R_ENGINE = Path(__file__).parent/'r/interval_engine.R'
LEGACY_ENGINE = PROJECT/'src/epistat/r/engine.R'
COMPONENTS = ['population','sample','missing','imputation:mi_simple','imputation:mi_design','bootstrap']
METHODS = {
 'complete_reference':dict(supported=True,definition='Restore sampled original x; survey::svyglm design variance, known FPC, residual design df',point='sample design regression',variance='design linearization',missing='complete reference'),
 'complete_case':dict(supported=True,definition='Full survey design then subset eligible complete cases; no missingness bias correction claim',point='complete-case design regression',variance='domain design linearization',missing='drop missing x within domain'),
 'mean_imputation':dict(supported=True,definition='Legacy demonstration only: domain mean x fill, design fit; imputation uncertainty ignored',point='mean-filled design regression',variance='design linearization after deterministic fill',missing='mean fill',legacy_demonstration=True),
 'mi_simple':dict(supported=True,definition='MICE norm x conditional y,z,sex; average design-fit coefficients; MIcombine finite complete df; m separate completions',point='arithmetic q_MI',variance='Ubar+(1+1/m)B',missing='ordinary MI working model'),
 'mi_design':dict(supported=True,definition='MICE norm x conditional y,z,sex,stratum,PSU,log weight; full-rank observed basis; no unsupported-PSU fallback; same q_MI and MIcombine',point='arithmetic q_MI',variance='Ubar+(1+1/m)B',missing='design-aware MI working model'),
 'multilevel_mi':dict(supported=False,reason='No source-verified validated multilevel algorithm in foundation v1'),
 'design_bootstrap_mi':dict(supported=False,reason='Original design-resampling/imputation algorithm and finite-compute variance not frozen/validated; B199/999 cost not measured'),
 'new_interval':dict(supported=False,reason='Scientific contribution/theory gate NOT_ESTABLISHED; no new statistical method implemented')}
ALIASES={'complete_ref':'complete_reference','CC':'complete_case'}

class GuardError(ValueError): pass
class CheckpointError(GuardError): pass

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode('utf-8')
def value_sha(value): return hashlib.sha256(canonical(value)).hexdigest()
def file_sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''): h.update(block)
    return h.hexdigest()
def read(path):
    with Path(path).open(encoding='utf-8') as stream:
        return json.load(stream,parse_constant=lambda x: (_ for _ in ()).throw(GuardError('Nonfinite JSON constant')))
def write_new(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8',newline='\n') as stream: json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False)
def atomic(path,value):
    path=Path(path);temp=path.with_suffix('.tmp')
    with temp.open('x',encoding='utf-8') as stream: json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False)
    temp.replace(path)
def integer(value, low, high, field):
    if type(value) is not int or not low<=value<=high: raise GuardError(f'Invalid {field}')
    return value

def normalize_config(value):
    if not isinstance(value,dict) or value.get('schema_version')!=VERSION: raise GuardError('Expected interval config schema_version 2')
    if set(value)-{'schema_version','phase','seed','estimand','confidence','methods','mi','scenarios','purpose'}: raise GuardError('Unsupported configuration fields')
    cfg=json.loads(canonical(value))
    if cfg.get('phase') not in {'development','formal'}: raise GuardError('Unknown phase')
    integer(cfg.get('seed'),1,2147483647,'seed')
    if cfg.get('estimand')!='finite_population_linear_projection_coefficient_x': raise GuardError('Unsupported estimand')
    if isinstance(cfg.get('confidence'),bool) or not isinstance(cfg.get('confidence'),(int,float)) or not .5<cfg['confidence']<1: raise GuardError('Invalid confidence')
    methods=cfg.get('methods')
    if not isinstance(methods,list) or not methods or any(not isinstance(x,str) for x in methods): raise GuardError('Explicit nonempty method list required')
    methods=[ALIASES.get(x,x) for x in methods]
    if len(set(methods))!=len(methods): raise GuardError('Duplicate method, including aliases')
    unsupported=[x for x in methods if x not in METHODS or not METHODS[x]['supported']]
    if unsupported: raise GuardError('Unsupported requested methods; none silently dropped: '+','.join(unsupported))
    cfg['methods']=sorted(methods)
    mi=cfg.get('mi',{})
    if set(mi)-{'imputations','iterations'}: raise GuardError('Unsupported MI fields')
    integer(mi.get('imputations'),2,1000,'imputations');integer(mi.get('iterations'),1,1000,'iterations')
    scenarios=cfg.get('scenarios')
    if not isinstance(scenarios,list) or not scenarios: raise GuardError('Explicit nonempty scenario list required')
    ids=[]
    for item in scenarios:
        sid=item.get('id') if isinstance(item,dict) else None
        if not isinstance(sid,str) or not sid or len(sid)>64 or any(x not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for x in sid): raise GuardError('Invalid scenario ID')
        ids.append(sid); integer(item.get('repetitions'),1,1000000,'repetitions')
        if set(item)-{'id','population','missingness','repetitions'}: raise GuardError('Unsupported scenario fields')
        p=item.get('population',{}); h=integer(p.get('strata'),1,100,'strata'); c=integer(p.get('clusters_per_stratum'),2,100000,'clusters_per_stratum')
        if set(p)-{'strata','clusters_per_stratum','cluster_size','sampled_clusters','cluster_sd'}: raise GuardError('Unsupported population fields')
        integer(p.get('cluster_size'),1,100000,'cluster_size')
        if type(p.get('cluster_sd')) not in (int,float) or not math.isfinite(p['cluster_sd']) or p['cluster_sd']<0: raise GuardError('Invalid cluster_sd')
        n=p.get('sampled_clusters')
        if not isinstance(n,list) or len(n)!=h: raise GuardError('PSU configuration must match strata')
        for k in n: integer(k,2,c,'sampled_clusters')
        if sum(n)-h-3<=0: raise GuardError('Nonpositive full-data regression design df')
        missing=item.get('missingness',{})
        if set(missing)-{'mechanism','rate'}: raise GuardError('Unsupported missingness fields')
        if missing.get('mechanism') not in {'MCAR','MAR','MNAR'}: raise GuardError('Unsupported missingness mechanism')
        rate=missing.get('rate')
        if type(rate) not in (int,float) or not math.isfinite(rate) or not 0<=rate<1: raise GuardError('Invalid missing rate')
    if len(set(ids))!=len(ids): raise GuardError('Duplicate scenario ID')
    cfg['scenarios']=sorted(scenarios,key=lambda s:s['id'])
    return cfg

def preflight(value,workers=1):
    cfg=normalize_config(value);integer(workers,1,8,'R workers')
    if cfg['phase']=='formal':
        raise GuardError('FORMAL_CLOSED_FOUNDATION_V1: scientific gate NOT_ESTABLISHED; new runtime schema/source-bound plan-review and cross-run 7-active-compute-day resource account not implemented. No legacy approval is reused.')
    return cfg

def tasks_for(cfg):
    return [dict(task_id=f'{s["id"]}:r{r:07d}',scenario_id=s['id'],replicate=r)
            for s in cfg['scenarios'] for r in range(1,s['repetitions']+1)]
def checkpoint_name(task_id): return hashlib.sha256(task_id.encode()).hexdigest()[:16]+'.json'

def _windows_measure(handle):
    class MEMORY(ctypes.Structure):
        _fields_=[('cb',wintypes.DWORD),('PageFaultCount',wintypes.DWORD),('PeakWorkingSetSize',ctypes.c_size_t),('WorkingSetSize',ctypes.c_size_t),('QuotaPeakPagedPoolUsage',ctypes.c_size_t),('QuotaPagedPoolUsage',ctypes.c_size_t),('QuotaPeakNonPagedPoolUsage',ctypes.c_size_t),('QuotaNonPagedPoolUsage',ctypes.c_size_t),('PagefileUsage',ctypes.c_size_t),('PeakPagefileUsage',ctypes.c_size_t)]
    class FT(ctypes.Structure): _fields_=[('low',wintypes.DWORD),('high',wintypes.DWORD)]
    psapi=ctypes.WinDLL('psapi',use_last_error=True); kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.POINTER(MEMORY),wintypes.DWORD]
    kernel.GetProcessTimes.argtypes=[wintypes.HANDLE,*[ctypes.POINTER(FT)]*4]
    mem=MEMORY();mem.cb=ctypes.sizeof(mem)
    memory_ok=bool(psapi.GetProcessMemoryInfo(handle,ctypes.byref(mem),mem.cb))
    fields=[FT() for _ in range(4)];cpu_ok=bool(kernel.GetProcessTimes(handle,*[ctypes.byref(x) for x in fields]))
    cpu=sum((x.high<<32)+x.low for x in fields[2:])/1e7 if cpu_ok else None
    return (mem.PeakWorkingSetSize if memory_ok else None,mem.WorkingSetSize if memory_ok else None,cpu)

def measured_process(command,env,log,timeout=3600):
    if os.name!='nt': raise GuardError('Foundation resource measurement currently implemented for Windows only')
    start=time.perf_counter(); proc=subprocess.Popen(command,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    peak=0;samples=0;timed_out=False
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    class ENTRY(ctypes.Structure):
        _fields_=[('dwSize',wintypes.DWORD),('cntUsage',wintypes.DWORD),('th32ProcessID',wintypes.DWORD),
                  ('th32DefaultHeapID',ctypes.c_size_t),('th32ModuleID',wintypes.DWORD),('cntThreads',wintypes.DWORD),
                  ('th32ParentProcessID',wintypes.DWORD),('pcPriClassBase',wintypes.LONG),('dwFlags',wintypes.DWORD),('szExeFile',wintypes.WCHAR*260)]
    kernel.CreateToolhelp32Snapshot.argtypes=[wintypes.DWORD,wintypes.DWORD];kernel.CreateToolhelp32Snapshot.restype=wintypes.HANDLE
    kernel.Process32FirstW.argtypes=[wintypes.HANDLE,ctypes.POINTER(ENTRY)];kernel.Process32NextW.argtypes=kernel.Process32FirstW.argtypes
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    handles={proc.pid:wintypes.HANDLE(int(proc._handle))};details={proc.pid:dict(pid=proc.pid,image=str(command[0]),cpu_seconds=None,peak_rss_bytes=0)}
    def discover():
        snapshot=kernel.CreateToolhelp32Snapshot(2,0)
        if snapshot in (None,ctypes.c_void_p(-1).value): return
        entries=[];entry=ENTRY();entry.dwSize=ctypes.sizeof(entry)
        ok=kernel.Process32FirstW(snapshot,ctypes.byref(entry))
        while ok:
            entries.append((int(entry.th32ProcessID),int(entry.th32ParentProcessID),entry.szExeFile))
            ok=kernel.Process32NextW(snapshot,ctypes.byref(entry))
        kernel.CloseHandle(snapshot)
        for _ in range(4):
            for pid,parent,image in entries:
                if parent in handles and pid not in handles:
                    handle=kernel.OpenProcess(0x0400|0x0010,False,pid)
                    if handle:
                        handles[pid]=handle;details[pid]=dict(pid=pid,parent_pid=parent,image=image,cpu_seconds=None,peak_rss_bytes=0)
    while True:
        discover()
        for pid,handle in handles.items():
            rss,current,seconds=_windows_measure(handle)
            if rss is not None:
                peak=max(peak,rss);details[pid]['peak_rss_bytes']=max(details[pid]['peak_rss_bytes'],rss);samples+=1
            if seconds is not None: details[pid]['cpu_seconds']=seconds
        if proc.poll() is not None: break
        if time.perf_counter()-start>timeout: proc.kill();timed_out=True
        time.sleep(.02)
    stdout,stderr=proc.communicate()
    for pid,handle in handles.items():
        if pid!=proc.pid: kernel.CloseHandle(handle)
    Path(log).write_bytes(stdout+stderr)
    return dict(command=[str(x) for x in command],pid=proc.pid,exit_code=proc.returncode,wall_seconds=time.perf_counter()-start,
         cpu_seconds=sum(v['cpu_seconds'] or 0 for v in details.values()),peak_rss_bytes=peak or None,rss_samples=samples,
         process_tree=list(details.values()),measurement='Windows Toolhelp descendant tracking; per-PID PeakWorkingSetSize and kernel+user GetProcessTimes; 20ms discovery; maximum single descendant peak, CPU summed over launcher and R children',
         timed_out=timed_out,log=dict(path=str(log),sha256=file_sha(log)))

def _r_env(project):
    env=os.environ.copy();env.update(R_LIBS_USER=str(project/'.r-library'),LC_ALL='English_United States.utf8',LANG='English_United States.utf8',
         OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='1',NUMEXPR_NUM_THREADS='1')
    return env
def _rscript():
    return os.environ.get('EPISTAT_RSCRIPT') or shutil.which('Rscript') or 'D:/R/bin/Rscript.exe'
def _runtime_dependency_bindings(plan,rscript):
    """Hash R loaded namespaces + base runtime and Python stdlib runtime supersets.

    Does not claim every hashed dependency was semantically used. R task receipts
    record actual loaded namespaces, which must be a subset of this binding.
    """
    files={}
    def add(path):
        path=Path(path)
        if path.is_file(): files[str(path.resolve())]=file_sha(path)
    add(sys.executable);add(rscript)
    pybase=Path(sys.base_prefix)
    for path in (pybase/'Lib').rglob('*.py'):
        if 'site-packages' not in path.parts and 'test' not in path.parts: add(path)
    for directory in [pybase/'DLLs',Path(plan['R_home'])/'bin']:
        if directory.exists():
            for path in directory.rglob('*'):
                if path.suffix.lower() in {'.pyd','.dll','.exe'}: add(path)
    for path in pybase.glob('python*.dll'): add(path)
    for dep in plan['dependencies']:
        base=Path(dep['path'])
        add(base/'DESCRIPTION');add(base/'NAMESPACE')
        for folder in ['R','libs']:
            if (base/folder).is_dir():
                for path in (base/folder).rglob('*'):
                    if path.is_file(): add(path)
    return dict(python_version=platform.python_version(),R_version=plan['R'],R_loaded_namespaces=plan['dependencies'],
                files_sha256=dict(sorted(files.items())),scope='Version and executable code superset; actual R task namespaces separately retained')

def _r_call(engine,job,path,env,name):
    jobfile=path/(name+'.job.json');outfile=path/(name+'.out.json');log=path/(name+'.log')
    job=dict(job,output=str(outfile));write_new(jobfile,job)
    measurement=measured_process([_rscript(),'--vanilla',str(engine),str(jobfile)],env,log)
    measurement['job']={'path':str(jobfile),'sha256':file_sha(jobfile)}
    value=read(outfile) if measurement['exit_code']==0 and outfile.exists() else None
    return value,measurement

def failure_records(methods,error):
    return [dict(method=m,status='failed',error=error,error_code='task_execution_error',estimate=None,variance=None,se=None,df=None,
                 lower=None,upper=None,covered=None,n=None,variance_decomposition=None,warnings=[]) for m in methods]

def validate_checkpoint(value,cfg,task,rng,binding):
    if not isinstance(value,dict) or value.get('schema_version')!=VERSION: raise CheckpointError('Checkpoint schema mismatch')
    data=value.get('science'); expected=value.get('science_sha256')
    if not isinstance(data,dict) or value_sha(data)!=expected: raise CheckpointError('Checkpoint science digest mismatch')
    if value.get('binding_sha256')!=binding: raise CheckpointError('Checkpoint source/config/dependency binding mismatch')
    for key in ['task_id','scenario_id','replicate']:
        if data.get(key)!=task[key]: raise CheckpointError('Checkpoint task mismatch '+key)
    if data.get('rng')!=rng: raise CheckpointError('Checkpoint random stream mismatch')
    records=data.get('records')
    if not isinstance(records,list) or sorted(r.get('method','') for r in records)!=cfg['methods']: raise CheckpointError('Missing/duplicate/unexpected method records')
    for r in records:
        if r.get('status') not in {'ok','failed'}: raise CheckpointError('Unknown method status')
        if r['status']=='failed':
            if not isinstance(r.get('error'),str) or not r['error']: raise CheckpointError('Failure without error')
            if any(r.get(k) is not None for k in ['estimate','variance','se','df','lower','upper','covered']): raise CheckpointError('Failed method with partial unvalidated inference')
            continue
        for k in ['estimate','variance','se','df','lower','upper']:
            if type(r.get(k)) not in (int,float) or not math.isfinite(r[k]): raise CheckpointError('Invalid scientific number '+k)
        if r['variance']<=0 or r['df']<=0 or not math.isclose(r['se']**2,r['variance'],rel_tol=1e-12,abs_tol=1e-14): raise CheckpointError('Inconsistent variance/SE/df')
        if not r['lower']<=r['estimate']<=r['upper'] or type(r.get('covered')) is not bool: raise CheckpointError('Invalid interval/coverage field')
        parts=r.get('variance_decomposition')
        if not isinstance(parts,dict) or any(type(parts.get(k)) not in (int,float) or not math.isfinite(parts[k]) or parts[k]<0 for k in ['within','between','finite_m_addition','total']): raise CheckpointError('Invalid variance decomposition')
        if not math.isclose(parts['total'],r['variance'],rel_tol=1e-12) or not math.isclose(parts['within']+parts['between']+parts['finite_m_addition'],r['variance'],rel_tol=1e-10,abs_tol=1e-14): raise CheckpointError('Variance decomposition mismatch')
    return data

def read_legacy_checkpoint(path):
    value=read(path)
    if value.get('schema_version')==VERSION: raise GuardError('Use strict v2 checker for new checkpoints')
    if not isinstance(value.get('records'),list) or any(not isinstance(r,dict) or 'method' not in r or 'status' not in r for r in value['records']): raise GuardError('Unknown legacy checkpoint')
    return dict(schema_version=1,read_only=True,legacy=value,rng_verified=False,
                warning='Legacy scalar seeds are retained verbatim; no conversion to CMRG or new run binding')

def run(value,run_dir,workers=1,resume=False,max_tasks=None,project=None,legacy_engine=None,validation_files=None):
    start=time.perf_counter();cfg=preflight(value,workers)
    project=Path(project or PROJECT).resolve();legacy=Path(legacy_engine or LEGACY_ENGINE).resolve();engine=R_ENGINE.resolve()
    folder=Path(run_dir).resolve()
    # Short run/task leaf paths are intentional on Windows; no long-path global policy modification.
    if os.name=='nt' and len(str(folder/'w/0123456789abcdef.job.json'))>=250: raise GuardError('Choose a shorter run path under the authorized output directory')
    if max_tasks is not None: integer(max_tasks,0,100000000,'max_tasks')
    existed=folder.exists()
    if existed and not resume: raise GuardError('Run directory exists; use explicit resume, never overwrite')
    if not existed and resume: raise GuardError('Resume requires existing run directory')
    folder.mkdir(parents=True,exist_ok=True);work=folder/'w';work.mkdir(exist_ok=True)
    sources={'python_runtime':dict(path=str(Path(__file__).resolve()),sha256=file_sha(__file__)),
             'r_runtime':dict(path=str(engine),sha256=file_sha(engine)),'legacy_helpers':dict(path=str(legacy),sha256=file_sha(legacy))}
    initializer=Path(__file__).parent/'__init__.py'
    if initializer.exists(): sources['package_initializer']=dict(path=str(initializer.resolve()),sha256=file_sha(initializer))
    validations={str(Path(p).resolve()):file_sha(p) for p in (validation_files or [])}
    env=_r_env(project);tasklist=tasks_for(cfg);ids=[t['task_id'] for t in tasklist]
    if len(set(checkpoint_name(x) for x in ids))!=len(ids): raise GuardError('Checkpoint filename collision')
    # New setup names preserve earlier attempts, including a rejected resume's actual probe.
    setup='p'+str(time.time_ns())
    plan,plan_measure=_r_call(engine,dict(operation='plan',legacy_engine=str(legacy),seed=cfg['seed'],phase=cfg['phase'],task_ids=ids),work,env,setup)
    if plan is None: raise GuardError('R stream/dependency plan failed; inspect retained log '+plan_measure['log']['path'])
    rngs={x['task_id']:x for x in plan['streams']}
    if set(rngs)!=set(ids): raise GuardError('R stream plan task set mismatch')
    deps=_runtime_dependency_bindings(plan,_rscript())
    binding=dict(schema_version=VERSION,config=cfg,methods={m:METHODS[m] for m in cfg['methods']},
                 source_sha256={k:v['sha256'] for k,v in sources.items()},dependencies=deps,validation_sha256=validations,
                 rng_plan=rngs,phase=cfg['phase'],blas_threads=1)
    binding_sha=value_sha(binding);mf=folder/'manifest.json';cpdir=folder/'c';cpdir.mkdir(exist_ok=True)
    if existed:
        manifest=read(mf)
        if manifest.get('schema_version')!=VERSION or manifest.get('binding_sha256')!=binding_sha or manifest.get('binding')!=binding: raise GuardError('Resume refused: source/config/dependency/validation/RNG binding changed; original files preserved')
        for relative,expected in manifest.get('source_snapshots',{}).items():
            if file_sha(folder/relative)!=expected: raise GuardError('Executed source snapshot changed')
    else:
        snap=folder/'code';snap.mkdir()
        snapshots={}
        names={'python_runtime':'runtime.py','r_runtime':'runtime.R','legacy_helpers':'legacy.R','package_initializer':'init.py'}
        for key,name in ((k,names[k]) for k in sources):
            data=Path(sources[key]['path']).read_bytes();path=snap/name
            with path.open('xb') as stream: stream.write(data)
            snapshots['code/'+name]=file_sha(path)
        manifest=dict(schema_version=VERSION,binding=binding,binding_sha256=binding_sha,source_originals=sources,
              source_snapshots=snapshots,completed={},attempts=[],status='incomplete',formal_execution_enabled=False,
              expected_tasks=ids,method_definitions=binding['methods'],failure_denominator_policy='Every requested task and method retained; failed records never dropped')
        write_new(folder/'config.json',cfg);write_new(mf,manifest)
    if read(folder/'config.json')!=cfg: raise GuardError('Frozen execution config changed')
    # Existing registered files are checked before any missing work is scheduled.
    actual={p.name for p in cpdir.glob('*.json')};registered=set(manifest['completed'])
    if registered-set(checkpoint_name(t['task_id']) for t in tasklist): raise CheckpointError('Unexpected registered checkpoint task')
    if any(p.suffix!='.json' or not p.is_file() for p in cpdir.iterdir()): raise CheckpointError('Unexpected checkpoint directory entry')
    if actual!=registered: raise CheckpointError('Unregistered/forged or missing checkpoint files; preserve and investigate')
    completed={}
    for task in tasklist:
        name=checkpoint_name(task['task_id'])
        if name in registered:
            p=cpdir/name
            if file_sha(p)!=manifest['completed'][name]: raise CheckpointError('Checkpoint file SHA mismatch; corrupt bytes retained')
            completed[task['task_id']]=validate_checkpoint(read(p),cfg,task,rngs[task['task_id']],binding_sha)
    pending=[t for t in tasklist if t['task_id'] not in completed]
    if max_tasks is not None: pending=pending[:max_tasks]
    scenarios={x['id']:x for x in cfg['scenarios']}
    # Execute R/legacy snapshots, while Python orchestration is bound to its live source and checked after execution.
    def perform(task):
        tid=task['task_id'];name=checkpoint_name(tid)[:-5]+'_'+str(time.time_ns())[-8:]
        job=dict(operation='task',legacy_engine=str(folder/'code/legacy.R'),config=cfg,scenario=scenarios[task['scenario_id']],
                 task_id=tid,replicate=task['replicate'],rng=rngs[tid])
        result,measurement=_r_call(folder/'code/runtime.R',job,work,env,name)
        if result is None or result.get('worker_error'):
            result=dict(task,truth=None,population_n=None,sample_n=None,missing_fraction=None,rng=rngs[tid],
                 records=failure_records(cfg['methods'],(result or {}).get('worker_error','R process failed; '+measurement['log']['path'])))
        actualdeps=result.pop('dependencies',[])
        expecteddeps={d['name']:d for d in plan['dependencies']}
        if any(d['name'] not in expecteddeps or d!=expecteddeps[d['name']] for d in actualdeps): raise GuardError('Unbound actual R dependency; preserve worker output for audit')
        result['records']=sorted(result['records'],key=lambda x:x['method'])
        for record in result['records']: record['coverage_indicator']=int(record['status']=='ok' and record['covered'])
        envelope=dict(schema_version=VERSION,binding_sha256=binding_sha,science=result,science_sha256=value_sha(result),
                      execution=measurement,actual_R_dependencies=actualdeps)
        validate_checkpoint(envelope,cfg,task,rngs[tid],binding_sha)
        return task,envelope
    measurements=[plan_measure]
    # Every normal method failure is a checkpoint. Execution-integrity errors abort without deleting evidence.
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures=[executor.submit(perform,t) for t in pending]
        for future in as_completed(futures):
            task,envelope=future.result();name=checkpoint_name(task['task_id']);path=cpdir/name
            write_new(path,envelope);manifest['completed'][name]=file_sha(path)
            completed[task['task_id']]=envelope['science'];measurements.append(envelope['execution'])
            atomic(mf,manifest)
    for key,row in sources.items():
        if file_sha(row['path'])!=row['sha256']: raise GuardError('Source changed during execution; do not accept run')
    for path,expected in deps['files_sha256'].items():
        if file_sha(path)!=expected: raise GuardError('Dependency changed during execution')
    for path,expected in validations.items():
        if file_sha(path)!=expected: raise GuardError('Validation evidence changed during execution')
    expected_records=len(tasklist)*len(cfg['methods'])
    successful=sum(r['status']=='ok' for data in completed.values() for r in data['records'])
    failed=sum(r['status']=='failed' for data in completed.values() for r in data['records'])
    manifest['status']='complete' if len(completed)==len(tasklist) and successful+failed==expected_records else 'incomplete'
    attempt=dict(workers=workers,threads_per_R_worker=1,wall_seconds=time.perf_counter()-start,
          cpu_seconds=sum(x['cpu_seconds'] or 0 for x in measurements),max_R_process_peak_rss_bytes=max(x['peak_rss_bytes'] or 0 for x in measurements),
          memory_scope='Maximum actual per-R-process OS peak; not simultaneous aggregate RSS. Python orchestrator excluded.',
          requested_tasks=len(tasklist),executed_this_attempt=len(pending),completed_tasks=len(completed),
          expected_method_records=expected_records,successful_records=successful,failed_records=failed,measurements=measurements)
    manifest['attempts'].append(attempt);atomic(mf,manifest)
    return dict(status=manifest['status'],binding_sha256=binding_sha,science=[completed[t['task_id']] for t in tasklist if t['task_id'] in completed],
                resource=attempt,run_dir=str(folder),formal_execution_enabled=False)

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='operation',required=True)
    sub.add_parser('methods')
    check=sub.add_parser('preflight');check.add_argument('--config',required=True);check.add_argument('--workers',type=int,default=1)
    runp=sub.add_parser('run');runp.add_argument('--config',required=True);runp.add_argument('--out',required=True);runp.add_argument('--workers',type=int,default=1)
    runp.add_argument('--resume',action='store_true');runp.add_argument('--max-tasks',type=int);runp.add_argument('--project-root');runp.add_argument('--legacy-engine');runp.add_argument('--validation',action='append',default=[])
    legacy=sub.add_parser('read-legacy');legacy.add_argument('--checkpoint',required=True)
    args=parser.parse_args(argv)
    try:
        if args.operation=='methods':result=METHODS
        elif args.operation=='preflight':result=dict(config=preflight(read(args.config),args.workers),status='development_only',formal_execution_enabled=False)
        elif args.operation=='read-legacy':result=read_legacy_checkpoint(args.checkpoint)
        else:result=run(read(args.config),args.out,args.workers,args.resume,args.max_tasks,args.project_root,args.legacy_engine,args.validation)
        print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    except (GuardError,OSError,json.JSONDecodeError) as error:
        print(json.dumps(dict(status='refused',error=str(error),formal_execution_enabled=False),ensure_ascii=False),file=sys.stderr)
        return 2
    return 0

if __name__=='__main__': raise SystemExit(main())
