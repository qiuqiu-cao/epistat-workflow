"""Verify candidate decisions and exact claim bindings; never approve science.

Standalone, standard-library-only interface. Independent reviewers still assess
whether candidates are substantively different and sources support the claims.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path
import re

CARD_FIELDS = ('public_health_significance', 'estimand', 'limitation',
    'suspected_cause', 'design_principle', 'method_definition',
    'closest_competitors', 'decisive_experiment', 'falsifier', 'boundaries',
    'evidence_state', 'distinct_axis', 'decision_reason', 'readiness')
CONTRACT_FIELDS = ('estimand', 'point_estimator', 'available_information', 'compute_limit')
RELEASE_FLAGS = {'formal_permission','formal_ready','scientific_approval','formal_allowed','new_method_validated'}
EVIDENCE_CLASSES = {'external_literature','external_metadata','internal_theory','simulation_result','protocol','draft'}
QUALITY_VERDICTS = ('supported','supported_with_stated_limits','partially_supported',
    'unverified','not_assessable','unmet','not_established','rejected')

def substantive(value):
    if isinstance(value,str):return bool(value.strip())
    if isinstance(value,list):return bool(value) and all(substantive(v) for v in value)
    if isinstance(value,dict):return bool(value) and any(substantive(v) for v in value.values())
    return False

def release_issues(value,location='artifact'):
    problems=[]
    if isinstance(value,dict):
        for key,child in value.items():
            loc=location+'.'+str(key)
            if key in RELEASE_FLAGS and (type(child) is not bool or child):
                problems.append(loc+': capability checks cannot grant release; explicit Boolean false required')
            problems.extend(release_issues(child,loc))
    elif isinstance(value,list):
        for i,child in enumerate(value):problems.extend(release_issues(child,f'{location}[{i}]'))
    return problems

def source_catalog(root,row,base):
    # This is a bound identity catalogue, never a scientific source itself.
    if not isinstance(row,dict):raise ValueError('External evidence requires a bound source_catalog')
    b=dict(row,location=row.get('location','/records'))
    checked=binding(root,b,base)
    value=read(checked['path'])
    records=value.get('records') if isinstance(value,dict) else None
    if not isinstance(records,list):raise ValueError('Source catalogue requires records')
    return records

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def read(path):
    # Reject nonstandard NaN/Infinity instead of allowing NaN to evade comparisons.
    return json.loads(Path(path).read_text(encoding='utf-8-sig'),
        parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonfinite JSON: '+value)))

def pointer(value, location):
    if not isinstance(location, str) or not location.startswith('/'):
        raise ValueError('A JSON pointer must start with /')
    for token in location[1:].split('/'):
        if re.search(r'~(?![01])', token):
            raise ValueError('Invalid RFC6901 escape')
        key = token.replace('~1','/').replace('~0','~')
        if isinstance(value, list):
            if not re.fullmatch(r'0|[1-9][0-9]*', key):
                raise ValueError('Invalid array index')
            value = value[int(key)]
        elif isinstance(value, dict):
            value = value[key]
        else:
            raise ValueError('Pointer traverses a scalar')
    return value

def finite_number(value):
    return type(value) in (int,float) and math.isfinite(value)

def binding(root, row, base=None, catalog=None):
    if not isinstance(row,dict) or not isinstance(row.get('location'),str) or not row['location'].strip():
        raise ValueError('Evidence requires path, SHA-256 and location')
    if not isinstance(row.get('path'),str) or not row['path']:
        raise ValueError('Missing evidence path')
    p = Path(row['path'])
    p = (p if p.is_absolute() else Path(base or root)/p).resolve()
    if not p.is_relative_to(Path(root).resolve()) or not p.is_file():
        raise ValueError('Evidence missing or outside project')
    if not re.fullmatch(r'[a-f0-9]{64}',str(row.get('sha256',''))) or digest(p)!=row['sha256']:
        raise ValueError('Evidence SHA-256 mismatch')
    result={'path':str(p),'sha256':row['sha256'],'location':row['location'],
            'locator_verification':'requires_independent_semantic_review'}
    loc=row.get('pointer')
    if loc is not None:
        if p.suffix.lower()!='.json':
            raise ValueError('JSON pointer on non-JSON source')
        actual=pointer(read(p),loc)
        result.update(pointer=loc,locator_verification='exact_json_field_exists')
        if 'expected' in row:
            expected=row['expected']
            if finite_number(expected):
                tol=row.get('tolerance',0)
                if not finite_number(actual) or not finite_number(tol) or not 0<=tol<=1e-6:
                    raise ValueError('Invalid numeric source or tolerance')
                if not math.isclose(actual,expected,rel_tol=tol,abs_tol=tol):
                    raise ValueError('Claim differs from source field')
            elif type(actual) is not type(expected) or actual!=expected:
                raise ValueError('Claim differs from typed source field')
            result.update(value_verified=True,actual=actual)
    elif 'expected' in row:
        raise ValueError('Expected value needs an exact JSON pointer')
    cls=row.get('evidence_class')
    if cls is not None and cls not in EVIDENCE_CLASSES:
        raise ValueError('Unknown evidence class')
    if cls=='external_metadata' and (row.get('claim_scope') in ('algorithm','proof') or row.get('origin')=='internal'):
        raise ValueError('Internal material or metadata cannot support an external algorithm or proof')
    if cls in ('external_literature','external_metadata'):
        # A literature directory alone cannot establish an external original.
        # Require source identity plus an explicit original/metadata distinction.
        if not row.get('source_id') or row.get('source_kind') not in {'external_original','external_metadata'}:
            raise ValueError('External literature needs identity and source kind')
        if cls=='external_metadata' and row['source_kind']!='external_metadata':
            raise ValueError('An external metadata class requires its matching metadata source kind')
        if row.get('claim_scope') in {'algorithm','proof'} and row['source_kind']!='external_original':
            raise ValueError('Metadata cannot support an algorithm or proof')
        project=Path(root).resolve()
        studies=project/'studies'
        relative=p.relative_to(project).parts
        in_literature=(len(relative)>=4 and relative[0]=='studies' and relative[2]=='literature')
        in_library=p.is_relative_to(project/'library')
        if not (in_literature or in_library) or row.get('origin')=='internal':
            raise ValueError('Internal material cannot be external literature')
        matches=[r for r in (catalog or []) if isinstance(r,dict) and r.get('source_id')==row['source_id']]
        if len(matches)!=1:raise ValueError('Unregistered or ambiguous external source ID')
        record=matches[0]
        originals=record.get('primary_files',[]) if row['source_kind']=='external_original' else [record.get('metadata_evidence',{})]
        found=False
        for original in originals:
            if not isinstance(original,dict) or not isinstance(original.get('path'),str):continue
            op=Path(original['path']);op=(op if op.is_absolute() else Path(base or root)/op).resolve()
            if op==p and original.get('sha256')==row['sha256']:found=True
        if not found:raise ValueError('External original/metadata does not match registered file identity')
    return result

def check(root, artifact, mode, base=None):
    issues=[]; gaps=[]; checked=[];catalog=None
    def problem(message): issues.append(message)
    def evidence(rows,label):
        if not isinstance(rows,list) or not rows:
            problem(label+': missing evidence'); return
        for item in rows:
            try: checked.append(binding(root,item,base,catalog))
            except (ValueError,KeyError,IndexError,TypeError,OSError) as exc:
                problem(label+': '+str(exc))
    if not isinstance(artifact,dict):
        artifact={}; problem('Artifact must be an object')
    issues.extend(release_issues(artifact))
    if artifact.get('source_catalog') is not None:
        try:catalog=source_catalog(root,artifact['source_catalog'],base)
        except (ValueError,KeyError,IndexError,TypeError,OSError) as exc:problem('Source catalogue: '+str(exc))
    for flag in ('formal_permission','scientific_approval'):
        if flag in artifact and type(artifact[flag]) is not bool:
            problem(flag+': approval flag must be Boolean')
    if artifact.get('formal_permission') is True or artifact.get('scientific_approval') is True:
        problem('This capability artifact cannot grant scientific or formal approval')
    if mode=='portfolio':
        rows=artifact.get('contributions',[])
        if not isinstance(rows,list) or len(rows)<3:
            problem('A portfolio requires at least three candidates');rows=[]
        ids=[]; axes=[]; dispositions={}
        for i,row in enumerate(rows):
            label=f'candidate[{i}]'
            if not isinstance(row,dict): problem(label+': not an object');continue
            identifier=row.get('id')
            if not isinstance(identifier,str) or not identifier.strip() or identifier in ids:
                problem(label+': missing or duplicate ID')
                identifier=f'INVALID-{i}'
            ids.append(identifier)
            for field in CARD_FIELDS:
                if field not in row or (field!='readiness' and not substantive(row[field])):
                    problem(label+': missing '+field)
            axis_value=row.get('distinct_axis')
            if not isinstance(axis_value,str):problem(label+': axis must be a substantive string')
            axis=' '.join(str(axis_value).casefold().split())
            if axis in axes: problem(label+': repeated differentiation axis')
            axes.append(axis)
            d=row.get('disposition')
            if not isinstance(d,str) or d not in ('develop','hold','reject'): problem(label+': invalid disposition')
            dispositions[identifier]=d
            evidence(row.get('evidence'),label)
            if not isinstance(row.get('evidence_state'),str):problem(label+': evidence state must be a string')
            if row.get('evidence_state') in ('UNKNOWN','UNVERIFIED','PROVISIONAL'):
                gaps.append(label+': originality or readiness remains unverified')
            if row.get('formal_ready') is True:
                problem(label+': formal readiness requires a separate scientific and protocol review')
            readiness=row.get('readiness')
            if not isinstance(readiness,dict) or not readiness:
                problem(label+': readiness must identify its specific unmet gates')
            elif readiness.get('formal_ready') is True:
                problem(label+': nested formal readiness cannot be granted here')
            if isinstance(readiness,dict):
                for gate in ('proof','nearest_work','implementation','fair_comparison','formal_ready'):
                    if type(readiness.get(gate)) is not bool:problem(label+': missing Boolean readiness gate '+gate)
        decision=artifact.get('comparative_decision',{})
        if not isinstance(decision,dict): decision={};problem('Missing comparative decision')
        contract=decision.get('shared_contract',{})
        for f in CONTRACT_FIELDS:
            if not isinstance(contract,dict) or not substantive(contract.get(f)): problem('Missing shared contract '+f)
        groups=[]
        for field,d in [('selected_ids','develop'),('held_ids','hold'),('rejected_ids','reject')]:
            values=decision.get(field)
            if not isinstance(values,list): problem('Missing '+field);values=[]
            if any(not isinstance(v,str) for v in values):
                problem(field+': IDs must be strings')
                values=[v for v in values if isinstance(v,str)]
            for identifier in values:
                if identifier not in ids or dispositions.get(identifier)!=d:
                    problem('Decision/disposition mismatch: '+str(identifier))
            groups.extend(values)
        if len(groups)!=len(ids) or len(set(groups))!=len(groups) or set(groups)!=set(ids):
            problem('Every candidate must have exactly one decision')
        if not substantive(decision.get('selection_reason')): problem('Missing selection/rejection reasoning')
        best=decision.get('best_candidate_id',artifact.get('best_candidate_id'))
        if best is not None and best not in ids: problem('Unknown next-action candidate')
        evidence(decision.get('decision_evidence'),'comparative decision')
        gaps.append('Distinctness, novelty, fair comparison and relevance require actual independent scientific review')
    elif mode=='quality':
        rows=artifact.get('evaluations',[])
        if not isinstance(rows,list) or not rows: problem('Missing evaluations');rows=[]
        ids=[]
        for i,row in enumerate(rows):
            label=f'evaluation[{i}]'
            if not isinstance(row,dict): problem(label+': not an object');continue
            ident=row.get('id')
            if not isinstance(ident,str) or not ident.strip() or ident in ids: problem(label+': missing or duplicate ID')
            ids.append(ident)
            for f in ('criterion','verdict','consequence'):
                if not isinstance(row.get(f),str) or not row[f].strip(): problem(label+': missing substantive string '+f)
            if row.get('verdict') not in QUALITY_VERDICTS:
                problem(label+': unknown quality verdict; use an explicit supported or unresolved state')
            if not isinstance(row.get('unresolved'),list): problem(label+': unresolved must be an array')
            evidence(row.get('evidence'),label)
            if isinstance(row.get('verdict'),str) and row['verdict'] in {'unverified','not_assessable','unmet','not_established','partially_supported'} and not row.get('unresolved'):
                problem(label+': unresolved finding needs its consequence recorded')
    elif mode=='coverage':
        # The producer supplies counts of all attempts, not just successful fits.
        n=artifact.get('attempts');ok=artifact.get('successful_intervals');fail=artifact.get('failed_intervals');covered=artifact.get('covered')
        if any(type(x) is not int or x<0 for x in (n,ok,fail,covered)) or not n:
            problem('Coverage requires positive attempts and nonnegative integer counts')
        elif ok+fail!=n or covered>ok:
            problem('Failure and coverage counts do not preserve all attempts')
        else:
            expected=covered/n
            if not finite_number(artifact.get('coverage')) or not math.isclose(artifact['coverage'],expected,rel_tol=0,abs_tol=1e-12):
                problem('Coverage must divide by all attempts')
            if type(artifact.get('coverage_denominator')) is not int or artifact['coverage_denominator']!=n:
                problem('Coverage denominator differs from attempts')
        if artifact.get('failed_coefficient_policy')!='undefined_not_zero_filled':
            problem('Failed coefficients must remain undefined')
        evidence(artifact.get('evidence'),'coverage counts')
        # Arithmetic alone cannot detect fabricated, consistently changed counts.
        # Require an independently addressable source field for every count.
        supplied=artifact.get('evidence',[])
        supplied=supplied if isinstance(supplied,list) else []
        for field in ('attempts','successful_intervals','failed_intervals','covered'):
            matches=[r for r in supplied if isinstance(r,dict) and r.get('claim_field')==field]
            if len(matches)!=1 or not matches[0].get('pointer'):
                problem('Missing unique exact source count: '+field)
            elif type(matches[0].get('expected')) is not int or matches[0]['expected']!=artifact.get(field):
                problem('Count does not match bound expected source: '+field)
    else:
        raise ValueError('Unknown mode')
    return {'schema_version':'research_gap_gate_v2','mode':mode,'structure_valid':not issues,
            'issues':issues,'gaps':gaps,'checked_file_bindings':checked,
            'scientific_review_status':'UNVERIFIED','formal_permission':False,
            'independent_review':'not_performed_by_program','completion_effect':'none'}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode',choices=['portfolio','quality','coverage'],required=True)
    p.add_argument('--input',required=True);p.add_argument('--root',required=True);p.add_argument('--base')
    a=p.parse_args()
    try: result=check(Path(a.root),read(a.input),a.mode,Path(a.base) if a.base else None)
    except (ValueError,OSError) as exc:
        p.error(str(exc))
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return 0 if result['structure_valid'] else 2

if __name__=='__main__': raise SystemExit(main())
