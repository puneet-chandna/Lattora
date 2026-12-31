"""Small, read-only completion summaries; scientific validators stay independent."""
import csv
from datetime import datetime
import hashlib
import io
import json
import math
from pathlib import Path
import re
import statistics

from algorithm_table import GIVEN
import cpu_sharing
import dynamic_runner
import placement_file
import tuning_runner
import tuning_text

PROFILES=('smoke','explore','research','stress','scenario','dynamic','tuning')
# Configured scenarios separate predicted from observed columns; the display uses the shared names.
SCENARIO_CASE_FIELDS={'observed_energy_j':'energy_j','observed_sla_rate':'sla_rate',
                      'observed_failed_cloudlets':'failed_cloudlets','observed_censored_cloudlets':'censored_cloudlets'}
SCENARIO_MEAN_FIELDS={'observed_energy_mean_j':'energy_mean_j','observed_sla_mean':'sla_mean'}


def _require(condition,message):
    if not condition: raise ValueError(message)


def _number(value):
    _require(not isinstance(value,bool),'Boolean result metric')
    number=float(value)
    _require(math.isfinite(number),'Nonfinite result metric')
    return number


def _integer(value):
    number=_number(value)
    _require(number>=0 and number.is_integer(),'Invalid result counter')
    return int(number)


def _read(root,path,limit):
    path=Path(path).absolute()
    _require(path.resolve().is_relative_to(root),'Result evidence is outside its campaign')
    _require(not any(p.is_symlink() for p in [path,*path.parents] if p!=root and p.is_relative_to(root)),
             'Result evidence uses an unsupported symlink')
    _require(path.is_file() and path.stat().st_size<=limit,'Result evidence is missing or too large for a preview: '+path.name)
    with path.open('rb') as stream: data=stream.read(limit+1)
    _require(len(data)<=limit,'Result evidence is too large for a preview')
    return data


def _csv(root,run,manifest,name):
    data=_read(root,run/name,16*1024**2)
    _require(hashlib.sha256(data).hexdigest()==manifest['files'].get(name),'Result evidence changed: '+name)
    rows=list(csv.DictReader(io.StringIO(data.decode('utf-8')),strict=True))
    _require(all(None not in row and None not in row.values() for row in rows),'Malformed result CSV: '+name)
    return rows


def _renamed(rows,names): return [{names.get(key,key):value for key,value in row.items()} for row in rows]


def _elapsed(metadata):
    try:
        seconds=(datetime.fromisoformat(metadata['finished_at'])-datetime.fromisoformat(metadata['started_at'])).total_seconds()
        return f'{seconds:.2f}s total' if seconds>=0 else None
    except (KeyError,TypeError,ValueError): return None


def _runtime(result,metadata,production,execution):
    """Elapsed time and memory of any campaign, as recorded."""
    timing=_elapsed(metadata)
    if timing:
        if production.get('wall_seconds') is not None: timing+=f' · {_number(production["wall_seconds"]):.2f}s simulation'
        if production.get('validation_wall_seconds') is not None: timing+=f' · {_number(production["validation_wall_seconds"]):.2f}s validation'
        result['overview'].append(('Elapsed',timing))
    if execution.get('workers') is not None:
        runtime=f'{_integer(execution["workers"])} workers / {_integer(execution["shared_heap_mib"]):,} MiB shared heap'
        if production.get('sampled_peak_rss_bytes') is not None: runtime+=f' · {_number(production["sampled_peak_rss_bytes"])/1024**2:,.0f} MiB sampled peak RSS'
        result['overview'].append(('Runtime',runtime))


