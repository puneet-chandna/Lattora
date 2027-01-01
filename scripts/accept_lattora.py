#!/usr/bin/env python3
"""Native archive acceptance. Reports bind evidence to the exact archive hash.

The driver uses CI Python only to supervise. Every app command, validator,
TUI and management fixture runs with the archive's Python/Java, a fresh HOME,
and a PATH containing no Python, Java, Git or Maven.
"""
import argparse
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import shlex
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

from lattora_context import sha256, target_platform, load_json, verify_distribution, version_tuple


def bash_config(home):
    return home/('.bash_profile' if sys.platform == 'darwin' else '.bashrc')


def require(value, message):
    if not value: raise ValueError(message)


def run(command, env, cwd, log, *, success=True, timeout=1200):
    with log.open('w') as output:
        process = subprocess.run([str(p) for p in command],env=env,cwd=cwd,
                                 stdout=output,stderr=subprocess.STDOUT,timeout=timeout)
    require((process.returncode == 0) == success,
            f'Unexpected exit {process.returncode}: {command}; see {log}')
    return process.returncode


@contextmanager
def read_only(home):
    """HOME as a sandbox shows it: no folder takes a new file and no lock can be written."""
    paths = [Path(folder) for folder, _, _ in os.walk(home)]+list(home.rglob('*.lock'))
    modes = [(path,path.stat().st_mode & 0o777) for path in paths]
    try:
        for path,mode in modes: path.chmod(mode & 0o555)
        yield
    finally:
        for path,mode in modes: path.chmod(mode)


def sandbox(command, env, home, logs, work):
    """Every kind of command with a HOME that cannot be written. Results go to the current folder, and only if asked."""
    work.mkdir(); example=['run','--profile','scenario','--preset','resource-pressure','--plain']
    with read_only(home):
        for index,arguments in enumerate((['--help'],['run','--help'],['validate','--help'],['doctor'],[*example,'--dry-run'])):
            run([command,*arguments],env,work,logs/f'sandbox-{index}.log')
        log=logs/'sandbox-refused.log'; run([command,*example],env,work,log,success=False)
        fix=shlex.join(['lattora',*example,'--output-dir','./lattora-results'])
        require('Use: '+fix in log.read_text().splitlines() and not list(work.iterdir()),'No clear command for a read-only results folder')
        run([command,*shlex.split(fix)[1:]],env,work,logs/'sandbox-run.log')
        result,=(work/'lattora-results').glob('scenario-*')
        for action in ('validate','compare'):
            run([command,action,result,'--output-dir','./lattora-results'],env,work,logs/f'sandbox-{action}.log')
        run([command,'report',result],env,work,logs/'sandbox-report.log')
        run([command,'uninstall','--yes'],env,work,logs/'sandbox-uninstall.log',success=False)
        for arguments in (['agent'],['presets'],['results'],['status'],['explain','latest'],['results','show','latest']):
            ask(command,arguments,env,work,logs)
        refused=ask(command,example[:-1],env,work,logs,error='DATA_FOLDER_READ_ONLY')
        require(refused['next']==[shlex.join(['lattora',*example[:-1],'--json','--output-dir','./lattora-results'])],'No clear next command in JSON')
    require(command.is_file(),'Uninstall changed a read-only installation')


def ask(command, arguments, env, cwd, logs, *, error=None, code=0):
    """One command with --json: exactly one object on stdout, and the exit code fits it."""
    process=subprocess.run([str(command),*map(str,arguments),'--json'],env=env,cwd=cwd,capture_output=True,text=True,timeout=600)
    with (logs/'json.log').open('a') as log: log.write(f'{arguments}: {process.returncode}\n{process.stdout}{process.stderr}\n')
    require(process.stdout.count('\n')==1,f'Not one line of JSON: {arguments}')
    found=json.loads(process.stdout)
    require(found['ok']==(process.returncode==code) and found.get('error',{}).get('code')==error,f'Unexpected answer: {arguments}; see {logs}/json.log')
    return found


