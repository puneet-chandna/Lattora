import errno
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import lattora
import lattora_context
import release_version
from test_apart import setUpModule


class CliTests(unittest.TestCase):
    def test_run_and_validate_forward_existing_parser_contract(self):
        with patch('lattora.cloudsim.main',return_value=0) as run:
            self.assertEqual(lattora.main(['run','--profile','smoke','--plain']),0)
            self.assertEqual(run.call_args.args[0],['--profile','smoke','--plain'])
        with patch('lattora.cloudsim.main',return_value=0) as run:
            self.assertEqual(lattora.main(['validate','./results']),0)
            self.assertEqual(run.call_args.args[0],['--validate','./results'])

    def test_version_is_derived_from_project(self):
        output = io.StringIO()
        with redirect_stdout(output): self.assertEqual(lattora.main(['--version']),0)
        self.assertEqual(output.getvalue().strip(),'Lattora '+release_version.check(release_version.ROOT))

    def test_completion_scripts_cover_management_and_profiles(self):
        for shell in ('bash','zsh','fish'):
            output = io.StringIO()
            with redirect_stdout(output): self.assertEqual(lattora.main(['completion',shell]),0)
            self.assertIn('update',output.getvalue()); self.assertIn('research',output.getvalue()); self.assertIn('inventory',output.getvalue()); self.assertIn('dynamic',output.getvalue())
            for word in ('config','schema','new','--set','--host','--vm','--trace','--replace'): self.assertRegex(output.getvalue(),r'(?m)(^|[\s"(])'+word+r'([\s")]|$)')

    def test_launch_does_not_check_network(self):
        with patch('lattora.cloudsim.main',return_value=0), patch('lattora.install.discover_release',side_effect=AssertionError('unexpected network')):
            self.assertEqual(lattora.main([]),0)