def _dynamic(result,metadata,root,run,manifest):
    """Totals of a dynamic run. The comparison with None needs every VM row, so it is shown as recorded by the run."""
    validator=dynamic_runner.validator
    _require(manifest['dynamic_schema_version']==validator.SCHEMA_VERSION and manifest['protocol']==validator.PROTOCOL,'Unsupported result schema')
    config,recorded=manifest['resolved_config'],metadata['results']
    cases=_csv(root,run,manifest,'raw/cases.csv')
    _require(len(cases)==_integer(manifest['expected_cases'])==_integer(manifest['completed_cases']),'Result case counts disagree')
    totals=dynamic_runner.totals(cases)
    _require(totals==recorded['totals'],'Result totals disagree with the raw cases')
    vms=sum(totals[0][name] for name in ('finished','rejected','unfinished'))//totals[0]['cases']
    result['overview']+=[('Experiment',f'{vms:,} VMs / {sum(host["count"] for host in config["hosts"]):,} hosts · R{config["replications"]} · '
                          f'{config["horizon_ms"]/3600000:g} h · unused hosts {config["unused_hosts"]} · {",".join(config["replanners"])}'),
                         ('Master seed',str(config['master_seed'])),('Completed',f'{len(cases):,}/{len(cases):,} cases')]
    _runtime(result,metadata,metadata['production'],metadata['execution'])
    result['checks'].append({'label':'Result summary','status':'PASS','detail':'Stored hashes and totals agree with completed raw cases.'})
    result['notes']=[f'{row["replanner"]}: {row["finished"]:,} finished, {row["rejected"]:,} rejected, {row["unfinished"]:,} unfinished · '
                     f'{row["moves_done"]:,} moves · {row["boots"]:,} boots' for row in totals]+[str(line) for line in recorded['comparisons']]+result['notes']
    result['algorithms']=[{'algorithm':row['replanner'],'scenario':config['name'],'cases':row['cases'],'energy_j':row['energy_mj']/1000/row['cases'],
                           'sla':None,'sla_text':dynamic_runner.sla_range(row).removesuffix(' %'),'runtime_ms':None} for row in totals]


def _tuning(result,metadata,root):
    """The plan, the choice and the test of a tuning run, with the answer in words. The checker has made all of it again from the parts."""
    recorded=metadata.get('files')
    _require(isinstance(recorded,dict),'Missing hashes of the tuning files')
    found=[]
    for name in tuning_runner.FILES:
        data=_read(root,root/name,8*1024**2)
        _require(hashlib.sha256(data).hexdigest()==recorded.get(name),'Result evidence changed: '+name)
        found.append(json.loads(data,object_pairs_hook=_unique))
    plan,selection,tested=found
    _require(all(part.get('tuning_version')==tuning_runner.VERSION for part in found),'Unsupported result schema')
    work=metadata['planned_work'];parts=metadata['parts']
    _require(len(parts)==work['expected_runs'] and all(part['validation']=='PASS' for part in parts),'A part of the tuning run is missing or not checked')
    before=metadata.get('tested_before')
    _require(before is None or isinstance(before,list) and all(isinstance(name,str) for name in before),'Unsupported result schema')
    answer=tuning_text.answer(plan,selection,tested,metadata)
    _require(all(isinstance(row['algorithm'],str) for row in answer['settings']),'Unsupported result schema')
    result['tuning']={'plan':plan,'selection':selection,'result':tested,'answer':answer}
    result['overview']+=[('Experiment',f'{work["workloads_for_the_choice"]} workloads for the choice / {work["workloads_for_the_test"]} for the test · {",".join(plan["algorithms"])}'),
                         ('Settings','; '.join(work['settings'])),('Master seed',str(plan['config']['master_seed'])),
                         ('Completed',f'{len(parts)} runs · {work["expected_cases"]:,} cases · {work["expected_evaluations"]:,} evaluations')]
    _runtime(result,metadata,{'wall_seconds':sum(part['wall_seconds'] for part in parts),'validation_wall_seconds':sum(part['validation_wall_seconds'] for part in parts)},metadata['execution'])
    result['checks'].append({'label':'Result summary','status':'PASS','detail':'The stored hashes of the plan, the choice and the test agree.'})
    result['algorithms']=[{'algorithm':tuning_text.named(row),'scenario':plan['sets']['evaluation']['name'],'cases':tested['workloads']-row['without_placement'],'energy_j':None,'sla':None,'runtime_ms':None}
                          for row in tested['methods']]


def _unique(pairs):
    result={}
    for key,value in pairs:
        _require(key not in result,'Duplicate result manifest key')
        result[key]=value
    return result