def agent_session(command, env, cwd, logs):
    """What an AI agent does: read the guide, plan, run, read, explain, run in the background. Then a runner is killed."""
    place=['--output-dir','agent results']
    run([command,'agent'],env,cwd,logs/'agent-guide.log')
    require('lattora' in ask(command,['agent'],env,cwd,logs)['data']['guide'],'No guide')
    require(ask(command,['doctor',*place],env,cwd,logs)['data']['installed'],'Doctor does not know the installed app')
    example=['run','--profile','scenario','--preset','resource-pressure',*place]
    require(ask(command,[*example,'--dry-run'],env,cwd,logs)['data']['work']['vms']==36,'Wrong plan')
    done=ask(command,example,env,cwd,logs)['data']; directory=done['run']['directory']
    require(done['run']['validation']=='PASS' and len(done['algorithms'])==4 and done['claims']['kind']=='descriptive','Wrong result')
    require(ask(command,['results','show','latest',*place],env,cwd,logs)['data']['algorithms']==done['algorithms'],'Another result later')
    placed=ask(command,['placement',directory],env,cwd,logs)['data']
    require(placed['hosts_total']==10 and sum(len(host['vms']) for host in placed['hosts'])==36,'Not every VM has a host')
    require(ask(command,['validate',directory,*place],env,cwd,logs)['data']['validation']=='PASS','Validation failed')
    require(ask(command,['compare',directory,*place],env,cwd,logs)['data']['workloads']==1,'Wrong comparison')
    require(Path(ask(command,['report',directory],env,cwd,logs)['data']['files']['html']).is_file(),'No report')
    moved=ask(command,['run','--profile','dynamic','--preset','day-hosts-off',*place],env,cwd,logs)['data']['overall']
    require(len(moved)==1 and moved[0]['saving_kj']>0 and moved[0]['cautions']==[],'Wrong saving')
    ask(command,['run','--profile','scenario','--preset','known-answer-infeasible',*place],env,cwd,logs,error='INFEASIBLE')
    ask(command,['run','--profile','research'],env,cwd,logs,error='CONFIRMATION_NEEDED')
    ask(command,['results','show','no-such-run'],env,cwd,logs,error='RUN_NOT_FOUND')
    configured_session(command,env,cwd,logs,place)
    overcommit_session(command,env,cwd,logs,place)
    tuning_session(command,env,cwd,logs,place)
    background_session(command,env,cwd,logs,place)
    killed_runner(command,env,cwd,logs,place)


def configured_session(command, env, cwd, logs, place):
    """A whole experiment without a JSON file: `config new` in a pipe, and the same experiment again."""
    made=subprocess.run([str(command),'config','new','scenario','--output','-','--set','replications=2',
                         '--host','count=2,pes=8,mips_per_pe=3000,ram_mib=32768,bw_mbps=10000,storage_mib=500000,idle_w=100,max_w=250',
                         '--vm','count=5,pes=2,mips_per_pe=2000,ram_mib=4096,bw_mbps=500,storage_mib=20000,length_seconds=60'],
                        env=env,cwd=cwd,capture_output=True,timeout=60)
    require(made.returncode==0,'No configuration'); example=['run','--profile','scenario','--config','-',*place,'--json']
    ran=subprocess.run([str(command),*example],env=env,cwd=cwd,input=made.stdout,capture_output=True,timeout=600)
    (logs/'configured.log').write_bytes(made.stdout+made.stderr+ran.stdout+ran.stderr)
    require(ran.returncode==0,f'The configuration of stdin did not run; see {logs}/configured.log'); done=json.loads(ran.stdout)['data']
    require(done['run']['validation']=='PASS' and done['workload']['vms']==5 and done['workload']['replications']==2,'Another experiment ran')
    repeat=shlex.split(ask(command,['results','show',done['run']['directory']],env,cwd,logs)['data']['repeat'])
    energy=lambda data: {row['name']:row['energy_kj_mean'] for row in data['algorithms']}
    require(energy(ask(command,repeat[1:-1],env,cwd,logs)['data'])==energy(done),'The repeated run has other results')


def overcommit_session(command, env, cwd, logs, place):
    """Hosts that have promised twice their cores. Worked out by hand: four, four and two VMs use 100, 100 and 50 % of three hosts, so 550 W for 60 s."""
    ask(command,['config','new','scenario','--output','crowded.json','--set','overcommit.cpu=2','--set','workload.utilization=0.5',
                 '--host','count=5,pes=8,mips_per_pe=2400,ram_mib=65536,bw_mbps=10000,storage_mib=500000,idle_w=100,max_w=200',
                 '--vm','count=10,pes=4,mips_per_pe=2400,ram_mib=4096,bw_mbps=100,storage_mib=10000,length_seconds=60'],env,cwd,logs)
    run([command,'run','--profile','scenario','--config','crowded.json',*place,'--plain'],env,cwd,logs/'overcommit.log')
    require('waiting for a core' in (logs/'overcommit.log').read_text(),'The run does not say what it assumes')
    shown=ask(command,['results','show','latest',*place],env,cwd,logs)['data']; directory=shown['run']['directory']
    require(shown['run']['validation']=='PASS' and shown['claims']['replay']=='full' and shown['workload']['overcommit_cpu']==2
            and [(row['energy_kj_mean'],row['hosts_in_use']['max']) for row in shown['algorithms']]==[(33,3)]*4,'Wrong result with overcommit')
    require(ask(command,['validate',directory,*place],env,cwd,logs)['data']['validation']=='PASS','Validation of overcommit failed')
    require(ask(command,['compare',directory,*place],env,cwd,logs)['data']['proven_workloads']==1,'No proof with overcommit')
    # Five of the VMs on the first host need 24,000 of its 19,200 MIPS. That is calculated and checked, and the algorithms are as good as before.
    (cwd/'crowded.csv').write_text('vm_id,host_id\n'+''.join(f'{vm},{host}\n' for vm,host in enumerate([0]*5+[1]*3+[2]*2)))
    found=ask(command,['run','--profile','scenario','--config','crowded.json',*(word for change in ('overcommit.cpu=2.5','algorithms=["FirstFit","Given"]','optimizer=null','placement.file=crowded.csv',
                       'placement.cpu_overload=1.25') for word in ('--set',change)),*place],env,cwd,logs)['data']
    own=found['your_placement']
    require([(host['id'],host['cpu_percent'],host['vms_get_percent']) for host in own['overloaded_hosts']]==[(0,125,80)] and own['power_w'] is None and own['better']['power_w']==550,'Wrong overload')
    require(ask(command,['validate',found['run']['directory'],*place],env,cwd,logs)['data']['validation']=='PASS','Validation of an overload failed')