class InstalledTests(unittest.TestCase):
    """A small fake installation. Its Java and its validators must only start after the whole application was hashed."""
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        base=Path(self.temp.name).resolve(); self.home=base/'home'; self.home.mkdir()
        self.root=base/'app'; (self.root/'src/main/resources').mkdir(parents=True)
        (self.root/'src/main/resources/protocol.properties').write_text('master.seed=123456\n')
        self.payload=self.root/'payload'; self.payload.write_text('original')
        files={path.relative_to(self.root).as_posix():{'sha256':lattora_context.sha256(path),'size':path.stat().st_size}
               for path in self.root.rglob('*') if path.is_file()}
        (self.root/'distribution.json').write_text(json.dumps({
            'schema':1,'product':'lattora','version':'2.1.0','platform':lattora_context.target_platform(),'source_revision':'a'*40,
            'source_dirty':False,'verification':{'java':'PASS','python':'PASS'},'files':files}))
        self.work=base/'work folder'; self.work.mkdir()
        self.addCleanup(os.chdir,os.getcwd()); os.chdir(self.work)
        context=lattora_context.ExecutionContext(self.root,bundled=True,env={'HOME':str(self.home)})
        for change in (patch('lattora_context.get_context',return_value=context),
                       patch('lattora_context.verify_distribution',wraps=lattora_context.verify_distribution)):
            started=change.start(); self.addCleanup(change.stop)
        self.hashed=started

    def call(self,*arguments):
        output,errors=io.StringIO(),io.StringIO()
        with redirect_stdout(output),redirect_stderr(errors):
            try: code=lattora.main(list(arguments))
            except SystemExit as stop: code=stop.code
        return code,output.getvalue(),errors.getvalue()

    def test_every_command_has_help_without_hashing_or_starting_anything(self):
        with patch('subprocess.Popen',side_effect=AssertionError('unexpected process')):
            for command in lattora.COMMANDS.split():
                for flag in ('--help','-h'):
                    with self.subTest(command=command,flag=flag):
                        code,output,errors=self.call(command,flag)
                        self.assertEqual((code,errors),(0,'')); self.assertIn('usage: ',output)
        self.assertIn('--replay',self.call('validate','--help')[1])
        self.hashed.assert_not_called()

    def test_a_full_disk_is_named_and_validate_says_that_nothing_was_checked(self):
        for command,unchecked in (('validate',True),('run',False)):
            with self.subTest(command=command), patch('lattora.cloudsim.main',side_effect=OSError(errno.ENOSPC,'No space left on device')):
                code,_,errors=self.call(command,*(['x'] if unchecked else ['--profile','smoke','--plain']))
                self.assertEqual((code,'DISK_LOW: the disk is full' in errors,'the result is not checked' in errors),(1,True,unchecked),errors)
        with patch('lattora.cloudsim.main',side_effect=OSError(errno.EIO,'broken')): self.assertNotIn('DISK_LOW',self.call('validate','x')[2])

    def test_report_and_validate_know_the_names_of_runs(self):
        library=lattora_context.get_context().results; other=self.work/'other'
        for folder,started in ((library/'scenario-1-old','2026-01-01'),(library/'scenario-2-new','2026-01-02'),(other/'scenario-3-other','2026-01-03')):
            folder.mkdir(parents=True)
            (folder/'runner.json').write_text(json.dumps({'output_directory':str(folder),'profile':'scenario','status':'complete','started_at':started+'T00:00:00+00:00'}))
        (self.work/'old').mkdir()
        for given,expected in (('latest',library/'scenario-2-new'),('new',library/'scenario-2-new'),('scenario-1-old',library/'scenario-1-old'),
                               ('old',Path('old')),('nope',Path('nope'))):
            with self.subTest(given=given):
                with patch('run_report.make',return_value=self.work) as made:
                    self.assertEqual(self.call('report','--output','x',given)[0],0)
                self.assertEqual(made.call_args.args[0].directory.resolve(),expected.resolve())
                with patch('lattora.cloudsim.main',return_value=0) as main: self.call('validate',given,'--plain')
                self.assertEqual(Path(main.call_args.args[0][1]).resolve(),expected.resolve())
        with patch('lattora.cloudsim.main',return_value=0) as main: self.call('validate','latest','--output-dir','other')
        self.assertEqual(main.call_args.args[0],['--validate',str(other/'scenario-3-other'),'--output-dir','other'])
        # As with --json, the folder of the command comes before one that is here.
        (self.work/'latest').mkdir()
        for more,expected in ((['--output-dir','other'],str(other/'scenario-3-other')),(['--output-dir','new place'],'latest'),([],'latest')):
            with patch('lattora.cloudsim.main',return_value=0) as main: self.call('validate','latest',*more)
            self.assertEqual(main.call_args.args[0],['--validate',expected,*more])

    def test_planning_commands_do_not_hash(self):
        for arguments in (['run','--profile','smoke'],['run','--profile','stress','--preset','micro'],
                          ['run','--profile','scenario','--preset','resource-pressure'],['run','--profile','dynamic','--preset','day-hosts-off']):
            self.assertEqual(self.call(*arguments,'--dry-run')[0],0)
        (self.work/'vms.csv').write_text('pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,length_seconds\n1,1000,1024,100,1000,10\n')
        (self.work/'hosts.csv').write_text('pes,mips_per_pe,ram_mib,bw_mbps,storage_mib,idle_w,max_w\n4,1000,8192,1000,10000,100,200\n')
        code,_,errors=self.call('inventory','--vms','vms.csv','--hosts','hosts.csv','--output','scenario.json')
        self.assertEqual((code,errors),(0,'')); self.assertEqual(self.call('completion','bash')[0],0)
        self.hashed.assert_not_called()

    def test_damaged_application_starts_neither_java_nor_a_validator(self):
        targets=[(self.work/'run','scenario')]
        with patch('subprocess.Popen',side_effect=AssertionError('unexpected process')), \
             patch('cloudsim_runtime.mac_command',side_effect=ValueError('no probe')), \
             patch('run_validation.validate_existing',side_effect=AssertionError('validator')), \
             patch('run_validation.validation_targets',return_value=targets), \
             patch('run_report.locate',return_value=(self.work/'run','scenario',self.work/'run')), \
             patch('scenario_validator.validate',side_effect=AssertionError('validator')):
            for damage,message in ((lambda:self.payload.write_text('modified'),'Distribution integrity failed: payload'),
                                   ((self.root/'distribution.json').unlink,'Cannot read manifest')):
                damage()
                for arguments in (['run','--profile','smoke'],['run','--profile','stress','--preset','micro'],
                                  ['run','--profile','scenario','--preset','resource-pressure'],['run','--profile','dynamic','--preset','day-hosts-off'],
                                  ['validate','run'],['doctor'],['compare','run'],['report','run']):
                    with self.subTest(message=message,arguments=arguments):
                        code,output,errors=self.call(*arguments)
                        self.assertEqual(code,1); self.assertIn(message,output+errors)

    def test_validation_hashes_once(self):
        result={'scope':'campaign','artifact_binding':'verified','limitations':'none'}
        with patch('run_validation.validate_existing',side_effect=lambda *arguments:(self.hashed.assert_called_once(),result)[1]):
            self.assertEqual(self.call('validate','run')[0],0)
        self.hashed.assert_called_once()

    @unittest.skipIf(os.geteuid()==0,'root ignores permissions')
    def test_read_only_results_folder_stops_with_the_command_to_use(self):
        self.home.chmod(0o555); self.addCleanup(self.home.chmod,0o755)
        targets=[(self.work/'my run','scenario')]
        fix=' --output-dir ./lattora-results'
        with patch('run_validation.validation_targets',return_value=targets):
            for arguments,expected in ((['run','--profile','smoke','--config','my seed.properties'],"lattora run --profile smoke --config 'my seed.properties'"+fix),
                                       (['run','--output-dir',str(self.home/'a b'),'--profile','smoke'],'lattora run --profile smoke'+fix),
                                       (['run','--profile','stress','--output-dir='+str(self.home),'--plain'],'lattora run --profile stress --plain'+fix),
                                       (['validate',"it's here"],"lattora validate 'it'\"'\"'s here'"+fix),
                                       (['compare','my run'],"lattora compare 'my run'"+fix)):
                (self.work/'my seed.properties').write_text('master.seed=1\n')
                with self.subTest(arguments=arguments):
                    code,output,errors=self.call(*arguments)
                    self.assertEqual((code,output),(1,'')); message,use=errors.splitlines()
                    self.assertIn('Results cannot be written to '+str(self.home),message); self.assertEqual(use,'Use: '+expected)
            # The option goes before the --, and never into the run that is read.
            self.assertIn("Use: lattora compare --output-dir ./lattora-results -- 'my run'\n",self.call('compare','--output-dir='+str(self.home),'--','my run')[2])
            for action in ('compare','validate'):
                self.assertIn('Run the command in a folder that can be written and is outside the experiment.\n',self.call(action,'.')[2])
        with patch('run_report.locate',return_value=(self.home/'run','scenario',self.home/'run')):
            self.assertIn('Use: lattora report x --output ./run-report\n',self.call('report','x')[2])
            # An older report in this folder was not meant by --overwrite.
            (self.work/'run-report').mkdir()
            self.assertIn('--output ./run-report-2\n',self.call('report','x','--overwrite')[2])
        self.hashed.assert_not_called()
        self.assertEqual({path.name for path in self.work.iterdir()},{'my seed.properties','run-report'})

    @unittest.skipIf(os.geteuid()==0,'root ignores permissions')
    def test_read_only_current_folder_does_not_suggest_the_same_command_again(self):
        self.work.chmod(0o555); self.addCleanup(self.work.chmod,0o755)
        errors=self.call('run','--profile','smoke','--output-dir','./lattora-results')[2]
        self.assertIn('Run the command in a folder that can be written.',errors); self.assertNotIn('Use:',errors)

    @unittest.skipIf(os.geteuid()==0,'root ignores permissions')
    def test_doctor_works_without_a_results_folder(self):
        self.home.chmod(0o555); self.addCleanup(self.home.chmod,0o755)
        with patch('lattora.health'),patch('cloudsim.shared.check_environment',return_value=(Path('/java'),4*1024**3)):
            code,output,_=self.call('doctor')
        self.assertEqual(code,0); self.assertIn('PASS: Java 21',output); self.assertIn('--output-dir ./lattora-results',output)
        with patch('lattora.health'),patch('cloudsim.shared.tempfile.gettempdir',side_effect=FileNotFoundError):
            code,output,_=self.call('doctor')
        self.assertEqual(code,1); self.assertIn('set TMPDIR',output)

    @unittest.skipIf(os.geteuid()==0,'root ignores permissions')
    def test_dry_run_warns_about_a_read_only_results_folder(self):
        arguments=('run','--profile','scenario','--preset','resource-pressure','--dry-run')
        self.assertNotIn('Results cannot be written',self.call(*arguments)[1])
        self.home.chmod(0o555); self.addCleanup(self.home.chmod,0o755)
        code,output,_=self.call(*arguments)
        self.assertEqual(code,0); self.assertIn('Results cannot be written',' '.join(json.loads(output)['warnings']))
        self.assertNotIn('Retained logs',output)
