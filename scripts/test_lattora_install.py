import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import subprocess
import unittest
from unittest.mock import patch

import lattora_context
import lattora_install as install


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)/'user space'; self.home.mkdir()
        self.env = {'HOME':str(self.home),'SHELL':'/bin/bash','PATH':'/usr/bin:/bin'}
        self.base = self.home/'.local/share/lattora'

    def bundle(self, version):
        root = Path(self.temp.name)/('bundle-'+version); root.mkdir(exist_ok=True)
        (root/'payload').write_text(version)
        manifest = {'schema':1,'product':'lattora','version':version,'platform':lattora_context.target_platform(),
                    'source_revision':'a'*40,'source_dirty':False,'verification':{'java':'PASS','python':'PASS'},
                    'files':{'payload':{'sha256':lattora_context.sha256(root/'payload'),'size':len(version)}}}
        (root/'distribution.json').write_text(json.dumps(manifest))
        return root

    def install(self, version):
        return install.install_staged(self.bundle(version), env=self.env, health=lambda root:None)

    def test_install_rerun_path_and_data_survive_rollback_and_uninstall(self):
        self.install('2.1.0')
        results = self.base/'results'; results.mkdir(); (results/'evidence').write_text('keep')
        config = self.home/'.config/lattora/settings.json'; config.parent.mkdir(parents=True); config.write_text('{}')
        self.install('2.1.0')
        self.assertEqual((self.home/('.bash_profile' if os.sys.platform=='darwin' else '.bashrc')).read_text().count('# >>> lattora PATH >>>'),1)
        self.install('2.1.1')
        install.rollback(env=self.env, health=lambda root:None)
        self.assertEqual((self.base/'current').resolve().name,'2.1.0')
        install.uninstall(env=self.env)
        self.assertTrue((results/'evidence').exists()); self.assertTrue(config.exists())
        self.assertFalse((self.home/'.local/bin/lattora').exists())

    def test_unrelated_existing_command_is_preserved(self):
        command = self.home/'.local/bin/lattora'; command.parent.mkdir(parents=True); command.write_text('someone else')
        with self.assertRaisesRegex(ValueError,'unrelated'):
            self.install('2.1.0')
        self.assertEqual(command.read_text(),'someone else')
        self.assertFalse((self.base/'current').exists())

    def test_failed_health_check_does_not_change_active_version(self):
        self.install('2.1.0')
        with self.assertRaisesRegex(ValueError,'broken'):
            install.install_staged(self.bundle('2.1.1'),env=self.env,health=lambda root:(_ for _ in ()).throw(ValueError('broken')))
        self.assertEqual((self.base/'current').resolve().name,'2.1.0')

    def test_active_session_blocks_uninstall(self):
        self.install('2.1.0')
        with install.session_lock(self.base/'versions/2.1.0', env=self.env):
            with self.assertRaisesRegex(ValueError,'running'):
                install.uninstall(env=self.env)
        self.assertTrue((self.base/'current').exists())

    def access(self, folder, file):
        for path in (self.base.parent,self.base,self.base/'sessions',self.base/'versions'):
            if path.exists(): path.chmod(folder)
        for path in (self.base.parent/'.lattora-install.lock',*(self.base/'sessions').glob('*.lock')):
            if path.exists(): path.chmod(file)

    def read_only(self):
        """The installation as a sandbox shows it: everything can be read and nothing can be written."""
        self.addCleanup(self.writable_again); self.access(0o555,0o444)

    def writable_again(self): self.access(0o755,0o644)

    def test_a_full_disk_gives_one_short_reason(self):
        failed=install.shutil.Error([(f'from/{index}',f'to/{index}','[Errno 28] No space left on device') for index in range(5000)])
        with patch.object(install.shutil,'copytree',side_effect=failed), self.assertRaises(ValueError) as caught: self.install('2.1.0')
        self.assertEqual(str(caught.exception),'The application could not be copied: [Errno 28] No space left on device')
        self.assertFalse((self.base/'current').exists())

    def test_install_creates_both_lock_files(self):
        self.install('2.1.0')
        self.assertTrue((self.base.parent/'.lattora-install.lock').is_file())
        self.assertTrue((self.base/'sessions/2.1.0.lock').is_file())

    @unittest.skipIf(os.geteuid()==0,'root ignores permissions')
    def test_read_only_session_starts_and_still_blocks_uninstall(self):
        self.install('2.1.0'); self.read_only()
        with install.session_lock(self.base/'versions/2.1.0',env=self.env):
            self.writable_again()
            with self.assertRaisesRegex(ValueError,'running'): install.uninstall(env=self.env)
        self.assertTrue((self.base/'current').exists())
        install.uninstall(env=self.env)
        self.assertFalse((self.base/'current').exists())

    @unittest.skipIf(os.geteuid()==0,'root ignores permissions')
    def test_read_only_session_waits_for_a_running_installation(self):
        self.install('2.1.0')
        with install.installation_lock(self.env):
            self.read_only()
            with patch.object(install.time,'monotonic',side_effect=[0,200]), self.assertRaisesRegex(ValueError,'busy'):
                with install.session_lock(self.base/'versions/2.1.0',env=self.env): pass

    @unittest.skipIf(os.geteuid()==0,'root ignores permissions')
    def test_read_only_session_without_its_own_lock_still_blocks_uninstall(self):
        self.install('2.1.0'); (self.base/'sessions/2.1.0.lock').unlink(); self.read_only()
        with install.session_lock(self.base/'versions/2.1.0',env=self.env):
            self.writable_again()
            with patch.object(install.time,'monotonic',side_effect=[0,200]), self.assertRaisesRegex(ValueError,'busy'): install.uninstall(env=self.env)
        self.assertTrue((self.base/'current').exists())
        install.uninstall(env=self.env)

    @unittest.skipIf(os.geteuid()==0,'root ignores permissions')
    def test_read_only_session_without_any_lock_is_refused_until_one_is_made(self):
        self.install('2.1.0'); (self.base.parent/'.lattora-install.lock').unlink(); self.read_only()
        with self.assertRaisesRegex(ValueError,'lock is missing.*lattora doctor'):
            with install.session_lock(self.base/'versions/2.1.0',env=self.env): pass
        self.writable_again()
        for access in (self.writable_again,self.read_only):
            access()
            with install.session_lock(self.base/'versions/2.1.0',env=self.env): pass

    @unittest.skipIf(os.geteuid()==0,'root ignores permissions')
    def test_a_read_only_installation_can_be_checked_for_updates(self):
        self.install('2.1.0'); self.read_only()
        with patch.object(install,'discover_release',return_value=({'version':'2.1.1'},{})):
            self.assertEqual(install.update(check=True,env=self.env),'2.1.0')

    @unittest.skipIf(os.geteuid()==0,'root ignores permissions')
    def test_changing_a_read_only_installation_is_refused_clearly(self):
        self.install('2.1.0'); self.install('2.1.1'); self.read_only()
        for change in (lambda:install.update(env=self.env),lambda:install.rollback(env=self.env,health=lambda root:None),
                       lambda:install.uninstall(env=self.env),lambda:self.install('2.1.2')):
            with patch.object(install,'discover_release',side_effect=AssertionError('unexpected network')):
                with self.assertRaisesRegex(ValueError,'cannot be changed from here.*read-only'): change()
        self.assertEqual((self.base/'current').resolve().name,'2.1.1')
        self.assertTrue((self.home/'.local/bin/lattora').exists())

    def test_symlinked_locks_are_refused(self):
        self.install('2.1.0')
        for lock in (self.base.parent/'.lattora-install.lock',self.base/'sessions/2.1.0.lock'):
            lock.unlink(); lock.symlink_to(self.home/'elsewhere')
            with self.assertRaisesRegex(ValueError,'symlink'):
                with install.session_lock(self.base/'versions/2.1.0',env=self.env): pass
            lock.unlink(); lock.touch()

    def test_archive_rejects_traversal_and_escaping_symlinks(self):
        for name, link in (('../escape',None),('package/link','../../escape')):
            with self.subTest(name=name):
                archive = Path(self.temp.name)/'bad.tar.gz'
                with tarfile.open(archive,'w:gz') as stream:
                    item = tarfile.TarInfo(name)
                    if link: item.type=tarfile.SYMTYPE; item.linkname=link
                    stream.addfile(item)
                with self.assertRaises((ValueError,tarfile.FilterError)):
                    install.extract_bundle(archive,Path(self.temp.name)/'extracted')
        self.assertFalse((Path(self.temp.name)/'escape').exists())

    def test_release_discovery_ignores_legacy_and_prereleases(self):
        releases=[{'tag_name':'v1.0.3','assets':[]}, {'tag_name':'v2.1.1','prerelease':True,'assets':[{'name':'release.json'}]},
                  {'tag_name':'v2.1.0','assets':[{'name':'release.json'}]}]
        manifest={'schema':1,'product':'lattora','version':'2.1.0','assets':{lattora_context.target_platform():
                  {'name':'lattora-2.1.0-'+lattora_context.target_platform()+'.tar.gz','sha256':'a'*64,'size':100}}}
        def fetch(url): return manifest if url.endswith('/release.json') else releases
        release, asset = install.discover_release(fetch=fetch)
        self.assertEqual(release['version'],'2.1.0'); self.assertEqual(asset['sha256'],'a'*64)

    def test_download_checksum_failure_preserves_existing_install(self):
        self.install('2.1.0')
        with patch.object(install,'discover_release',return_value=({'version':'2.1.1'}, {'name':'asset','size':3,'sha256':'a'*64})), \
             patch.object(install,'download',side_effect=ValueError('checksum mismatch')):
            with self.assertRaisesRegex(ValueError,'checksum'):
                install.update(env=self.env)
        self.assertEqual((self.base/'current').resolve().name,'2.1.0')

    def inodes(self, version): return [path.stat().st_ino for path in (self.base/'versions'/version).rglob('*')]

    def test_a_first_switch_never_leaves_a_version_without_its_command(self):
        command = self.home/'.local/bin/lattora'; current = self.base/'current'; replace = os.replace
        def interrupted(after):
            def change(source, target):
                if Path(target) != current: return replace(source,target)
                self.assertTrue(command.is_file(),'also if it is killed here')
                if after: replace(source,target)
                raise KeyboardInterrupt
            return patch.object(install.os,'replace',change)
        for after in (False,True):
            with interrupted(after), self.assertRaises(KeyboardInterrupt): self.install('2.1.0')
            self.assertEqual((after,after),(command.exists(),current.exists())); self.assertEqual([],list(self.base.glob('.current-*')))
        # The same when only the command is missing: the old version and its history stay.
        self.install('2.1.1'); command.unlink()
        with interrupted(False), self.assertRaises(KeyboardInterrupt): install.rollback(env=self.env,health=lambda root:None)
        self.assertEqual((False,'2.1.1'),(command.exists(),current.resolve().name))
        self.assertEqual(install.rollback(env=self.env,health=lambda root:None),'2.1.0'); self.assertTrue(command.exists())

    def test_a_command_that_somebody_else_makes_is_kept(self):
        command = self.home/'.local/bin/lattora'; link = os.link
        def other(source, target): command.write_text('theirs'); return link(source,target)
        with patch.object(install.os,'link',other), self.assertRaisesRegex(ValueError,'unrelated'): self.install('2.1.0')
        self.assertEqual(('theirs',False),(command.read_text(),(self.base/'current').exists())); command.unlink()
        # A file system without hard links: the same, and a failed switch takes only its own command away.
        replace = os.replace
        def refused(source, target):
            if Path(target).name == 'current': raise OSError(28,'No space left on device')
            replace(source,target)
        with patch.object(install.os,'link',side_effect=PermissionError(1,'Operation not permitted')):
            with patch.object(install.os,'replace',refused), self.assertRaises(OSError): self.install('2.1.0')
            self.assertFalse(command.exists())
            with patch.object(install.os,'fchmod',side_effect=OSError(28,'No space left on device')), self.assertRaises(OSError): self.install('2.1.0')
            self.assertFalse(command.exists()); self.install('2.1.0'); self.assertEqual(install.shim(self.base),command.read_text()); self.assertTrue(os.access(command,os.X_OK))
        self.assertEqual([command],list(command.parent.iterdir()))

    def test_a_shell_configuration_only_grows(self):
        config = self.home/('.bash_profile' if os.sys.platform=='darwin' else '.bashrc'); config.write_text('mine'); config.chmod(0o600); before = config.stat()
        # The disk is full after ten bytes. The folder cannot be written, as for a mounted file.
        code = f"import resource,signal,sys; sys.path.insert(0,{str(Path(install.__file__).parent)!r}); import lattora_install as i; " \
               "signal.signal(signal.SIGXFSZ,signal.SIG_IGN); resource.setrlimit(resource.RLIMIT_FSIZE,(14,14)); i.configure_path()"
        self.home.chmod(0o500); self.addCleanup(self.home.chmod,0o700)
        self.assertIn('File too large',subprocess.run([os.sys.executable,'-B','-c',code],env=self.env,capture_output=True,text=True).stderr)
        self.assertEqual('mine',config.read_text())
        # Another program writes here before the disk is full: its line is kept.
        class Full(io.FileIO):
            def write(self, data):
                if data[:1] != b'\n' or self.tell() > 4:
                    with open(config,'a') as other: other.write('theirs')
                    raise OSError(28,'No space left on device')
                return super().write(data[:1])
        opened = Path.open
        with patch.object(Path,'open',lambda path, mode='r', *rest, **named: Full(path,mode) if mode == 'ab' else opened(path,mode,*rest,**named)):
            with self.assertRaises(OSError): install.configure_path(self.env)
        self.assertEqual('mine\ntheirs',config.read_text()); config.write_text('mine')
        self.assertEqual(config,install.configure_path(self.env)); text = config.read_text()
        self.assertTrue(text.startswith('mine\n\n# >>> lattora PATH >>>')); self.assertEqual((before.st_ino,before.st_mode),(config.stat().st_ino,config.stat().st_mode))
        self.assertEqual(config,install.configure_path(self.env)); self.assertEqual(text,config.read_text())

    def test_an_update_reports_its_steps_and_removes_what_a_killed_one_left(self):
        self.install('2.1.0'); told = []; moved = []; extract = install.extract_bundle
        def extracted(*arguments): root = extract(*arguments); moved.extend(path.stat().st_ino for path in root.rglob('*')); return root
        class Told(install.Steps):
            def begin(self, step): told.append(step)
            def part(self, title, start=0, end=1): return lambda done, total: told.append(title) if done == total and told[-1] != title else None
            def changed(self, version): told.append(version)
        left = [self.base/'.download-x',self.base/'versions/.staging-x']
        for path in left: path.mkdir(); (path/'part').write_text('x')
        archive = Path(self.temp.name)/'new.tar.gz'
        with tarfile.open(archive,'w:gz') as stream: stream.add(self.bundle('2.1.1'),arcname='bundle')
        asset = {'name':'new.tar.gz','size':archive.stat().st_size,'sha256':lattora_context.sha256(archive)}
        with patch.object(install,'discover_release',return_value=({'version':'2.1.1'},asset)), patch.object(install,'health_check',lambda root: None), \
             patch.object(install,'extract_bundle',extracted), patch.object(install,'RELEASE_URL',Path(self.temp.name).as_uri()+'/'), patch('builtins.print') as said:
            (Path(self.temp.name)/'v2.1.1').mkdir(); archive.rename(Path(self.temp.name)/'v2.1.1/new.tar.gz')
            install.update(check=True,env=self.env); self.assertTrue(all(path.exists() for path in left))
            install.update(env=self.env,steps=Told())
        said.assert_not_called()
        self.assertEqual(told,['find','download','Downloading','unpack','Unpacking','check','Checking','install','Installing','switch','2.1.1'])
        self.assertFalse(any(path.exists() for path in left)); self.assertEqual(sorted(moved),sorted(self.inodes('2.1.1')),'moved, not copied')
        # Also when there is nothing to install.
        left[0].mkdir()
        with patch.object(install,'discover_release',return_value=({'version':'2.1.1'},asset)): self.assertEqual(install.update(env=self.env),'2.1.1')
        self.assertFalse(left[0].exists())
        told.clear(); install.rollback(env=self.env,health=lambda root:None,steps=Told())
        self.assertEqual(told,['check','Checking','test','switch','2.1.0'])
        told.clear(); install.install_staged(self.bundle('2.1.2'),env=self.env,health=lambda root:None,steps=Told())
        self.assertEqual(told,['check','Checking','install','Installing','switch','2.1.2'])

    def test_path_block_executes_with_spaces_in_home(self):
        config = install.configure_path(self.env)
        result = subprocess.run(['/bin/bash','-c','source "$1"; printf "%s" "$PATH"','bash',str(config)],
                                env=self.env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(result.stdout.startswith(str(self.home/'.local/bin')+':'))

    def test_activation_state_failure_restores_previous_version(self):
        self.install('2.1.0')
        with patch.object(install,'_atomic_json',side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError,'disk full'):
                self.install('2.1.1')
        self.assertEqual((self.base/'current').resolve().name,'2.1.0')

    def test_latest_update_never_implicitly_downgrades(self):
        self.install('2.1.1')
        with patch.object(install,'discover_release',return_value=({'version':'2.1.0'},{})), patch.object(install,'download') as download:
            self.assertEqual(install.update(env=self.env),'2.1.1')
        download.assert_not_called()

    def test_killed_activation_keeps_recoverable_history(self):
        self.install('2.1.0')
        child=os.fork()
        if child == 0:
            with patch.object(install,'_atomic_json',side_effect=lambda *args:os._exit(137)):
                self.install('2.1.1')
            os._exit(0)
        _,status=os.waitpid(child,0)
        self.assertEqual(os.waitstatus_to_exitcode(status),137)
        self.assertEqual((self.base/'current').resolve().name,'2.1.0')

    def test_killed_after_pointer_commit_still_allows_rollback(self):
        self.install('2.1.0')
        child=os.fork()
        if child == 0:
            replace=os.replace
            def commit_then_die(source,destination):
                replace(source,destination)
                if Path(destination) == self.base/'current': os._exit(137)
            with patch.object(install.os,'replace',side_effect=commit_then_die):
                self.install('2.1.1')
            os._exit(0)
        _,status=os.waitpid(child,0)
        self.assertEqual(os.waitstatus_to_exitcode(status),137)
        self.assertEqual((self.base/'current').resolve().name,'2.1.1')
        self.assertEqual(install.rollback(env=self.env,health=lambda root:None),'2.1.0')

    def test_native_bash_acceptance_uses_the_config_installer_wrote(self):
        import accept_lattora
        for system in ('linux','darwin'):
            with self.subTest(platform=system),patch.object(install.os.sys,'platform',system):
                actual=install.configure_path(self.env)
                self.assertEqual(accept_lattora.bash_config(self.home),actual)