LONG=['--profile','stress','--vms','500','--hosts','100','--population','30','--iterations','40','--replications','2']


def recorded_session(command, env, cwd, logs, guide):
    """The example with real VMs, and the same with all servers on: once calculated, once simulated."""
    found=ask(command,['run','--profile','dynamic','--preset','recorded-cloud','--output-dir','recorded'],env,cwd,logs)['data']['recorded_cloud']
    off,(moved,)=found['switching_off'],found['moving']
    line=next(line for line in guide.splitlines() if line.startswith('| `recorded-cloud`'))
    require(off['calculated_from_this_run'] and not off['simulated'] and found['cpu_use_percent']==10,'The answer does not say what is calculated and assumed')
    for shown in (f"{found['servers']['needed_at_least']} servers",f"{moved['saving_percent']:.1f} %",f"{moved['moves']} moves"):
        require(shown in line,'The guide shows another result for recorded-cloud: '+shown)
    run([command,'config','new','dynamic','--preset','recorded-cloud','--output','all-on.json'],env,cwd,logs/'recorded-config.log')
    document=load_json(cwd/'all-on.json')
    document.update(unused_hosts='idle',replanners=['None'])
    for name in ('replan_every_ms','max_moves_per_round','move_price_j_per_gib'): document.pop(name,None)
    for name in ('boot_ms','boot_w'): document['hosts'][0].pop(name)
    (cwd/'all-on.json').write_text(json.dumps(document))
    second=ask(command,['run','--profile','dynamic','--config','all-on.json','--output-dir','recorded all on'],env,cwd,logs)['data']['recorded_cloud']
    really=second['energy_kwh']['None']; require(second['switching_off']['saving_percent'] is None,'A saving by switching off, although every server stayed on')
    require(abs(off['all_servers_on_kwh']/really-1)<.0005,f"Calculated {off['all_servers_on_kwh']} kWh with all servers on, but a second run needs {really}")


def tuning_session(command, env, cwd, logs, place):
    """A small tuning run: the plan first, then the answer in words, checked and repeated by the second program, and a report. A changed answer is refused."""
    example=['run','--profile','tuning','--preset','heterogeneous-hosts','--populations','4,18',*place]
    for change in ('replications=10','algorithms=["HO","GA"]','optimizer.population=10','optimizer.iterations=4'): example+=['--set',change]
    require(ask(command,[*example,'--dry-run'],env,cwd,logs)['data']['work']['runs']==6,'Wrong plan of a tuning run')
    done=ask(command,example,env,cwd,logs)['data']; directory=Path(done['run']['directory']); answer=done['answer']
    require(done['run']['validation']=='PASS' and done['claims']['replay']=='full' and answer['title'].startswith('Use ') and answer['command'],'No answer of a tuning run')
    require(answer['title'] in subprocess.run([str(command),'results','show',str(directory)],env=env,cwd=cwd,capture_output=True,text=True,timeout=60).stdout,'The answer is not shown')
    require(ask(command,['validate',directory,*place],env,cwd,logs)['data']['validation']=='PASS','Validation of a tuning run failed')
    require(Path(ask(command,['report',directory],env,cwd,logs)['data']['files']['html']).is_file(),'No report of a tuning run')
    copy=cwd/'copied tuning run'; shutil.copytree(directory,copy)
    ask(command,['validate',copy,*place],env,cwd,logs,error='RUN_MOVED'); shutil.rmtree(copy)
    result=directory/'result.json'; before=result.read_text()
    changed=before.replace('"NOTHING_BETTER"','"BETTER_SETTING"').replace('"default": true','"default": false'); require(changed!=before,'Nothing to change in the result')
    result.write_text(changed); ask(command,['validate',directory,*place],env,cwd,logs,error='VALIDATION_FAILED')
    result.write_text(before); require(ask(command,['validate',directory,*place],env,cwd,logs)['data']['validation']=='PASS','The run as it was is refused')


