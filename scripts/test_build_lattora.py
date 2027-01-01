from email.message import Message
import hashlib
import io
from pathlib import Path
import tempfile
import os
import pty
import re
import shlex
import subprocess
import sys
import tarfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import build_lattora as builder


class PackagingTests(unittest.TestCase):
    def test_runtime_lock_covers_exact_targets_and_pins(self):
        lock = builder.runtime_lock()
        self.assertEqual(set(lock['targets']),{'linux-x86_64','linux-arm64','macos-arm64'})
        for target, record in lock['targets'].items():
            for runtime in ('python','java','python_licenses'):
                self.assertRegex(record[runtime]['sha256'],r'^[a-f0-9]{64}$')
        self.assertEqual(lock['python_version'],'3.14.8')

    def test_package_requires_complete_verified_build_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(ValueError,'verification'):
                builder.validate_receipt(Path(temporary),{'tests':'NOT_RUN'})

    def test_bootstrap_embeds_pinned_assets_and_rejects_unknown_platforms(self):
        assets={'linux-x86_64':{'name':'lattora-2.1.0-linux-x86_64.tar.gz','sha256':'a'*64,'size':123}}
        script=builder.installer_script('2.1.0',assets)
        self.assertIn('a'*64,script)
        self.assertIn("repository='puneet-chandna/Lattora'",script)
        self.assertIn('--no-modify-path',script)
        self.assertIn('Unsupported',script)
        self.assertNotIn('sudo',script)
        # The picture is part of the script: every placeholder is filled, and Bash can read the whole.
        self.assertIn('function hang(',script); self.assertNotRegex(script,'@[A-Z_]+@')
        subprocess.run(['/bin/bash','-n'],input=script,text=True,check=True)
        for system, said in (('MINGW64_NT-10.0-26100','runs in WSL'),('MSYS_NT-10.0-26100','runs in WSL'),('CYGWIN_NT-10.0','runs in WSL'),('FreeBSD','Unsupported platform')):
            # The same answer if an older release is asked for: its installer is not even fetched.
            for asked in ((),('--version','2.0.0')):
                with self.subTest(system=system,asked=asked):
                    computer=f'uname() {{ if [ "$1" = -s ]; then echo {system}; else echo x86_64; fi; }}\ncurl() {{ echo fetched; }}\n'
                    found=subprocess.run(['/bin/bash','-c',computer+script,'install.sh',*asked],capture_output=True,text=True)
                    self.assertEqual((found.returncode,found.stdout),(1,'')); self.assertIn(said,found.stderr)
        with tempfile.TemporaryDirectory() as temporary, patch.object(builder,'ROOT',Path(temporary)):
            packaging=Path(temporary)/'packaging'; packaging.mkdir(); (packaging/'scene.awk').write_text('BEGIN {}\n')
            (packaging/'install.sh.in').write_text('@VERSION@ @SCENE@ @ANOTHER@\n')
            with patch.object(builder,'runtime_lock',return_value={'targets':['linux-x86_64']}), self.assertRaisesRegex(ValueError,'@ANOTHER@'):
                builder.installer_script('2.1.0',assets)

    def test_python_native_notices_include_metadata_and_reject_missing_inventory(self):
        import io
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); archive = root/'runtime.tar.gz'
            with tarfile.open(archive,'w:gz') as stream:
                for name, data in [('python/PYTHON.json',b'{"python_version":"3.14.8"}'),
                                   ('python/licenses/LICENSE.bdb.txt',b'native notice'),
                                   ('python/install/bin/python3',b'excluded executable')]:
                    member = tarfile.TarInfo(name); member.size = len(data)
                    stream.addfile(member,io.BytesIO(data))
            builder.python_notices(archive,root/'licenses')
            self.assertEqual({path.name for path in (root/'licenses').iterdir()},
                             {'PYTHON.json','LICENSE.bdb.txt'})
            with tarfile.open(archive,'w:gz'): pass
            with self.assertRaisesRegex(ValueError,'missing'):
                builder.python_notices(archive,root/'empty')

    def test_source_release_retains_exact_sources_and_rejects_corrupt_cache(self):
        import json
        from lattora_context import sha256
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); (root/'packaging').mkdir(); (root/'output').mkdir()
            (root/'SOURCES.md').write_text('source directions')
            cache=root/'.cloudsim/lattora-sources'; cache.mkdir(parents=True)
            source=cache/'dependency.tar.gz-upstream.tar.gz'; source.write_bytes(b'exact upstream source')
            record={'url':'https://example.invalid/source','sha256':sha256(source)}
            (root/'packaging/sources.json').write_text(json.dumps({'dependency.tar.gz':record}))
            def snapshot(command,**kwargs): Path(command[-1]).write_bytes(b'exact Git snapshot')
            with patch.object(builder,'ROOT',root),patch.object(builder,'_git_revision',return_value='a'*40), \
                 patch.object(builder.subprocess,'run',side_effect=snapshot):
                archive=builder.release_sources(root/'output','2.1.0')
                with tarfile.open(archive) as stream:
                    manifest=json.load(stream.extractfile('lattora-2.1.0-sources/sources.json'))
                    self.assertEqual(manifest['source_revision'],'a'*40)
                    self.assertEqual(manifest['files']['upstream/dependency.tar.gz']['sha256'],record['sha256'])
                    self.assertEqual(stream.extractfile('lattora-2.1.0-sources/lattora-source.tar').read(),b'exact Git snapshot')
                source.write_bytes(b'corrupt cache')
                with self.assertRaisesRegex(ValueError,'checksum'):
                    builder.release_sources(root/'output','2.1.0')

    def test_a_busy_download_server_is_asked_again(self):
        refused = lambda code: urllib.error.HTTPError('https://example.org/a',code,'refused',Message(),io.BytesIO())
        record = {'url':'https://example.org/a','sha256':hashlib.sha256(b'archive').hexdigest()}
        def answer(data, length):
            response = io.BytesIO(data); response.headers = {'Content-Length':length} if length else {}
            return response
        for answers, asked in (([refused(429),ConnectionResetError(),answer(b'archive',None)],3), ([refused(404)],1), ([refused(503)]*4,4),
                               ([answer(b'arch','7'),answer(b'',"7"),answer(b'archive','7')],3)):
            with self.subTest(asked=asked), tempfile.TemporaryDirectory() as temporary, patch.object(builder.time,'sleep'), \
                 patch.object(urllib.request,'urlopen',side_effect=answers) as request:
                if asked == 3: self.assertEqual(b'archive',builder.cached_runtime(Path(temporary),'any','python',record).read_bytes())
                else:
                    with self.assertRaises(urllib.error.HTTPError): builder.cached_runtime(Path(temporary),'any','python',record)
                self.assertEqual(asked,request.call_count)
                for error in answers: self.assertTrue(not isinstance(error,urllib.error.HTTPError) or error.fp.closed)

    def test_inventory_rejects_external_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); (root/'escape').symlink_to('/etc/passwd')
            with self.assertRaisesRegex(ValueError,'escape'):
                builder.inventory(root)

    def test_release_assembly_rejects_reports_from_another_revision(self):
        from lattora_context import sha256
        import json
        with tempfile.TemporaryDirectory() as temporary:
            output=Path(temporary); version=builder.ExecutionContext(builder.ROOT).version
            for target in builder.runtime_lock()['targets']:
                archive=output/f'lattora-{version}-{target}.tar.gz'; archive.write_bytes(b'fixture')
                asset={'name':archive.name,'sha256':sha256(archive),'size':7,'diagnostic':False}
                (output/(target+'.json')).write_text(json.dumps(asset))
                report={'status':'PASS','platform':target,'version':version,'archive':archive.name,
                        'sha256':asset['sha256'],'source_revision':'b'*40}
                (output/('acceptance-'+target+'.json')).write_text(json.dumps(report))
            with patch.object(builder,'_git_revision',return_value='a'*40):
                with self.assertRaisesRegex(ValueError,'revision'):
                    builder.release_metadata(output)
            self.assertFalse((output/'release.json').exists())

    def test_assembly_rejects_engine_changed_during_copy(self):
        import json,shutil,zipfile
        from lattora_context import sha256
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)/'source'; root.mkdir()
            (root/'scripts').mkdir(); (root/'packaging').mkdir()
            resource=root/'src/main/resources/protocol.properties'; resource.parent.mkdir(parents=True); resource.write_text('frozen')
            notices=resource.parent/'META-INF/third-party'; notices.mkdir(parents=True)
            (notices/'DEPENDENCIES.txt').write_text('notices'); (root/'LICENSE').write_text('license')
            (root/'scripts/requirements-tui.txt').write_text('textual==8.2.8')
            (root/'packaging/requirements-ui.lock').write_text('locked')
            (root/'pom.xml').write_text('<project xmlns="http://maven.apache.org/POM/4.0.0"><version>2.1.0</version></project>')
            jar=root/'tested.jar'
            with zipfile.ZipFile(jar,'w') as archive: archive.writestr('protocol.properties',b'frozen')
            receipt=root/'receipt.json'; receipt.write_text(json.dumps({'artifact':{'sha256':sha256(jar)},'inputs':{'source_dirty':False,'files':[]}}))
            def unpack(archive,destination,kind): destination.mkdir(parents=True)
            copy=shutil.copyfile
            def changed_copy(source,destination,**kwargs):
                copy(source,destination,**kwargs)
                if Path(source)==jar: Path(destination).write_bytes(b'untested engine')
            lock=builder.runtime_lock()
            with patch.object(builder,'ROOT',root),patch.object(builder,'runtime_lock',return_value=lock), \
                 patch.object(builder,'validate_receipt',return_value=(jar,'a'*40,False)), \
                 patch.object(builder,'cached_runtime',return_value=jar),patch.object(builder,'unpack_runtime',side_effect=unpack), \
                 patch.object(builder.subprocess,'run'),patch.object(builder.shutil,'copyfile',side_effect=changed_copy):
                with self.assertRaisesRegex(ValueError,'engine.*hash'):
                    builder.assemble('linux-x86_64',receipt,Path(temporary)/'output',Path(temporary)/'cache')


    def test_bundle_ships_everything_the_commands_need(self):
        import json, sys, zipfile
        from lattora_context import sha256, target_platform
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary); root=builder.ROOT; jar=base/'tested.jar'
            with zipfile.ZipFile(jar,'w') as archive: archive.write(root/'src/main/resources/protocol.properties','protocol.properties')
            files=[{'path':path.relative_to(root).as_posix(),'sha256':sha256(path)} for path in (root/'scripts').iterdir() if path.suffix in ('.py','.md','.csv','.json')]
            receipt=base/'receipt.json'
            receipt.write_text(json.dumps({'artifact':{'sha256':sha256(jar)},'inputs':{'source_dirty':False,'files':files}}))
            def unpack(archive,destination,kind): destination.mkdir(parents=True)
            with patch.object(builder,'validate_receipt',return_value=(jar,'a'*40,False)), \
                 patch.object(builder,'cached_runtime',return_value=jar),patch.object(builder,'unpack_runtime',side_effect=unpack), \
                 patch.object(builder,'python_notices'),patch.object(builder.subprocess,'run'):
                archive=builder.assemble(target_platform(),receipt,base/'output',base/'cache')
            with tarfile.open(archive) as stream: stream.extractall(base/'installed',filter='data')
            bundle,=(base/'installed').iterdir()
            env={**os.environ,'LATTORA_BUNDLED':'1','HOME':str(base),'PYTHONPATH':''}
            for command,expected in ((['lattora.py','run','--profile','dynamic','--preset','slow-moves','--dry-run'],'"planning_rounds"'),
                                     (['lattora.py','agent'],'# Lattora for AI agents'),(['lattora.py','presets','--json'],'"day-hosts-off"'),
                                     (['lattora.py','run','--profile','dynamic','--preset','recorded-cloud','--dry-run'],'"vms": 8853'),
                                     (['dynamic_validator.py','--help'],'RUN_DIRECTORY')):
                result=subprocess.run([sys.executable,'-B',str(bundle/'scripts'/command[0]),*command[1:]],cwd=base,env=env,capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertIn(expected,result.stdout)

    def test_the_package_brings_its_python_compiled(self):
        with tempfile.TemporaryDirectory() as folder:
            bundle = Path(folder)/'app'; scripts = bundle/'scripts'
            for name in ('runtime/python/bin','scripts/textual','scripts/rich'): (bundle/name).mkdir(parents=True)
            (bundle/'runtime/python/bin/python3').symlink_to(sys.executable)
            for name in ('textual/__init__','textual/late','rich/__init__'): (scripts/(name+'.py')).write_text('')
            (scripts/'first.py').write_text('import textual, rich\n')
            builder.compile_python(bundle)
            made = {path.name.split('.')[0]+'@'+path.parent.parent.name for path in scripts.rglob('*.pyc')}
            self.assertEqual(made,{'first@scripts','__init__@textual','late@textual','__init__@rich'})
            data = next((scripts/'__pycache__').glob('first.*')).read_bytes()
            self.assertEqual(int.from_bytes(data[4:8],'little'),1)        # Valid for every time stamp: an archive can change them.
            self.assertNotIn(folder.encode(),data)


class WorkflowTests(unittest.TestCase):
    def test_packages_are_built_when_a_part_of_the_installer_changes(self):
        workflow=(builder.ROOT/'.github/workflows/lattora-packages.yml').read_text()
        names=['lattora_install']
        for name in names:          # Also what an imported module imports, in a function too.
            source=(builder.ROOT/f'scripts/{name}.py').read_text()
            names+=[found for found in dict.fromkeys(re.findall(r'(?m)^ *(?:import|from) (lattora_\w+)',source)) if found not in names]
        self.assertIn('lattora_scene',names)
        for name in names: self.assertEqual(workflow.count(f'scripts/{name}.py'),2,name)


class BootstrapArgumentsTests(unittest.TestCase):
    def check_arguments(self, *, requested=False, terminal=False):
        from lattora_context import sha256, target_platform
        for no_path in (False, True):
            with self.subTest(requested=requested, no_path=no_path), tempfile.TemporaryDirectory(prefix='bootstrap arguments ') as temporary:
                root=Path(temporary).resolve(); home=root/'fresh home'; home.mkdir()
                tools=root/'tools'; tools.mkdir()
                target=target_platform(); name='lattora-2.1.0-'+target
                bundle=root/name; (bundle/'bin').mkdir(parents=True)
                launcher=bundle/'bin/lattora'
                launcher.write_text('#!/bin/sh\n[ "$1" = _install ] || exit 99\nshift\nprintf "%s\\n" "$#" "$@" > "$HOME/arguments"\n')
                launcher.chmod(0o755)
                archive=root/(name+'.tar.gz')
                with tarfile.open(archive,'w:gz') as stream: stream.add(bundle,arcname=name)
                forwarded=root/'forwarded.sh'
                forwarded.write_text('#!/bin/bash\nset -eu\nprintf "%s\\n" "$#" "$@" > "$HOME/arguments"\n')
                curl=tools/'curl'
                curl.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$HOME/curl"\nfor arg; do\n'+
                    '  case "$arg" in */v2.1.1/install.sh) exec /bin/cat '+shlex.quote(str(forwarded))+' ;; esac\n'+
                    'done\nwhile [ "$#" -gt 0 ]; do\n'+
                    '  if [ "$1" = -o ]; then exec /bin/cp '+shlex.quote(str(archive))+' "$2"; fi\n'+
                    '  shift\ndone\nexit 98\n')
                curl.chmod(0o755)
                installer=root/'install.sh'
                installer.write_text(builder.installer_script('2.1.0',{target:{'name':archive.name,'sha256':sha256(archive),'size':archive.stat().st_size}}))
                flags=(['--version','2.1.1'] if requested else [])+(['--no-modify-path'] if no_path else [])
                shell=os.environ.get('LATTORA_TEST_BASH','/bin/bash')
                env={**os.environ,'HOME':str(home),'PATH':str(tools)+':/usr/bin:/bin:/usr/sbin:/sbin','TERM':'xterm'}
                if terminal:
                    master,slave=pty.openpty()
                    result=subprocess.run([shell,installer,*flags],env=env,stdout=subprocess.PIPE,stderr=slave)
                    said=os.read(master,65536).decode(); os.close(slave); os.close(master)
                    self.assertEqual(result.returncode,0,said)
                    self.assertEqual(said.splitlines(),[f'Downloading Lattora 2.1.0 for {target}, 0 MB','Checking and unpacking the download'])
                else:
                    result=subprocess.run([shell,installer,*flags],env=env,capture_output=True,text=True)
                    self.assertEqual((result.returncode,result.stderr),(0,''))
                self.assertEqual('--progress-bar' in (home/'curl').read_text().splitlines(),terminal)
                self.assertTrue((home/'arguments').exists(), 'Bootstrap returned success without invoking installation')
                self.assertEqual((home/'arguments').read_text(), '1\n--no-modify-path\n' if no_path else '0\n')

    def test_native_bash_bootstrap_forwards_zero_or_one_options(self):
        self.check_arguments()

    def test_a_person_sees_the_steps_and_a_progress_bar(self):
        self.check_arguments(terminal=True)

    def test_native_bash_pinned_version_forwarding_preserves_options(self):
        self.check_arguments(requested=True)
