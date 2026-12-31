"""Scenario schema-3 validator contracts: a synthesized complete run validates; every tamper is caught."""
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import placement_comparison
import placement_file
import placement_reference
import scenario_runner as runner
import scenario_validator as validator
import search_replay
from statistics_validator import seed

ID='scenario_schema_version,run_id,phase,scenario,replication,algorithm,population,iterations'
CASE=ID+',scenario_seed,workload_seed,optimizer_seed,scenario_sha256,status,error_code,error_message,vm_count,host_count,evaluations,objective_kind,objective_version,objective_score,predicted_power_w,predicted_reserved_peak_utilization,normalized_power,normalized_utilization,observed_utilization,observed_energy_j,observed_energy_kwh,observed_sla_violations,observed_sla_rate,observed_completed_cloudlets,observed_failed_cloudlets,observed_censored_cloudlets,observed_horizon_s,release_s,simulations,search_simulations,allocation_wall_ns'
PLACE=ID+',vm_id,host_id'
TRACE=ID+',evaluation,iteration,stage,candidate_index,feasible,objective_score,predicted_power_w,predicted_reserved_peak_utilization,normalized_power,normalized_utilization,accepted,best_objective_score,best_power_w'
SUMMARY='scenario_schema_version,run_id,phase,scenario,algorithm,n,no_placement,objective_kind,objective_version,objective_mean,predicted_power_mean_w,predicted_reserved_peak_utilization_mean,normalized_power_mean,normalized_utilization_mean,observed_utilization_mean,observed_energy_mean_j,observed_sla_mean,allocation_mean_ns'


class ScenarioValidatorTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        # These traces are written by hand, so no search produced them; a zero limit leaves the consistency checks alone.
        limit=patch.object(search_replay,'STEP_LIMIT',0); limit.start(); self.addCleanup(limit.stop)
        self.directory=Path(self.temp.name)/'scenario-fixture'
        self.build()

    def write_csv(self,path,header,rows):
        file=self.directory/path; file.parent.mkdir(parents=True,exist_ok=True)
        with file.open('w',newline='') as stream:
            writer=csv.writer(stream,lineterminator='\n'); writer.writerow(header.split(',')); writer.writerows(rows)

    def rehash(self):
        manifest=json.loads((self.directory/'run.json').read_text())
        manifest['files']={str(path.relative_to(self.directory)):hashlib.sha256(path.read_bytes()).hexdigest()
                            for path in sorted(self.directory.rglob('*'))
                            if path.is_file() and path.name not in ('run.json','progress.json')}
        (self.directory/'run.json').write_text(json.dumps(manifest)+'\n')

    def build(self,preset='known-answer-tight',searched=(0,1),replayed=None,given=None):
        """A complete single-replication campaign derived only from the configuration model.

        Every search is given the same feasible placement for all of its candidates, unless
        replayed(algorithm, resolved, spec) supplies its final plan and its evaluation rows.
        """
        document=runner.PRESETS[preset] if isinstance(preset,str) else preset
        resolved=runner.resolve_config(runner.request_json(document))
        self.resolved=resolved
        request=json.dumps(document,indent=2).encode()
        digest=hashlib.sha256(request).hexdigest()
        self.directory.mkdir(parents=True,exist_ok=True)
        (self.directory/'config').mkdir(exist_ok=True)
        (self.directory/'config/requested.json').write_bytes(request)
        (self.directory/'config/resolved.json').write_text(json.dumps(resolved)+'\n')
        effective=runner.effective(resolved,digest)
        (self.directory/'effective.properties').write_text(''.join(f'{key}={effective[key]}\n' for key in sorted(effective)))
        if given is not None: (self.directory/'config/placement.csv').write_bytes(given)
        for name in ('raw','scenarios','analysis'):
            (self.directory/name).mkdir(exist_ok=True)
        (self.directory/'analysis/overloaded_hosts.csv').unlink(missing_ok=True)

        spec=runner.generated_spec(resolved,0)
        (self.directory/'scenarios/replication-0.json').write_text(json.dumps(spec)+'\n')
        hosts=spec['inputs']['hosts']; vms=spec['inputs']['vms']
        seeds=spec['inputs']['seeds']
        optimizer=resolved.get('optimizer')
        objective=resolved['objective']
        cases=[]; places=[]; traces=[]; summaries=[]; unplaced=overloaded=0
        for algorithm in resolved['algorithms']:
            search=algorithm in runner.SEARCH_ALGORITHMS
            identity=[runner.schema_version(resolved),'scenario-fixture','scenario',resolved['name'],0,algorithm,
                      optimizer['population'] if search else '', optimizer['iterations'] if search else '']
            evaluated=None
            if search and replayed: placements,evaluated=replayed(algorithm,resolved,spec)
            else: placements=(list(searched) if search else placement_file.parse(given,resolved,spec['inputs']) if algorithm=='Given' else
                              placement_reference.constructive_placement(algorithm,spec['inputs'],objective,runner.unused_idle(resolved)))
            if algorithm=='Given' and placement_file.overloads(placements,spec['inputs']):
                overloaded+=1
                cases.append(identity+[str(seeds['scenarioSeed']),str(seeds['workloadSeed']),'',spec['scenario_sha256'],'OVERLOADED','','',len(vms),len(hosts),1,
                            objective['kind'],1]+['']*len(validator.OUTCOME_FIELDS)+[0,0,0])
                places.extend(identity+[vm,host] for vm,host in enumerate(placements))
                self.write_csv('analysis/overloaded_hosts.csv',validator.OVERLOAD,[[5,'scenario-fixture',host,*load] for host,load in placement_file.overloads(placements,spec['inputs']).items()])
                summaries.append([5,'scenario-fixture','scenario',resolved['name'],algorithm,0,0,objective['kind'],1]+['']*9)
                continue
            if placements is None:
                unplaced+=1
                cases.append(identity+[str(seeds['scenarioSeed']),str(seeds['workloadSeed']),'',spec['scenario_sha256'],
                            'NO_PLACEMENT','ALGORITHM_NO_FEASIBLE_PLACEMENT','No feasible final placement',len(vms),len(hosts),1,
                            objective['kind'],1]+['']*len(validator.OUTCOME_FIELDS)+[0,0,1000])
                summaries.append([runner.schema_version(resolved),'scenario-fixture','scenario',resolved['name'],algorithm,0,1,objective['kind'],1]+['']*9)
                continue
            metrics=validator.placement_metrics(spec,placements,objective,runner.unused_idle(resolved))
            cases.append(identity+[str(seeds['scenarioSeed']),str(seeds['workloadSeed']),
                        str(seed(resolved['master_seed'],'scenario',resolved['name'],0,'optimizer',algorithm)) if search else '', spec['scenario_sha256'],
                        'RUN_OK','','',len(vms),len(hosts),
                        runner.planned_work(resolved)['evaluation_budget'] if search else 1,
                        objective['kind'],1,metrics['objective'],metrics['power'],metrics['reserved_peak_utilization'],
                        metrics['normalized_power'],metrics['normalized_utilization'],metrics['observed_utilization'],
                        metrics['energy'],metrics['energy']/3600000,0,0,len(vms),0,0,metrics['horizon'],.125,1,0,1000])
            places.extend(identity+[vm,host] for vm,host in enumerate(placements))
            if evaluated: traces.extend(identity+[row[field] for field in TRACE.split(',')[8:]] for row in evaluated)
            elif search:
                for evaluation,(iteration,stage,member) in enumerate(
                        validator.candidate_order(algorithm,optimizer['population'],optimizer['iterations']),1):
                    traces.append(identity+[evaluation,iteration,stage,member,'true',metrics['objective'],
                                            metrics['power'],metrics['reserved_peak_utilization'],
                                            metrics['normalized_power'],metrics['normalized_utilization'],
                                            'true' if stage in ('INITIAL','CHILD') or stage=='RANDOM' and evaluation==1 else 'false',
                                            metrics['objective'],metrics['power']])
            summaries.append([runner.schema_version(resolved),'scenario-fixture','scenario',resolved['name'],algorithm,1,0,objective['kind'],1,
                              metrics['objective'],metrics['power'],metrics['reserved_peak_utilization'],
                              metrics['normalized_power'],metrics['normalized_utilization'],
                              metrics['observed_utilization'],metrics['energy'],0,1000])
        self.write_csv('raw/cases.csv',CASE,cases)
        self.write_csv('raw/placements.csv',PLACE,places)
        self.write_csv('raw/evaluations.csv',TRACE,traces)
        self.write_csv('analysis/summary.csv',SUMMARY,summaries)

        plan=runner.planned_work(resolved)
        counters=dict(expected_cases=plan['expected_cases'],attempted_cases=plan['expected_cases'],
                     successful_cases=plan['expected_cases']-unplaced-overloaded,no_placement_cases=unplaced,failed_cases=0,unattempted_cases=0,
                     expected_evaluations=plan['expected_evaluations'],completed_evaluations=plan['expected_evaluations'],
                     expected_simulations=plan['expected_cases'],completed_simulations=plan['expected_cases']-unplaced-overloaded,
                     search_simulations=0,**({'overloaded_cases':overloaded} if 'cpu_overload' in resolved.get('placement',{}) else {}))
        manifest=dict(experiment_kind='static_scenario',scenario_schema_version=runner.schema_version(resolved),protocol=runner.PROTOCOL,
                      profile='scenario',run_id='scenario-fixture',config_name=resolved['name'],config_sha256=digest,
                      objective=objective,state='COMPLETE',started_at='2026-10-01T00:00:00Z',
                      finished_at='2026-10-01T00:00:01Z',master_seed=resolved['master_seed'],
                      resolved_config=resolved,effective_config=effective,
                      feasibility=runner.feasibilities(resolved),error=None,source_version='development (unpackaged)',
                      artifact_sha256=None,git_revision='unknown',git_dirty=True,java_version='21',cloudsim_version='8.5.7',
                      os='Linux',arch='amd64',max_heap_bytes=33554432,execution_workers=1,
                      evidence_limit=validator.EVIDENCE_LIMIT,allocation_timing=validator.ALLOCATION_TIMING,
                      model_limits=runner.model_limits(resolved),
                      algorithm_definitions=runner.algorithm_definitions(resolved),**counters)
        (self.directory/'run.json').write_text(json.dumps(manifest)+'\n')
        progress={key:manifest[key] for key in ['experiment_kind','scenario_schema_version','run_id','state','error']+list(counters)}
        progress['current_case']=None
        (self.directory/'progress.json').write_text(json.dumps(progress)+'\n')
        self.rehash()

    def mutate_csv(self,path,mutator):
        file=self.directory/path
        with file.open(newline='') as stream: rows=list(csv.reader(stream))
        mutator(rows)
        with file.open('w',newline='') as stream: csv.writer(stream,lineterminator='\n').writerows(rows)
        self.rehash()

    def mutate_json(self,path,mutator):
        file=self.directory/path
        data=json.loads(file.read_text()); mutator(data)
        file.write_text(json.dumps(data)+'\n'); self.rehash()

    def test_synthesized_fixture_validates(self):
        self.assertRegex(validator.validate(self.directory),'^CHECKED, NOT REPLAYED')

    def test_a_consistent_trace_that_no_search_produced_fails_the_replay(self):
        self.order_sensitive()
        with self.assertRaisesRegex(ValueError,'not produced by its recorded seed'): validator.validate(self.directory,replay=True)

    def order_sensitive(self):
        # 4,4,6,6 GiB on two 10 GiB hosts: only the decreasing rule and the searches place every VM.
        self.build('order-sensitive',(0,1,0,1))
        with (self.directory/'raw/cases.csv').open(newline='') as stream:
            return {row['algorithm']:row['status'] for row in csv.DictReader(stream)}

    def test_cases_without_a_placement_are_valid_results(self):
        statuses=self.order_sensitive()
        self.assertEqual(statuses,{**dict.fromkeys(('HO','GA','GreedyDecreasing','RandomSearch','RandomRepair','RuleStartHO'),'RUN_OK'),
                                   **dict.fromkeys(('FirstFit','BestFit','Greedy'),'NO_PLACEMENT')})
        validator.validate(self.directory)

    def test_an_unproved_workload_completes_and_never_looks_like_success(self):
        # Three 6 GiB VMs on two 10 GiB hosts: the total fits, but no placement exists.
        config=runner.preset_config('order-sensitive')
        config.update(algorithms=['FirstFit','GreedyDecreasing']); del config['optimizer']
        config['vms'].update(count=3,ram_mib=[6144]); self.build(config)
        manifest=json.loads((self.directory/'run.json').read_text())
        self.assertEqual((manifest['feasibility'][0]['kind'],manifest['successful_cases'],manifest['no_placement_cases']),('UNPROVED',0,2))
        validator.validate(self.directory)
        report=placement_comparison.report(placement_comparison.analyze(self.directory),'scenario-fixture')
        self.assertIn('No algorithm placed every VM in 1 of 1 workloads.** Proven to have no placement at all: 1.',report)
        self.mutate_json('run.json',lambda data:data['feasibility'][0].update(kind='CONSTRUCTIBLE',reason=None,witness='first_fit'))
        with self.assertRaisesRegex(ValueError,'feasibility differs'): validator.validate(self.directory)

    def test_the_recorded_witness_must_be_the_first_rule_that_works(self):
        for witness in ('first_fit',None):
            self.build(); self.mutate_json('run.json',lambda data:data['feasibility'][0].update(witness=witness))
            with self.subTest(witness=witness),self.assertRaisesRegex(ValueError,'feasibility differs'): validator.validate(self.directory)

    def test_idle_unused_hosts_are_checked_in_power_energy_and_the_reference(self):
        def build(unused): self.build(dict(runner.PRESETS['known-answer-tradeoff'],unused_hosts=unused,algorithms=['HO','GA','RuleStartHO']),(0,0))
        for unused in ('off','idle'):
            build(unused); validator.validate(self.directory)
            with (self.directory/'raw/cases.csv').open(newline='') as stream: row=next(csv.DictReader(stream))
            # The full 10-20 W host, plus the unused 100-200 W host at 100 W when it idles; both for 30 s.
            self.assertEqual((float(row['predicted_power_w']),float(row['observed_energy_j'])),{'off':(20.0,600.0),'idle':(120.0,3600.0)}[unused])
            result=placement_comparison.analyze(self.directory); report=placement_comparison.report(result,'scenario-fixture')
            self.assertEqual(result['references'][0]['optimum_objective_score'],{'off':20/220,'idle':120/220}[unused])
            self.assertEqual([row['gap'] for row in result['cases']],[0.0,0.0,0.0])
            self.assertEqual('Unused hosts count as powered on' in report,unused=='idle')
        # A run that declares idle hosts cannot report the lower energy or power of hosts that are off.
        for column,value in (('observed_energy_j','600.0'),('predicted_power_w','20.0')):
            build('idle')
            self.mutate_csv('raw/cases.csv',lambda rows:rows[1].__setitem__(rows[0].index(column),value))
            with self.subTest(column=column),self.assertRaises(ValueError): validator.validate(self.directory)
        build('idle'); self.mutate_json('config/resolved.json',lambda data:data.update(unused_hosts='off'))
        with self.assertRaises(ValueError): validator.validate(self.directory)

    def test_listed_vms_are_checked_against_the_declared_values(self):
        def listed(): self.build('known-answer-inventory',(1,0,0))
        listed(); validator.validate(self.directory)
        with (self.directory/'raw/cases.csv').open(newline='') as stream: row=next(csv.DictReader(stream))
        # Watts: 100+100*4000/8000 and 50+60*6000/6000. Joules: 100*120+50*60 and 110*120.
        self.assertEqual((float(row['predicted_power_w']),float(row['observed_energy_j'])),(260.0,28200.0))
        self.mutate_json('scenarios/replication-0.json',lambda data:data['inputs']['vms'][1].update(ramMiB=2048))
        with self.assertRaises(ValueError): validator.validate(self.directory)
        listed(); self.mutate_json('config/resolved.json',lambda data:data['vms'][1].update(count=1))
        with self.assertRaises(ValueError): validator.validate(self.directory)
        listed(); report=placement_comparison.report(placement_comparison.analyze(self.directory),'scenario-fixture')
        self.assertIn('every replication is the same workload',report); self.assertIn('(3 VMs, 2 hosts)',report)

    # The example of SCENARIOS.md: a host with a VM needs 150 W, and each of its 40,000 MIPS 200/40,000 W more.
    EXAMPLE={'config_version':1,'name':'mine','master_seed':1,'replications':1,'algorithms':['FirstFit','Given'],'placement':{'file':'now.csv'},
             'hosts':[{'count':4,'pes':16,'mips_per_pe':2500,'ram_mib':65536,'bw_mbps':10000,'storage_mib':2000000,'idle_w':150,'max_w':350}],
             'vms':[{'count':count,'label':label,'pes':pes,'mips_per_pe':2400,'ram_mib':ram,'bw_mbps':500,'storage_mib':50000,'length_seconds':600}
                    for label,count,pes,ram in (('db',1,8,32768),('web',4,2,4096),('batch',2,4,8192))],
             'workload':{'utilization':1.0,'release_seconds':0.0}}

    def example(self,hosts,**changes):
        names='db','web-1','web-2','web-3','web-4','batch-1','batch-2'
        self.build({**self.EXAMPLE,**changes},given=('vm,host_id\n'+''.join(f'{name},{host}\n' for name,host in zip(names,hosts))).encode())

    def test_overcommit_is_checked_and_never_hidden(self):
        shared={'overcommit':{'cpu':1.5},'workload':{'utilization':0.5,'release_seconds':0.0}}
        crowded=(0,0,0,0,0,0,0)     # 24 of 16 cores, all of the memory and 24*1200 of 40000 MIPS.
        self.example(crowded,**shared); validator.validate(self.directory)
        with (self.directory/'raw/cases.csv').open(newline='') as stream: row=list(csv.DictReader(stream))[1]
        self.assertEqual((float(row['predicted_power_w']),float(row['observed_energy_j']),float(row['observed_sla_violations'])),(294.0,176400.0,0.0))
        report=placement_comparison.report(placement_comparison.analyze(self.directory),'scenario-fixture')
        self.assertIn('**1 of 1**',report); self.assertIn('CPU overcommit 1.5:1',report); self.assertIn('at the given 50 % CPU load',report)
        def text(old,new): return lambda data:data.update(canonical_text=data['canonical_text'].replace(old,new))
        for path,change in (('run.json',lambda data:data.update(model_limits=validator.MODEL_LIMITS)),
                            ('config/resolved.json',lambda data:data.pop('overcommit')),
                            ('scenarios/replication-0.json',lambda data:data['inputs'].pop('cpu')),
                            ('scenarios/replication-0.json',lambda data:data['inputs']['cpu'].update(overcommitPercent=200)),
                            ('scenarios/replication-0.json',text('overcommit_cpu,1.5\n','')),
                            ('run.json',lambda data:data['effective_config'].pop('overcommit.cpu')),
                            ('run.json',lambda data:data.update(scenario_schema_version=3)),
                            ('config/resolved.json',lambda data:data['overcommit'].update(cpu=True))):
            self.example(crowded,**shared); self.mutate_json(path,change)
            with self.subTest(path=path),self.assertRaises(ValueError): validator.validate(self.directory)
        # In Python, 1 == True == 1.0. A percent must be a whole number.
        few={'overcommit':{'cpu':1.01},'workload':{'utilization':0.01,'release_seconds':0.0}}
        for value in (True,1.0):
            self.example((0,1,1,2,2,3,3),**few); validator.validate(self.directory)
            self.mutate_json('scenarios/replication-0.json',lambda data:data['inputs']['cpu'].update(utilizationPercent=value))
            with self.assertRaisesRegex(ValueError,'canonical specification'): validator.validate(self.directory)
        self.example((0,1,1,2,2,3,3)); self.mutate_json('run.json',lambda data:data.update(scenario_schema_version=4))
        with self.assertRaisesRegex(ValueError,'has scenario schema 3'): validator.validate(self.directory)
        for name,changed,message in (('too many cores',{**shared,'overcommit':{'cpu':1.49}},'and may promise 23 at overcommit.cpu 1.49'),
                                     ('an overload',{**shared,'workload':{'utilization':0.7,'release_seconds':0.0}},'40320 MIPS of CPU at utilization 0.7, but the host has 40000')):
            with self.subTest(name),self.assertRaisesRegex(ValueError,message): self.example(crowded,**changed)
        spec=runner.generated_spec(runner.resolve_config({**self.EXAMPLE,**shared}),0); spec['inputs']['hosts'][0]['pes']=4; spec['inputs']['cpu']['overcommitPercent']=1600
        with self.assertRaisesRegex(ValueError,'more cores than its host'): validator.placement_metrics(spec,[0]*7,self.resolved['objective'])

    # Host 0 has 24 cores at 2400 MIPS on 16 at 2500, which is 57600 of 40000 MIPS. Host 1 has nothing.
    CROWDED={'overcommit':{'cpu':1.5},'placement':{'file':'now.csv','cpu_overload':1.5},'vms':[{**vm,'ram_mib':1024} for vm in EXAMPLE['vms']]}

    def test_an_overloaded_placement_is_complete_evidence_without_watts(self):
        crowded=(0,)*7
        self.example(crowded,**self.CROWDED); validator.validate(self.directory)
        result=placement_comparison.analyze(self.directory); own=result['your_placement']
        self.assertEqual((own['power_w'],own['objective_value'],own['proven'],own['overloaded_hosts_total']),(None,None,True,1))
        self.assertEqual(own['overloaded_hosts'],[{'id':0,'class':'hosts.0','needed_mips':57600,'capacity_mips':40000,'cpu_percent':144,'vms_get_percent':69}])
        self.assertEqual(own['better']['hosts_in_use'],2)
        report=placement_comparison.report(result,'scenario-fixture')
        self.assertIn('Your placement (Given) overloads 1 of 4 hosts: the VMs on host 0 need 144 % of its CPU. They get 69 % of what they need, and work that runs all the time takes up to 1.44 times '
                      'as long, if all of them slow down equally. The watts and energy of this placement are not calculated, because an overloaded host would look cheaper than it is. '
                      'The best possible placement without overload uses 2 hosts and 588.0 W. This is proven.',report)
        self.assertIn('| Given | overloaded |',report); self.assertNotIn('| FirstFit | Given |',report); self.assertNotIn('Given found no',report)
        # The key alone changes nothing about a placement that fits.
        self.example((0,1,1,2,2,3,3),**self.CROWDED); validator.validate(self.directory)
        self.assertFalse((self.directory/'analysis/overloaded_hosts.csv').exists())
        self.assertIn('Your placement (Given) uses 4 hosts',placement_comparison.analyze(self.directory)['your_placement']['text'])

    def test_the_proof_that_no_placement_without_overload_exists(self):
        # Two hosts with 2 cores and three VMs with 1.5 of 2 cores of work each: the sum fits, but no two VMs fit on one host.
        hosts=[{**self.EXAMPLE['hosts'][0],'count':3,'pes':2}]; vms=[{**self.EXAMPLE['vms'][0],'count':4,'pes':2,'mips_per_pe':1800,'ram_mib':16}]
        self.build({**self.EXAMPLE,**self.CROWDED,'hosts':hosts,'vms':vms,'overcommit':{'cpu':2}},given=b'vm_id,host_id\n0,0\n1,0\n2,1\n3,2\n')
        result=placement_comparison.analyze(self.directory)
        self.assertEqual('INFEASIBLE',result['references'][0]['status'])
        self.assertIn('It is proven that no placement without overload exists.',result['your_placement']['text']); self.assertIs(result['your_placement']['proven'],True)
        self.assertEqual((1,0),tuple(row['no_placement'] for row in result['algorithms']))
        for algorithms in (['FirstFit','Given'],['Given']):
            self.build({**self.EXAMPLE,**self.CROWDED,'algorithms':algorithms,'hosts':hosts,'vms':vms,'overcommit':{'cpu':2}},given=b'vm_id,host_id\n0,0\n1,0\n2,1\n3,2\n')
            report=placement_comparison.report(placement_comparison.analyze(self.directory),'scenario-fixture')
            self.assertIn('**This run has no placement that could be simulated in 1 of 1 workloads.** Proven that none exists: 1.',report); self.assertNotIn('No algorithm placed',report)

    def test_altered_evidence_of_an_overload_is_refused(self):
        def table(row,column,value): return lambda rows:rows[row].__setitem__(rows[0].index(column),value)
        for path,change in (('analysis/overloaded_hosts.csv',table(1,'needed_mips','40008')),('analysis/overloaded_hosts.csv',table(1,'capacity_mips','57600')),('analysis/overloaded_hosts.csv',table(1,'host_id','1')),('analysis/overloaded_hosts.csv',table(1,'exact_need_hundredths','4000000')),
                            ('analysis/overloaded_hosts.csv',lambda rows:rows.pop()),('raw/cases.csv',table(2,'status','RUN_OK')),('raw/cases.csv',table(2,'status','NO_PLACEMENT')),
                            ('raw/cases.csv',table(2,'predicted_power_w','350')),('raw/cases.csv',table(2,'observed_energy_j','1')),('raw/cases.csv',table(2,'simulations','1')),
                            ('raw/placements.csv',table(8,'host_id','1')),('analysis/summary.csv',table(2,'no_placement','1')),('analysis/summary.csv',table(2,'observed_energy_mean_j','1'))):
            self.example((0,)*7,**self.CROWDED); self.mutate_csv(path,change)
            with self.subTest(path=path),self.assertRaises(ValueError): validator.validate(self.directory)
        for path,change in (('run.json',lambda data:data.pop('overloaded_cases')),('run.json',lambda data:data.update(overloaded_cases=0)),('run.json',lambda data:data.update(scenario_schema_version=4)),
                            ('run.json',lambda data:data.update(no_placement_cases=1,overloaded_cases=0)),('config/resolved.json',lambda data:data['placement'].update(cpu_overload=4)),
                            ('run.json',lambda data:data.update(model_limits=validator.SHARED_MODEL_LIMITS))):
            self.example((0,)*7,**self.CROWDED); self.mutate_json(path,change)
            with self.subTest(path=path),self.assertRaises(ValueError): validator.validate(self.directory)

    def test_the_placement_of_the_user_is_checked_against_the_file_that_the_run_keeps(self):
        now=(0,1,1,2,2,3,3)
        self.example(now); validator.validate(self.directory)
        with (self.directory/'raw/cases.csv').open(newline='') as stream: power={row['algorithm']:float(row['predicted_power_w']) for row in csv.DictReader(stream)}
        self.assertEqual(power,{'FirstFit':588.0,'Given':888.0})
        copy=self.directory/'config/placement.csv'
        copy.write_bytes(copy.read_bytes().replace(b'db,0',b'db,1'))
        with self.assertRaisesRegex(ValueError,'Hash mismatch: config/placement.csv'): validator.validate(self.directory)
        self.rehash()
        with self.assertRaisesRegex(ValueError,'Given placement differs from config/placement.csv'): validator.validate(self.directory)
        # Two equal hosts change places: every number stays, so only the file shows it.
        self.example(now)
        def swap(rows):
            for row in rows[1:]:
                if row[5]=='Given' and row[-1] in '12': row[-1]=str(3-int(row[-1]))
        self.mutate_csv('raw/placements.csv',swap)
        with self.assertRaisesRegex(ValueError,'Given placement differs from config/placement.csv'): validator.validate(self.directory)
        self.example(now); copy.unlink(); self.rehash()
        with self.assertRaisesRegex(ValueError,'Wrong required files'): validator.validate(self.directory)
        # Only the regular file itself counts: a pipe would block, and a link can lead out of the run.
        self.example(now); outside=self.directory.parent/'outside.csv'; outside.write_bytes(copy.read_bytes())
        for place in (lambda:os.mkfifo(copy),lambda:copy.symlink_to(outside)):
            copy.unlink(); place()
            done=subprocess.run([sys.executable,'-B',validator.__file__,str(self.directory)],capture_output=True,text=True,timeout=20)
            self.assertEqual((1,'INVALID: config/placement.csv is not a regular file\n'),(done.returncode,done.stderr))
        copy.unlink()
        self.build(); copy.write_bytes(b'vm_id,host_id\n'); self.rehash()
        with self.assertRaisesRegex(ValueError,'Wrong required files'): validator.validate(self.directory)

    def test_the_answer_about_the_placement_of_the_user(self):
        four='Your placement (Given) uses 4 hosts and 888.0 W. '; two='uses 2 hosts and 588.0 W, which saves 33.8 % of the power. '; unproven='It is not proven that this is the best possible one.'
        notes=' The watts are calculated with every VM at full CPU load and empty hosts %s. Moving the VMs and keeping a host free for a failure are not part of this answer.'
        for name,hosts,changes,limit,proven,text in (
                ('proven',(0,1,1,2,2,3,3),{},20000,True,four+'The best possible one '+two+'This is proven.'),
                ('no proof',(0,1,1,2,2,3,3),{},1,False,four+'The best one that was found, by FirstFit, '+two+unproven),
                # Every host is the same and the two empty ones need 150 W each, so nothing is saved.
                ('empty hosts on',(0,1,1,2,2,3,3),{'unused_hosts':'idle'},1,False,four+'No algorithm of this run found a better one, but that is no proof that none exists.'),
                # All seven VMs need 24 cores, so two hosts are the fewest. Other hosts and other VMs together, the same power.
                ('best',(3,3,3,3,3,1,1),{},20000,True,'Your placement (Given) uses 2 hosts and 588.0 W. It is the best possible one. This is proven.'),
                ('best, no proof',(3,3,3,3,3,1,1),{},1,False,'Your placement (Given) uses 2 hosts and 588.0 W. No algorithm of this run found a better one, but that is no proof that none exists.'),
                ('alone',(0,1,1,2,2,3,3),{'algorithms':['Given']},1,False,four+'This run has no other algorithm to compare it with.'),
                # 8 of 16 cores at 2400 of 2500 MIPS are 48 % of a host. FirstFit fills host 0 to 96 %.
                ('highest load',(0,1,1,2,2,3,3),{'objective':{'kind':'utilization'}},1,False,
                 'Your placement (Given) uses 4 hosts and 888.0 W (objective utilization: 0.48, lower is better). No algorithm of this run found a better one, but that is no proof that none exists.')):
            self.example(hosts,**changes)
            result=placement_comparison.analyze(self.directory,limit); own=result['your_placement']
            text+=notes%('left on' if 'unused_hosts' in changes else 'switched off')
            with self.subTest(name):
                self.assertEqual((proven,text),(own['proven'],own['text']))
                report=placement_comparison.report(result,'scenario-fixture')
                self.assertIn('- '+text,report); self.assertIn('nobody knows its effort and time',report)
                self.assertRegex(report,r'\| Given \| 1/1 .*\| - \|\n')
        (self.directory/'config/placement.csv').unlink(); self.build(); result=placement_comparison.analyze(self.directory)
        self.assertIsNone(result['your_placement']); self.assertNotIn('Given',placement_comparison.report(result,'scenario-fixture'))

    def test_misreported_missing_placements_are_rejected(self):
        def set_first_fit(column,value):
            def change(rows): next(row for row in rows if row[5]=='FirstFit')[rows[0].index(column)]=value
            return change
        for column,value in [('status','RUN_OK'),('error_code',''),('error_message','other'),('objective_score','0.5'),
                             ('observed_energy_j','1.0'),('simulations','1'),('evaluations','2')]:
            self.order_sensitive()
            self.mutate_csv('raw/cases.csv',set_first_fit(column,value))
            with self.subTest(column=column),self.assertRaises(ValueError): validator.validate(self.directory)
        for column in ('no_placement','objective_mean'):
            self.order_sensitive()
            def change(rows): next(row for row in rows if row[4]=='FirstFit')[rows[0].index(column)]='0'
            self.mutate_csv('analysis/summary.csv',change)
            with self.subTest(summary=column),self.assertRaises(ValueError): validator.validate(self.directory)
        self.order_sensitive()
        self.mutate_json('run.json',lambda data:data.update(successful_cases=8,no_placement_cases=0))
        with self.assertRaises(ValueError): validator.validate(self.directory)

    def test_a_search_cannot_hide_a_feasible_candidate_as_no_placement(self):
        self.order_sensitive()
        def hide(rows):
            row=next(row for row in rows if row[5]=='HO'); header=rows[0]
            row[header.index('status'):header.index('status')+3]=['NO_PLACEMENT','ALGORITHM_NO_FEASIBLE_PLACEMENT','No feasible final placement']
            for field in validator.OUTCOME_FIELDS: row[header.index(field)]=''
            row[header.index('simulations')]='0'
        self.mutate_csv('raw/cases.csv',hide)
        self.mutate_csv('raw/placements.csv',lambda rows:rows.__setitem__(slice(None),[row for row in rows if row[5]!='HO']))
        with self.assertRaisesRegex(ValueError,'Case status disagrees'): validator.validate(self.directory)

    def test_a_rule_must_match_its_declared_placement(self):
        # Swapping equal hosts keeps every metric, so only re-deriving the rule can notice it.
        def swap(rows):
            for row in rows[1:]:
                if row[5]=='GreedyDecreasing': row[-1]=str(1-int(row[-1]))
        self.order_sensitive(); self.mutate_csv('raw/placements.csv',swap)
        with self.assertRaisesRegex(ValueError,'declared rule'): validator.validate(self.directory)

    def test_random_controls_keep_one_incumbent(self):
        self.order_sensitive()
        def accept(rows):
            row=[row for row in rows if row[5]=='RandomSearch'][1]; row[rows[0].index('accepted')]='true'
        self.mutate_csv('raw/evaluations.csv',accept)
        with self.assertRaisesRegex(ValueError,'slot acceptance'): validator.validate(self.directory)

    def test_rule_started_members_must_match_their_rules(self):
        # Only GreedyDecreasing places these VMs, so it alone fixes a member: the fourth.
        self.order_sensitive()
        def lose(member):
            def change(rows):
                header=rows[0]; row=[row for row in rows if row[5]=='RuleStartHO'][member]
                for field in ('objective_score','predicted_power_w','predicted_reserved_peak_utilization','normalized_power','normalized_utilization'):
                    row[header.index(field)]=''
                row[header.index('feasible')]='false'
            return change
        self.mutate_csv('raw/evaluations.csv',lose(3))
        with self.assertRaisesRegex(ValueError,'declared rule'): validator.validate(self.directory)
        # A random member is not tied to a rule; losing it is only caught by its later proposals.
        self.order_sensitive(); self.mutate_csv('raw/evaluations.csv',lose(4))
        with self.assertRaisesRegex(ValueError,'slot acceptance'): validator.validate(self.directory)

    def test_altered_algorithm_definitions_are_rejected(self):
        self.mutate_json('run.json',lambda data:data['algorithm_definitions'].__setitem__('HO','another rule'))
        with self.assertRaises(ValueError): validator.validate(self.directory)

    def test_comparison_shows_missing_placements_ties_and_proven_gaps(self):
        self.order_sensitive()
        before={path:path.read_bytes() for path in self.directory.rglob('*') if path.is_file()}
        result=placement_comparison.analyze(self.directory)
        self.assertEqual([(row['status'],row['proof']) for row in result['references']],[('PROVEN','branch_and_bound+enumeration')])
        by_name={row['algorithm']:row for row in result['algorithms']}
        self.assertEqual((by_name['FirstFit']['placed'],by_name['FirstFit']['no_placement'],by_name['FirstFit']['mean_gap']),(0,1,None))
        self.assertEqual((by_name['HO']['optimal'],by_name['HO']['mean_gap'],by_name['HO']['mean_evaluations_to_best']),(1,0.0,1))
        self.assertEqual(by_name['HO']['candidate_feasibility_rate'],1.0)
        pair=next(row for row in result['pairs'] if (row['algorithm_a'],row['algorithm_b'])==('HO','GreedyDecreasing'))
        self.assertEqual((pair['a_better'],pair['equal'],pair['b_better']),(0,1,0))
        text=placement_comparison.report(result,'scenario-fixture')
        self.assertIn('HO never improved on GreedyDecreasing',text)
        self.assertIn('only GreedyDecreasing placed every VM in 1',text)
        self.assertIn('RuleStartHO against HO: better in 0, equal in 1, worse in 0',text)
        output=Path(self.temp.name)/'compared'; output.mkdir()
        placement_comparison.write(result,self.directory,output)
        manifest=json.loads((output/'comparison.json').read_text())
        self.assertEqual(manifest['run_manifest_sha256'],hashlib.sha256((self.directory/'run.json').read_bytes()).hexdigest())
        self.assertEqual({name:hashlib.sha256((output/name).read_bytes()).hexdigest() for name in manifest['files']},manifest['files'])
        self.assertEqual(before,{path:path.read_bytes() for path in self.directory.rglob('*') if path.is_file()})

    def test_comparison_reports_no_gap_without_a_proof(self):
        self.order_sensitive()
        result=placement_comparison.analyze(self.directory,state_limit=1)
        self.assertEqual(result['references'][0]['status'],'UNKNOWN')
        self.assertIsNone(result['references'][0]['optimum_objective_score'])
        self.assertTrue(all(row['gap'] is None and row['optimal'] is None for row in result['cases']))
        self.assertIn('No gap is reported',placement_comparison.report(result,'scenario-fixture'))

    def test_tampered_file_hash_is_rejected(self):
        path=self.directory/'raw/cases.csv'
        path.write_text(path.read_text().replace(',400.0,',',401.0,'))
        with self.assertRaises(ValueError): validator.validate(self.directory)

    def test_tampered_resolved_and_requested_documents_are_rejected(self):
        self.mutate_json('config/resolved.json',lambda data:data['vms'].__setitem__('count',3))
        with self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        self.mutate_json('config/requested.json',lambda data:data.__setitem__('replications',2))
        with self.assertRaises(ValueError): validator.validate(self.directory)

    def test_altered_feasibility_effective_map_and_objective_are_rejected(self):
        self.mutate_json('run.json',lambda data:data['feasibility'][0].__setitem__('kind','UNPROVED'))
        with self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        text=(self.directory/'effective.properties').read_text()
        (self.directory/'effective.properties').write_text(text.replace('vm.count=2','vm.count=3'))
        with self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        self.mutate_json('run.json',lambda data:data['objective'].__setitem__('kind','utilization'))
        with self.assertRaises(ValueError): validator.validate(self.directory)

    def test_mixed_schema_keys_are_rejected(self):
        self.mutate_json('run.json',lambda data:data.__setitem__('stress_schema_version',1))
        with self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        self.mutate_json('run.json',lambda data:data.__setitem__('schema_version',2))
        with self.assertRaises(ValueError): validator.validate(self.directory)

    def test_rehashed_predicted_and_observed_tampers_are_rejected(self):
        for column,value in [('objective_score','400.0'),('predicted_power_w','401.0'),
                             ('predicted_reserved_peak_utilization','0.5'),('normalized_power','0.5'),
                             ('normalized_utilization','0.5'),('observed_utilization','0.5'),
                             ('observed_energy_j','24001.0'),('observed_energy_kwh','0.01'),
                             ('observed_horizon_s','61.0'),('release_s','0'),('observed_sla_rate','1'),
                             ('observed_completed_cloudlets','1'),('evaluations','131'),('scenario_seed','1'),
                             ('scenario_sha256','0'*64),('simulations','0')]:
            self.mutate_csv('raw/cases.csv',lambda rows:rows[1].__setitem__(rows[0].index(column),value))
            with self.subTest(column=column),self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        self.mutate_csv('raw/cases.csv',lambda rows:rows[1].__setitem__(rows[0].index('objective_score'),'0.5'))
        with self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        self.mutate_csv('raw/cases.csv',lambda rows:rows[1].__setitem__(rows[0].index('objective_kind'),'utilization'))
        with self.assertRaises(ValueError): validator.validate(self.directory)

    def test_rehashed_trace_components_order_and_summary_mean_are_rejected(self):
        self.mutate_csv('raw/evaluations.csv',lambda rows:rows[1].__setitem__(rows[0].index('normalized_power'),'0.5'))
        with self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        self.mutate_csv('raw/evaluations.csv',lambda rows:rows[1].__setitem__(rows[0].index('best_power_w'),'401.0'))
        with self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        self.mutate_csv('raw/evaluations.csv',lambda rows:rows.__setitem__(slice(1,3),rows[1:3][::-1]))
        with self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        self.mutate_csv('analysis/summary.csv',lambda rows:rows[1].__setitem__(rows[0].index('objective_mean'),'0.5'))
        with self.assertRaises(ValueError): validator.validate(self.directory)

    def test_unlisted_evidence_files_are_rejected(self):
        (self.directory/'notes.txt').write_text('stray payload')
        with self.assertRaisesRegex(ValueError, 'Unlisted evidence files'):
            validator.validate(self.directory)

    def test_rehashed_placement_tampers_are_rejected(self):
        # Both tight VMs saturate their own host, so any merge is infeasible.
        self.mutate_csv('raw/placements.csv',lambda rows:rows[2].__setitem__(-1,'0'))
        with self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        self.mutate_csv('raw/placements.csv',lambda rows:rows[1].__setitem__(-1,'2'))
        with self.assertRaises(ValueError): validator.validate(self.directory)

    def test_missing_file_missing_spec_and_counters_are_rejected(self):
        (self.directory/'raw/placements.csv').unlink()
        with self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        (self.directory/'scenarios/replication-0.json').unlink()
        with self.assertRaises(ValueError): validator.validate(self.directory)
        self.build()
        self.mutate_json('run.json',lambda data:data.__setitem__('completed_evaluations',data['completed_evaluations']+1))
        with self.assertRaises(ValueError): validator.validate(self.directory)


if __name__=='__main__':
    unittest.main()