def background_session(command, env, cwd, logs, place):
    """A run goes on after `start` has answered. One is stopped, and one gives its result."""
    directory=ask(command,['start',*LONG,*place],env,cwd,logs)['data']['run']['directory']
    require([run['directory'] for run in ask(command,['status',directory],env,cwd,logs)['data']['runs']]==[directory],'The started run was not shown')
    require(ask(command,['wait',directory,'--timeout','1'],env,cwd,logs,code=3)['data']['working']==1,'The started run does not work')
    stopped=ask(command,['cancel',directory],env,cwd,logs)['data']
    require(stopped['changed'] and stopped['run']['state']=='cancelled','The run was not stopped')
    require(ask(command,['status',*place],env,cwd,logs)['data']['working']==0,'A stopped run still works')
    directory=ask(command,['start','--profile','scenario','--preset','resource-pressure',*place],env,cwd,logs)['data']['run']['directory']
    require(ask(command,['wait',directory,'--timeout','300'],env,cwd,logs)['data']['run']['validation']=='PASS','The started run has no result')


def killed_runner(command, env, cwd, logs, place):
    """The system frees the locks of a killed runner and its Java process, so the run is not shown as working for ever."""
    process=subprocess.Popen([str(command),'run',*LONG,*place,'--json'],env=env,cwd=cwd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        deadline=time.monotonic()+60
        while not ask(command,['status',*place],env,cwd,logs)['data']['working']:
            require(process.poll() is None and time.monotonic()<deadline,'The working run was not shown')
    finally: process.kill(); process.wait()
    require(ask(command,['explain','latest',*place],env,cwd,logs)['data']['error']['code']=='RUN_LOST','A killed runner is not named')
    deadline=time.monotonic()+300
    while ask(command,['status',*place],env,cwd,logs)['data']['working']:
        require(time.monotonic()<deadline,'The run of a killed runner is not lost')
        time.sleep(1)


def skills(home):
    return [home/folder/'skills/lattora-vm-placement/SKILL.md' for folder in ('.claude','.agents')]


def check_skills(home, expected):
    """Both files have the text of this installation, or are absent."""
    text=(expected/'scripts/agent_skill.md').read_bytes() if expected else None
    for path in skills(home): require((path.read_bytes() if path.exists() else None)==text,f'Wrong skill file: {path}')


def fixture_bundle(original, destination, version):
    """A diagnostic version fixture, never eligible for release publication."""
    shutil.copytree(original,destination)
    jar = destination/'engine/app.jar'; temporary = jar.with_suffix('.fixture')
    with zipfile.ZipFile(jar) as source, zipfile.ZipFile(temporary,'w') as output:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == 'META-INF/MANIFEST.MF':
                old = load_json(original/'distribution.json')['version'].encode()
                data = data.replace(b'Implementation-Version: '+old,b'Implementation-Version: '+version.encode())
            output.writestr(item,data)
    temporary.replace(jar)
    skill = destination/'scripts/agent_skill.md'
    with skill.open('a') as output: output.write('Fixture '+version+'\n')
    manifest = load_json(destination/'distribution.json')
    manifest.update(version=version,diagnostic=True)
    for path in (jar,skill): manifest['files'][path.relative_to(destination).as_posix()] = {'sha256':sha256(path),'size':path.stat().st_size}
    (destination/'distribution.json').write_text(json.dumps(manifest))
    verify_distribution(destination)


def management(root, workspace):
    from unittest.mock import patch
    import lattora_install as manager
    import lattora
    base = manager.install_root(); original = root.name
    # The update must be newer than the version under test.
    major, minor, patch_number = version_tuple(original); version = f'{major}.{minor}.{patch_number+1}'
    fixture = workspace/'diagnostic update fixture'
    fixture_bundle(root,fixture,version)
    archive = workspace/'fixture.tar.gz'
    with tarfile.open(archive,'w:gz') as stream: stream.add(fixture,arcname='fixture')
    manifest = {'version':version}
    asset = {'name':'fixture.tar.gz','sha256':sha256(archive),'size':archive.stat().st_size}
    def local_download(url, destination, record, progress): shutil.copyfile(archive,destination)
    with patch.object(manager,'discover_release',return_value=(manifest,asset)):
        with patch.object(manager,'download',side_effect=ValueError('interrupted fixture download')):
            require(lattora.main(['update']) == 1,'Interrupted update was accepted')
        require((base/'current').resolve() == root,'Interrupted download changed active version')
        with patch.object(manager,'download',side_effect=local_download):
            # The old session stays usable throughout activation and rollback.
            with manager.session_lock(root):
                require(lattora.main(['update','--check']) == 0,'Check update failed')
                require((base/'current').resolve() == root,'Check update changed active version')
                require(lattora.main(['update',version]) == 0,'Pinned update failed')
                require((base/'current').resolve().name == version,'Update did not activate')
                require(root.exists(),'Update removed running release')
                check_skills(Path.home(),base/'versions'/version)
                require(lattora.main(['rollback']) == 0,'Rollback failed')
                require((base/'current').resolve() == root,'Rollback did not restore release')
                check_skills(Path.home(),root)
                # An older version only activates the update. The first command of the new version writes the skill.
                manager.update(version); check_skills(Path.home(),root)
                subprocess.run([str(manager.command_path()),'presets'],check=True,stdout=subprocess.DEVNULL)
                check_skills(Path.home(),base/'versions'/version)
                require(lattora.main(['rollback']) == 0,'Second rollback failed')
    # Two separate installers must serialize the same real payload safely.
    env = dict(os.environ)
    commands = [subprocess.Popen([str(fixture/'bin/lattora'),'_install','--no-modify-path'],
                                env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE) for _ in range(2)]
    for process in commands:
        _, error = process.communicate(timeout=120)
        require(process.returncode == 0,'Concurrent install failed: '+error.decode())
    manager.rollback()
    require((base/'current').resolve() == root,'Concurrent rerun lost rollback history')
    damaged = workspace/'damaged fixture'; shutil.copytree(root,damaged)
    manifest_path = damaged/'distribution.json'
    manifest_path.write_text('{}')
    require(subprocess.run([str(damaged/'bin/lattora'),'run','--profile','smoke','--plain'],
                           env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode != 0,
            'Damaged manifest executed an experiment')
    shutil.copyfile(root/'distribution.json',manifest_path)
    with (damaged/'engine/app.jar').open('ab') as output: output.write(b'altered')
    require(subprocess.run([str(damaged/'bin/lattora'),'run','--profile','smoke','--plain'],
                           env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode != 0,
            'Altered engine executed an experiment')
    # Hash-valid JAR with conflicting provenance must also fail before execution.
    fixture_bundle(root,workspace/'provenance fixture','9.9.9')
    mismatch = workspace/'provenance fixture'
    manifest = load_json(mismatch/'distribution.json'); manifest['version'] = original
    (mismatch/'distribution.json').write_text(json.dumps(manifest))
    require(subprocess.run([str(mismatch/'bin/lattora'),'run','--profile','smoke','--plain'],
                           env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode != 0,
            'Conflicting engine provenance executed an experiment')


async def ui(root):
    from lattora_computer import Computer
    from lattora_run_page import Run
    from lattora_workbench import Workbench
    import lattora_runs as runs
    from textual.widgets import Button, Input
    import urllib.request
    # Any in-process network attempt makes acceptance fail; workers have no
    # automatic network path, and PATH omits curl/wget too.
    def offline(*args, **kwargs): raise AssertionError('Unexpected network request')
    urllib.request.urlopen = offline
    app = Workbench()
    async with app.run_test(size=(80,24)) as pilot:
        async def until(predicate, seconds=40):
            deadline = time.monotonic()+seconds
            while not predicate():
                require(time.monotonic() < deadline,'TUI operation timed out')
                await pilot.pause(.1)
        await until(lambda:app.checked is not None)
        require(app.ready,'Installed TUI readiness failed')
        app.start_preset('smoke','')
        await until(lambda:isinstance(app.screen,Run) and app.screen.data)
        page = app.screen
        for width,height in ((120,34),(80,24),(60,18)):
            await pilot.resize_terminal(width,height); await pilot.pause(.1)
        await until(lambda:not page.live and (page.scene or page.problem))
        require(page.problem is None and page.data['exit_code'] == 0 and page.data['validation'] == 'PASS','Installed TUI Smoke failed')
        app.action_computer(); await until(lambda:isinstance(app.screen,Computer))
        app.go_home(); app.adjust('stress','small'); await until(lambda:app.screen.query('#field-vms'))
        for name,value in {'vms':'1000','hosts':'200','population':'30','iterations':'100','replications':'5','limit':'5m'}.items():
            app.screen.query_one('#field-'+name,Input).value=value
        app.screen.action_start()
        await until(lambda:isinstance(app.screen,Run) and app.screen.data)
        page = app.screen; folder = Path(page.data['output_directory'])
        await until(lambda:page.following.evaluations)
        app.action_cancel(); await until(lambda:app.screen.query('#confirm'))
        app.screen.query_one('#confirm',Button).press()
        await until(lambda:not page.live)
        require(page.data['status'] == 'interrupted' and page.data['exit_code'] != 0,'Cancellation reported success')
        require(runs.locked(folder) is False,'Cancelled TUI left its owned child alive')
    print('PASS: installed TUI, real worker, resize, navigation and cancellation')


def accept(archive, report):
    archive = archive.resolve(); report = report.resolve(); report.parent.mkdir(parents=True,exist_ok=True)
    logs = report.parent/('acceptance-'+target_platform()); logs.mkdir(exist_ok=True)
    evidence = {'schema':1,'platform':target_platform(),'archive':archive.name,'sha256':sha256(archive),'status':'RUNNING','checks':[]}
    report.write_text(json.dumps(evidence,indent=2)+'\n')
    try:
        with tempfile.TemporaryDirectory(prefix='lattora native acceptance ') as temporary:
            work = Path(temporary); extracted=work/'extracted'; extracted.mkdir()
            with tarfile.open(archive,'r:gz') as stream: stream.extractall(extracted,filter='data')
            roots=list(extracted.iterdir()); require(len(roots)==1,'Unexpected archive layout')
            staged=roots[0]; manifest=verify_distribution(staged)
            evidence['version']=manifest['version']; evidence['source_revision']=manifest['source_revision']
            home=work/'fresh user home'; home.mkdir(); cwd=work/'arbitrary invocation'; cwd.mkdir()
            for name in ('.claude','.codex'): (home/name).mkdir()       # Both agents are present.
            tools=work/'tools'; tools.mkdir()
            # The shell launcher needs dirname; no application runtimes are exposed.
            for name in ('dirname','uname','getconf','mktemp','rm','mkdir','wc','tr','tar','awk','gzip','sha256sum','shasum'):
                path=shutil.which(name)
                if path: (tools/name).symlink_to(path)
            env={'HOME':str(home),'PATH':str(tools),'SHELL':'/bin/bash','TERM':'xterm-256color',
                 'LANG':'en_US.UTF-8','PYTHONDONTWRITEBYTECODE':'1','NO_COLOR':'1','LATTORA_BUNDLED':'1'}
            for name in ('python','python3','java','javac','git','mvn'):
                require(shutil.which(name,path=env['PATH']) is None,'System tool available: '+name)
            from build_lattora import installer_script
            asset={'name':archive.name,'sha256':sha256(archive),'size':archive.stat().st_size}
            installer=work/'install.sh'; installer.write_text(installer_script(manifest['version'],{target_platform():asset}))
            # Route only the expected official URL to the exact accepted archive.
            curl=tools/'curl'
            expected='https://github.com/puneet-chandna/Lattora/releases/download/v'+manifest['version']+'/'+archive.name
            curl.write_text('#!/bin/sh\nfound=false\nfor arg; do [ "$arg" != '+shlex.quote(expected)+' ] || found=true; done\n'+
                            '[ "$found" = true ] || exit 99\nwhile [ "$#" -gt 0 ]; do\n'+
                            '  if [ "$1" = -o ]; then exec '+shlex.quote(shutil.which('cp'))+' '+shlex.quote(str(archive))+' "$2"; fi\n'+
                            '  shift\ndone\nexit 98\n'); curl.chmod(0o755)
            run(['/bin/bash',installer],env,cwd,logs/'install.log')
            check_skills(home,staged)
            require('lattora agent remove' in (logs/'install.log').read_text(),'The installer does not say how to remove the skill')
            run(['/bin/bash',installer,'--no-agent-skill'],env,cwd,logs/'install-without-skill.log')
            check_skills(home,None)
            # Experiments have no network tool on their PATH after bootstrap.
            curl.unlink()
            command=home/'.local/bin/lattora'; current=home/'.local/share/lattora/current'
            require(command.is_file() and current.is_symlink() and current.exists(),
                    'Bootstrap returned success without activating an installation')
            root=current.resolve(strict=True)
            require(root.parent==(home/'.local/share/lattora/versions').resolve(strict=True)
                    and root.name==manifest['version'], 'Bootstrap did not activate the versioned release')
            require(verify_distribution(root)==manifest, 'Bootstrap installed a different distribution')
            python=root/'runtime/python/bin/python3'
            run([staged/'bin/lattora','_install'],env,cwd,logs/'rerun.log')
            require(bash_config(home).read_text().count('# >>> lattora PATH >>>')==1,'PATH was appended twice')
            check_skills(home,None)
            run([command,'agent','install'],env,cwd,logs/'agent-install.log'); check_skills(home,root)
            skills(home)[0].write_text('changed by the user')
            run([command,'agent','remove'],env,cwd,logs/'agent-remove.log')
            require(skills(home)[0].read_text()=='changed by the user' and not skills(home)[1].exists(),'Wrong removal of the skill')
            skills(home)[0].unlink(); run([command,'results'],env,cwd,logs/'results.log'); check_skills(home,None)
            run([command,'agent','install'],env,cwd,logs/'agent-install-again.log'); check_skills(home,root)
            # A version before the skill activates this one and starts nothing afterwards.
            for path in skills(home): shutil.rmtree(path.parent)
            state,=home.rglob('agent-skills.json'); state.unlink()
            run([python,'-B','-c','import sys; sys.path.insert(0,sys.argv[1]); import lattora_install; lattora_install.install_staged(sys.argv[2],modify_path=False)',
                 root/'scripts',staged],env,cwd,logs/'old-updater.log')
            check_skills(home,None); run([command,'agent'],env,cwd,logs/'agent-after-old-updater.log'); check_skills(home,root)
            evidence['checks'].append('skill for AI agents: automatic, opt-out, install, remove, a changed file and an update by an older version')
            evidence['checks'].append('checksum bootstrap, fresh installation, spaced paths, PATH setup and rerun')
            for arguments in (['--version'],['doctor'],['run','--help'],['completion','bash'],['completion','zsh'],['completion','fish']):
                run([command,*arguments],env,cwd,logs/(arguments[0].replace('-','')+'-'+arguments[-1]+'.log'))
            data=home/('Library/Application Support/lattora' if sys.platform=='darwin' else '.local/share/lattora')
            library=data/'results'
            (cwd/'seed overlay.properties').write_text('master.seed=123456\nlog.level=INFO\n')
            for profile in ('smoke','explore','research','stress'):
                arguments=['run','--profile',profile,'--plain','--workers','2']
                parent=library
                if profile=='smoke': arguments+=['--config','seed overlay.properties']
                if profile=='explore': arguments+=['--output-dir','explicit relative results']; parent=cwd/'explicit relative results'
                if profile=='stress': arguments+=['--vms','100','--hosts','20','--population','10','--iterations','4','--replications','1','--time-limit','5m']
                run([command,*arguments],env,cwd,logs/(profile+'.log'))
                outputs=list(parent.glob(profile+'-*')); require(len(outputs)==1,'Missing retained '+profile)
                metadata=load_json(outputs[0]/'runner.json')
                require(metadata['status']=='complete' and metadata['validation']=='PASS','Profile did not validate: '+profile)
                require(metadata['tests']=='NOT_RUN' and metadata['build']=='RELEASE_VERIFIED','Local tests were misrepresented')
                if profile=='stress': require(metadata['production']['sampled_peak_rss_bytes']>0,'No native RSS samples')
                run([command,'validate',outputs[0],'--plain'],env,cwd,logs/(profile+'-independent.log'))
                evidence['checks'].append(profile+' offline execution and independent validation')
            agent_session(command,env,cwd,logs)
            evidence['checks'].append('JSON output of a whole agent session, a run in the background, and a killed runner')
            evidence['checks'].append('small tuning run: plan, answer in words, validation, repeated searches, report, and a changed answer refused')
            evidence['checks'].append('CPU overcommit: known energy, repeated searches and a proven optimum; an overloaded host in the placement of the user')
            # A small dynamic run on a supplied trace; its path is relative to the configuration, not to the caller.
            workload=cwd/'dynamic workload'; workload.mkdir()
            (workload/'vms.csv').write_text('vm_id,arrival_ms,run_ms,pes,mips_per_pe,ram_mib,bw_mbps,storage_mib\n'
                '0,0,40000,3,1000,1024,100,1000\n1,0,200000,1,1000,2048,100,1000\n2,0,200000,2,1000,4096,100,1000\n')
            (workload/'dynamic.json').write_text(json.dumps({
                'config_version':1,'name':'acceptance','master_seed':1,'replications':1,'horizon_ms':220000,'unused_hosts':'off',
                'arrival_rule':'FirstFit','max_wait_ms':60000,'replanners':['None','Drain'],'replan_every_ms':60000,
                'max_moves_per_round':10,'move_price_j_per_gib':0,'trace':{'file':'vms.csv'},
                'hosts':[{'count':2,'pes':4,'mips_per_pe':1000,'ram_mib':8192,'bw_mbps':1000,'storage_mib':10000,'idle_w':100,
                          'max_w':200,'migration_mib_per_s':128,'boot_ms':0,'boot_w':0}]}))
            run([command,'run','--profile','dynamic','--config','dynamic workload/dynamic.json','--plain'],env,cwd,logs/'dynamic.log')
            outputs=list(library.glob('dynamic-*')); require(len(outputs)==1,'Missing retained dynamic')
            metadata=load_json(outputs[0]/'runner.json')
            require(metadata['status']=='complete' and metadata['validation']=='PASS','Dynamic run did not validate')
            # The energies are worked out by hand in docs/dynamic-model.md, case 3.
            require([row['energy_mj'] for row in metadata['results']['totals']]==[58000000,45840000],'Wrong dynamic energy')
            run([command,'validate',outputs[0],'--plain'],env,cwd,logs/'dynamic-independent.log')
            evidence['checks'].append('dynamic offline execution on a supplied trace and independent validation')
            # The search planners, with the savings that the guide shows. HO may differ in the last bit between platforms, so
            # HO and RuleStartHO are only compared on the platform of the guide's numbers.
            run([command,'run','--profile','dynamic','--preset','day-planners','--output-dir','planners','--plain'],env,cwd,logs/'dynamic-planners.log')
            outputs=list((cwd/'planners').glob('dynamic-*')); require(len(outputs)==1,'Missing retained planner comparison')
            metadata=load_json(outputs[0]/'runner.json')
            require(metadata['status']=='complete' and metadata['validation']=='PASS','Planner comparison did not validate')
            energy={row['replanner']:row['energy_mj'] for row in metadata['results']['totals']}
            guide=(Path(__file__).resolve().parents[1]/'EXPERIMENTS.md').read_text(encoding='utf-8')
            shown=next(line for line in guide.splitlines() if line.startswith('| `day-planners`'))
            exact=('Drain','GA','RandomSearch')+(('HO','RuleStartHO') if target_platform()=='linux-x86_64' else ())
            for name in exact:
                saving=100*(energy['None']-energy[name])/energy['None']
                require(f'`{name}` ' in shown and f'{saving:.2f} %' in shown.split(f'`{name}` ')[1][:12],f'The guide shows another saving for {name}: {saving:.2f} %')
            evidence['checks'].append('dynamic comparison of all planners, with the savings shown in the guide')
            recorded_session(command,env,cwd,logs,guide)
            evidence['checks'].append('two weeks with real VMs: the numbers of the guide, and the calculated energy against a second run with all servers on')
            run([command,'report',outputs[0],'--output','planner report'],env,cwd,logs/'report.log')
            made=load_json(cwd/'planner report'/'manifest.json')
            require(made['kind']=='dynamic' and all(sha256(cwd/'planner report'/name)==value for name,value in made['outputs'].items()),'Wrong report files')
            evidence['checks'].append('analysis report of a finished run')
            if os.geteuid()!=0:
                sandbox(command,env,home,logs,cwd/'sandbox')
                evidence['checks'].append('read-only HOME: help, doctor, dry run, clear refusal, run, validate, compare and report')
            # Execute the same helper with bundled Python, importing installed modules.
            prefix=[python,'-B','-c','import runpy,sys; sys.path.insert(0,sys.argv[1]); sys.argv=sys.argv[2:]; runpy.run_path(sys.argv[0],run_name="__main__")',root/'scripts',Path(__file__).resolve()]
            run([*prefix,'--child','ui','--root',root],env,cwd,logs/'tui.log',timeout=300)
            evidence['checks'].append('installed TUI, resize, real worker, cancellation and cleanup')
            config=home/('Library/Application Support/lattora/settings.json' if sys.platform=='darwin' else '.config/lattora/settings.json')
            config.parent.mkdir(parents=True,exist_ok=True); config.write_text('{"theme":"paper"}\n')
            run([*prefix,'--child','management','--root',root,'--workspace',work],env,cwd,logs/'management.log',timeout=600)
            require(config.read_text()=='{"theme":"paper"}\n','Update changed settings')
            require(library.exists(),'Update removed results')
            run([command,'uninstall','--yes'],env,cwd,logs/'uninstall.log')
            require(config.exists() and library.exists() and not command.exists(),'Uninstall did not preserve user data')
            check_skills(home,None)
            evidence['checks'].append('update fixtures, pinned install, rollback, concurrency, interruption, damaged manifest/JAR, provenance mismatch, data preservation')
        evidence['status']='PASS'
    except BaseException as error:
        evidence.update(status='FAIL',error=str(error)); raise
    finally: report.write_text(json.dumps(evidence,indent=2)+'\n')
    print('PASS: '+str(archive)+'; report: '+str(report))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive',type=Path); parser.add_argument('--report',type=Path)
    parser.add_argument('--child',choices=('ui','management')); parser.add_argument('--root',type=Path); parser.add_argument('--workspace',type=Path)
    args=parser.parse_args()
    if args.child=='ui': asyncio.run(ui(args.root))
    elif args.child=='management': management(args.root,args.workspace)
    elif args.archive and args.report: accept(args.archive,args.report)
    else: parser.error('--archive and --report are required')


if __name__=='__main__': main()