def build_result_summary(metadata):
    """Return display facts from complete hash-bound outputs, or a clear preview error.

    This does not rerun the expensive scientific validators. Their stored outcome
    is identified separately from preview integrity and descriptive observations.
    """
    result={'overview':[],'algorithms':[],'checks':[],'notes':[],'error':None}
    profile=metadata.get('profile')
    if metadata.get('action') not in (None,'profile') or profile not in PROFILES or metadata.get('status')!='complete' or metadata.get('exit_code')!=0 or metadata.get('validation')!='PASS':
        return result
    result['checks'].append({'label':'Independent validation','status':'RECORDED_PASS',
                             'detail':'The per-run Python validator passed; recorded outcome.'})
    build=metadata.get('build')
    tests=metadata.get('tests','NOT_RUN')
    build_detail='Verified build reused' if build=='REUSED_VERIFIED' else 'Fresh build and tests' if build=='VERIFIED' else 'Recorded build/test outcome'
    receipt=metadata.get('build_receipt',{})
    tested=receipt.get('tested_at') if isinstance(receipt,dict) else None
    if tested: build_detail+='; originally tested '+str(tested)
    if build == 'RELEASE_VERIFIED':
        release = metadata.get('release_verification', {})
        passed = isinstance(release,dict) and release.get('java')=='PASS' and release.get('python')=='PASS'
        result['checks'].append({'label':'Release verification','status':'RECORDED_PASS' if passed else 'UNKNOWN',
                                'detail':'Release CI verification recorded; local build/tests '+str(tests)+'.'})
    else:
        result['checks'].append({'label':'Build verification','status':str(tests),'detail':build_detail})
    if profile in ('stress','scenario','dynamic'):
        kind='dynamic' if profile=='dynamic' else 'static'
        result['checks'].append({'label':'Hypothesis tests','status':'NOT_APPLICABLE',
                                 'detail':f'This {kind} campaign is descriptive; BCa, wild-bootstrap and Holm run in frozen Research.'})
        result['notes'].append(f'Descriptive results for this {kind} workload; no statistical superiority claim.')
    elif profile=='tuning':
        result['checks'].append({'label':'Hypothesis tests','status':'RECORDED_PASS','detail':'The rules were fixed before the start, and the workloads of the test were not used for the choice.'})
    elif profile in ('smoke','explore'):
        result['checks'].append({'label':'Hypothesis tests','status':'NOT_APPLICABLE',
                                 'detail':'Frozen protocol check; inferential tests belong to Research.'})
    try:
        _require(isinstance(receipt,dict),'Invalid build receipt metadata')
        production=metadata.get('production',{})
        execution=metadata.get('execution',{})
        _require(isinstance(production,dict) and isinstance(execution,dict),'Invalid execution metadata')
        root=Path(metadata['output_directory'])
        _require(root.is_dir() and not root.is_symlink(),'Campaign directory is unavailable')
        root=root.resolve()
        if profile=='tuning':
            result['checks'][0]['detail']+=' '+str(production['replay'])+'.'
            _tuning(result,metadata,root)
            if metadata.get('diagnostic'): result['notes'].append('Diagnostic provenance: this is not clean-source research evidence.')
            return result
        run=Path(metadata['run_directory'])
        try: manifest=json.loads(_read(root,run/'run.json',8*1024**2),object_pairs_hook=_unique,
                                 parse_constant=lambda value:_require(False,'Nonfinite result manifest'))
        except json.JSONDecodeError as error: raise ValueError(f'run.json is damaged: {error}') from error
        _require(manifest['state']=='COMPLETE' and manifest.get('error') is None and manifest['experiment_kind' if profile=='dynamic' else 'profile']==profile,
                 'Result manifest is incomplete or has a different profile')
        _require(isinstance(metadata.get('artifact_sha256'),str) and re.fullmatch('[a-f0-9]{64}',metadata['artifact_sha256'])
                 and manifest.get('artifact_sha256')==metadata['artifact_sha256'] and isinstance(manifest['files'],dict),
                 'Result artifact does not match its campaign')
        stress=profile=='stress'
        scenario=profile=='scenario'
        if profile in ('scenario','dynamic') and production.get('replay'): result['checks'][0]['detail']+=' '+str(production['replay'])+'.'
        if profile=='dynamic':
            _dynamic(result,metadata,root,run,manifest)
            if metadata.get('diagnostic'): result['notes'].append('Diagnostic provenance: this is not clean-source research evidence.')
            return result
        if scenario:
            _require(manifest.get('scenario_schema_version')==(5 if 'placement.cpu_overload' in manifest['effective_config'] else 4 if 'overcommit.cpu' in manifest['effective_config'] else 3) and manifest.get('experiment_kind')=='static_scenario'
                     and manifest.get('protocol')=='static_scenario_v3'
                     and manifest.get('objective',{}).get('kind') in ('power','utilization','weighted')
                     and manifest.get('objective',{}).get('version')==1
                     and 'stress_schema_version' not in manifest and 'schema_version' not in manifest,
                     'Unsupported result schema')
        elif stress:
            _require(manifest.get('stress_schema_version')==1 and manifest.get('experiment_kind')=='static_stress','Unsupported result schema')
        else:
            _require(manifest.get('schema_version')==2,'Unsupported result schema')
        raw=_csv(root,run,manifest,'raw/cases.csv' if stress or scenario else 'raw/main_results.csv')
        if scenario:
            _require(all(r['objective_kind']==manifest['objective']['kind'] and _integer(r['objective_version'])==1
                         for r in raw),'Result objective disagrees with its manifest')
        if scenario: raw=_renamed(raw,SCENARIO_CASE_FIELDS)
        if profile=='research': raw+=_csv(root,run,manifest,'raw/sensitivity_results.csv')
        expected=_integer(manifest['expected_cases'])
        unplaced=_integer(manifest['no_placement_cases']) if scenario else 0
        overloaded=_integer(manifest.get('overloaded_cases',0)) if scenario else 0      # Given on hosts with too little CPU: a result without watts.
        _require(len(raw)==expected==_integer(manifest['successful_cases'])+unplaced+overloaded and _integer(manifest['failed_cases'])==0,
                 'Result case counts disagree')
        _require(all(r['status'] in (('RUN_OK','NO_PLACEMENT','OVERLOADED') if scenario else ('RUN_OK',)) and r['run_id']==manifest['run_id'] for r in raw)
                 and sum(r['status']=='NO_PLACEMENT' for r in raw)==unplaced and sum(r['status']=='OVERLOADED' and r['algorithm']==GIVEN for r in raw)==overloaded,'Result case identities or statuses disagree')
        placed=[r for r in raw if r['status']=='RUN_OK']
        for row in placed:
            for field in ('energy_j','sla_rate','allocation_wall_ns'):
                value=_number(row[field]);_require(value>=0,'Negative result metric')
            _require(_number(row['energy_j'])>0 and _number(row['sla_rate'])<=1,'Invalid energy or SLA metric')
        data=raw if stress or scenario else [r for r in raw if r['phase']=='main']
        if stress or scenario:
            means=_csv(root,run,manifest,'analysis/summary.csv')
            if scenario: means=_renamed(means,SCENARIO_MEAN_FIELDS)
        elif profile=='smoke':
            means=[]
            for scenario_name,algorithm in dict.fromkeys((r['scenario'],r['algorithm']) for r in data):
                group=[r for r in data if (r['scenario'],r['algorithm'])==(scenario_name,algorithm)]
                means.append({'run_id':manifest['run_id'],'scenario':scenario_name,'algorithm':algorithm,'n':len(group),
                              **{target:statistics.fmean(_number(r[source]) for r in group) for source,target in
                                 [('energy_j','energy_mean_j'),('sla_rate','sla_mean'),('allocation_wall_ns','allocation_mean_ns')]}})
        else: means=_csv(root,run,manifest,'analysis/scenario_summary.csv')
        identities={(r['scenario'],r['algorithm']) for r in data}
        _require(len(means)==len(identities) and {(r['scenario'],r['algorithm']) for r in means}==identities,
                 'Result summary groups disagree')
        algorithms=[]
        for mean in means:
            group=[r for r in data if (r['scenario'],r['algorithm'])==(mean['scenario'],mean['algorithm']) and r['status']=='RUN_OK']
            if scenario and not group:
                _require(mean['run_id']==manifest['run_id'] and _integer(mean['n'])==0 and mean['energy_mean_j']=='','Result summary identity or sample count disagrees')
                algorithms.append({'algorithm':mean['algorithm'],'scenario':mean['scenario'],'cases':0,'energy_j':None,'sla':None,
                                   'runtime_ms':None,'objective_w':None}); continue
            _require(mean['run_id']==manifest['run_id'] and _integer(mean['n'])==len(group),'Result summary identity or sample count disagrees')
            for source,target in [('energy_j','energy_mean_j'),('sla_rate','sla_mean'),('allocation_wall_ns','allocation_mean_ns')]:
                _require(math.isclose(_number(mean[target]),statistics.fmean(_number(r[source]) for r in group),rel_tol=2e-12,abs_tol=1e-10),
                         'Result mean disagrees with raw cases: '+target)
            if profile in ('explore','research'):
                for source,target in [('energy_j','energy_sd_j'),('sla_rate','sla_sd'),('allocation_wall_ns','allocation_sd_ns')]:
                    deviation=_number(mean[target])
                    expected_sd=statistics.stdev(_number(r[source]) for r in group) if len(group)>1 else 0
                    _require(deviation>=0 and math.isclose(deviation,expected_sd,rel_tol=2e-12,abs_tol=1e-10),
                             'Result sample standard deviation disagrees with raw cases: '+target)
            row={'algorithm':mean['algorithm'],'scenario':mean['scenario'],'cases':len(group),
                 'energy_j':_number(mean['energy_mean_j']),'sla':_number(mean['sla_mean']),
                 'runtime_ms':_number(mean['allocation_mean_ns'])/1_000_000}
            if stress or scenario:
                mean_field, case_field = (('objective_mean_w', 'objective_w') if stress
                                          else ('predicted_power_mean_w', 'predicted_power_w'))
                _require(math.isclose(_number(mean[mean_field]),statistics.fmean(_number(r[case_field]) for r in group),rel_tol=2e-12,abs_tol=1e-10),
                         'Result mean objective disagrees')
                row['objective_w']=_number(mean[mean_field])
            if scenario and row['algorithm']==GIVEN: row['runtime_ms']=None     # Only the time to read it, not to make it.
            algorithms.append(row)
        config=manifest['effective_config']
        if scenario:
            classes=int(config['host.classes'])
            cpu=cpu_sharing.of(round(100*float(config.get('overcommit.cpu',1))),round(100*float(config.get('utilization.value',1))))
            effort=f'R{config["replication.count"]} · {classes} host class{"es" if classes>1 else ""} · {config["algorithms"]}'
        else:
            effort=f'N{config["population"]} / T{config["iterations"]} / R{config["replications"]}'
        if stress or scenario:
            result['overview'].append(('Experiment',f'{config["vm.count"]} VMs / {config["host.count"]} hosts · '+effort))
        else: result['overview'].append(('Experiment',profile.capitalize()+' · '+effort))
        result['overview'].append(('Master seed',str(config['master.seed'])))
        counts=f'{expected:,}/{expected:,} cases'
        if stress or scenario:
            evaluations=sum(_integer(r['evaluations']) for r in raw)
            _require(evaluations==_integer(manifest['completed_evaluations'])==_integer(manifest['expected_evaluations']),
                     'Result evaluation counts disagree')
            counts+=f' · {evaluations:,} evaluations'
            if unplaced: counts+=f' · {unplaced:,} without a placement'
            if overloaded: counts+=f' · {overloaded:,} of Given, calculated and not simulated'
        result['overview'].append(('Completed',counts))
        if placed and all('failed_cloudlets' in r and 'censored_cloudlets' in r for r in placed):
            failures=sum(_integer(r['failed_cloudlets'])+_integer(r['censored_cloudlets']) for r in placed)
            result['overview'].append(('Cloudlets',f'{failures:,} failed or censored'))
        _runtime(result,metadata,production,execution)
        result['checks'].append({'label':'Result summary','status':'PASS','detail':'Stored hashes and means agree with completed raw cases.'})
        if profile in ('stress','scenario','explore','research'):
            result['checks'].append({'label':'Descriptive analysis','status':'PASS','detail':'Observed means'+(' and sample standard deviations' if not (stress or scenario) else '')+' retained and checked.'})
        if profile=='research':
            decisions=_csv(root,run,manifest,'analysis/pairwise_primary.csv')
            expected_keys={(scenario,baseline,claim) for scenario in config['scenarios'].split(',')
                           for baseline in ('GA','FirstFit','BestFit') for claim in ('energy_benefit','sla_benefit')}
            _require(len(decisions)==len(expected_keys)==18
                     and {(r['scenario'],r['baseline'],r['claim']) for r in decisions}==expected_keys
                     and all(r['decision'] in ('CLAIM','NO_CLAIM') and r['run_id']==manifest['run_id']
                             and _integer(r['n'])==30 and r['eligible'] in ('true','false')
                             and 0<=_number(r['p_holm'])<=1 for r in decisions),
                     'Research decision matrix is incomplete')
            _require(all(r['decision']!='CLAIM' or r['eligible']=='true' and _number(r['p_holm'])<=0.05 for r in decisions),
                     'Research claim contradicts its recorded eligibility or Holm result')
            claims=sum(r['decision']=='CLAIM' for r in decisions)
            _require(claims==_integer(metadata['claims']) and 18-claims==_integer(metadata['no_claim']),
                     'Research claim counts disagree with campaign metadata')
            result['checks'].append({'label':'Hypothesis tests','status':'RECORDED_PASS',
                                     'detail':f'Recorded BCa/wild-bootstrap/Holm analysis: {claims} CLAIM / {18-claims} NO_CLAIM.'})
        if stress or scenario:
            # Means over different workloads are not comparable, so only algorithms that placed every case are ranked.
            complete=algorithms if not unplaced and not overloaded else [r for r in algorithms if r['cases']==_integer(config['replication.count'])]
            if complete:
                lowest=min(r['energy_j'] for r in complete)
                names=', '.join(r['algorithm'] for r in complete if math.isclose(r['energy_j'],lowest,rel_tol=2e-12))
                result['notes'].insert(0,f'Lowest observed mean energy: {names} · {lowest/1000:,.2f} kJ.')
            for row in algorithms if unplaced else []:
                missing=_integer(config['replication.count'])-row['cases']
                if missing and not (overloaded and row['algorithm']==GIVEN): result['notes'].insert(0,f'{row["algorithm"]} found no feasible placement in {missing} of {config["replication.count"]} replications.')
            if all(r['sla'] in (0,None) for r in algorithms) and (placed or not overloaded): result['notes'].append('Zero SLA is expected for this strict static workload without contention.')
            result['notes'].append('Case time includes scalar trace writing; parallel cases overlap.')
            if scenario and cpu: result['notes'].append(cpu_sharing.sentence(cpu))
        if scenario and any(r['algorithm']==GIVEN for r in algorithms):
            _require((run/'raw/placements.csv').is_file(),'Result evidence is missing: raw/placements.csv')     # A pipe would block.
            with (run/'raw/placements.csv').open('rb') as file:
                _require(hashlib.file_digest(file,'sha256').hexdigest()==manifest['files'].get('raw/placements.csv'),'Result evidence changed: raw/placements.csv')
            kept=hashlib.sha256(_read(root,run/'config/placement.csv',placement_file.MAX_BYTES)).hexdigest()
            _require(kept==manifest['files'].get('config/placement.csv')==metadata.get('placement_sha256'),'Result evidence changed: config/placement.csv')
            if overloaded:
                for name in ('analysis/overloaded_hosts.csv','config/resolved.json'):
                    _require(hashlib.sha256(_read(root,run/name,placement_file.MAX_BYTES)).hexdigest()==manifest['files'].get(name),'Result evidence changed: '+name)
            result['your_placement']=placement_file.compared(run,raw,config['objective.kind'],config['power.unused_hosts'],cpu)
            result['notes'].insert(0,result['your_placement']['text'])
        if metadata.get('diagnostic'): result['notes'].append('Diagnostic provenance: this is not clean-source research evidence.')
        result['algorithms']=algorithms
    except (OSError,ValueError,KeyError,TypeError,IndexError,OverflowError,csv.Error) as error:
        result['overview']=[];result['algorithms']=[];result.pop('tuning',None)
        result['checks']=[c for c in result['checks'] if c['label'] in ('Independent validation','Build verification','Release verification')
                          or c['label']=='Hypothesis tests' and c['status']=='NOT_APPLICABLE']
        result['error']='Result summary unavailable: '+str(error)
    return result
