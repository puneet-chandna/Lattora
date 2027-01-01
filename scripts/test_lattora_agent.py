"""The guide and the skill file: what Lattora may write into the folders of an agent, and what it must leave alone."""
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import lattora
import lattora_agent as agent
import lattora_commands
import lattora_context
import lattora_install as install

SCRIPTS = Path(__file__).resolve().parent


class SkillTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()/'home'
        (self.home/'.claude').mkdir(parents=True)
        (self.home/'.codex').mkdir()
        self.claude = self.home/'.claude/skills/lattora-vm-placement/SKILL.md'
        self.codex = self.home/'.agents/skills/lattora-vm-placement/SKILL.md'
        self.ctx = self.context()

    def context(self, **env):
        return lattora_context.ExecutionContext(self.home/'app', bundled=True, env={'HOME': str(self.home), **env})

    def new_version(self, text='a newer skill\n'):
        newer = self.home.parent/'newer.md'
        newer.write_text(text)
        change = patch.object(agent, 'SKILL', newer)
        change.start()
        self.addCleanup(change.stop)

    def files(self):
        return {str(path.relative_to(self.home)) for path in self.home.rglob('*') if path.is_file()}

    def test_the_first_command_adds_the_skill_once_and_says_so(self):
        line, = agent.refresh(self.ctx)
        self.assertIn('lattora agent remove', line)
        self.assertEqual([agent.SKILL.read_bytes()] * 2, [self.claude.read_bytes(), self.codex.read_bytes()])
        before = self.files()
        self.assertEqual([], agent.refresh(self.ctx))
        self.assertEqual(before, self.files())

    def test_only_agents_with_a_folder_get_a_file(self):
        (self.home/'.claude').rmdir()
        agent.refresh(self.ctx)
        self.assertEqual((False, True), (self.claude.exists(), self.codex.exists()))
        shutil.rmtree(self.home)
        self.home.mkdir()
        self.assertEqual([], agent.refresh(self.ctx))
        self.assertEqual(set(), self.files())

    def test_folders_that_the_user_moved(self):
        (self.home/'my claude').mkdir()
        (self.home/'my codex').mkdir()
        shutil.rmtree(self.home/'.codex')
        found = agent.places({'HOME': str(self.home), 'CLAUDE_CONFIG_DIR': str(self.home/'my claude'), 'CODEX_HOME': str(self.home/'my codex')})
        self.assertEqual({'Claude Code': self.home/'my claude/skills'/agent.NAME/'SKILL.md', 'Codex': self.codex}, found)
        self.assertEqual(['Claude Code'], list(agent.places({'HOME': str(self.home), 'CLAUDE_CONFIG_DIR': '', 'CODEX_HOME': 'relative'})))

    def test_a_new_version_replaces_only_an_unchanged_file(self):
        agent.refresh(self.ctx)
        self.codex.write_text('my own rules')
        self.new_version()
        line, = agent.refresh(self.ctx)
        self.assertIn(str(self.codex), line)
        self.assertEqual(('a newer skill\n', 'my own rules'), (self.claude.read_text(), self.codex.read_text()))
        self.assertEqual([], agent.refresh(self.ctx), 'it is said only once')

    def test_only_the_last_text_is_ours(self):
        agent.refresh(self.ctx)
        first = self.claude.read_bytes()
        self.new_version()
        agent.refresh(self.ctx)
        self.claude.write_bytes(first)
        self.new_version('the newest skill\n')
        agent.refresh(self.ctx)
        self.assertEqual((first, b'the newest skill\n'), (self.claude.read_bytes(), self.codex.read_bytes()), 'the user put the first text back')
        agent.remove(self.ctx, remember=True)
        self.assertEqual((True, False), (self.claude.exists(), self.codex.exists()))

    def test_a_change_at_the_last_moment_is_kept(self):
        agent.refresh(self.ctx)
        self.new_version()
        save = agent.save

        def late(ctx, found):
            save(ctx, found)
            self.claude.write_text('a late change')
        with patch.object(agent, 'save', side_effect=late):
            agent.install(self.ctx, asked=False)
        self.assertEqual('a late change', self.claude.read_text())
        self.assertIn(str(self.claude), ' '.join(agent.refresh(self.ctx)))

    def test_a_file_deleted_at_the_last_moment_stays_deleted(self):
        def before(name):
            step = getattr(agent, name)

            def late(*given):
                if self.claude.exists():
                    shutil.rmtree(self.claude.parent)
                return step(*given)
            return patch.object(agent, name, side_effect=late)
        for name in ('write', 'digest', 'save'):
            with self.subTest(name=name):
                agent.install(self.ctx, asked=True)
                self.new_version(f'before {name}\n')
                with before(name):
                    agent.install(self.ctx, asked=False)
                self.assertFalse(self.claude.parent.exists())
                agent.refresh(self.ctx)
                self.assertEqual((False, f'before {name}\n'), (self.claude.exists(), self.codex.read_text()))
        agent.install(self.ctx, asked=True)
        with before('digest'):
            agent.remove(self.ctx, remember=False)
        agent.refresh(self.ctx)
        self.assertEqual((False, True), (self.claude.exists(), self.codex.exists()), 'also while a rollback takes the skill away')

    def test_a_copy_that_the_user_made_is_not_ours(self):
        self.claude.parent.mkdir(parents=True)
        shutil.copy(agent.SKILL, self.claude)
        for _ in range(2):
            agent.refresh(self.ctx)
        agent.remove(self.ctx, remember=True)
        self.assertEqual((True, False), (self.claude.exists(), self.codex.exists()))

    def test_a_stop_between_the_state_and_the_file_does_no_harm(self):
        for last_step in (True, False):
            with self.subTest(replaced=last_step):
                agent.install(self.ctx, asked=True)
                self.new_version(f'second {last_step}\n')
                move = os.replace

                def stopped(source, target):
                    if target != self.claude:
                        return move(source, target)
                    if last_step:
                        move(source, target)
                    raise KeyboardInterrupt
                with patch.object(agent.os, 'replace', side_effect=stopped), self.assertRaises(KeyboardInterrupt):
                    agent.refresh(self.ctx)
                self.new_version(f'third {last_step}\n')
                agent.refresh(self.ctx)
                self.assertEqual(f'third {last_step}\n', self.claude.read_text())

    def test_a_file_of_the_user_is_never_touched(self):
        self.claude.parent.mkdir(parents=True)
        self.claude.write_text('not from Lattora')
        agent.refresh(self.ctx)
        done = {name: now for name, _, now, _ in agent.install(self.ctx, asked=True)}
        self.assertEqual({'Claude Code': 'kept', 'Codex': 'current'}, done)
        agent.remove(self.ctx, remember=True)
        self.assertEqual('not from Lattora', self.claude.read_text())

    def test_a_deleted_file_comes_back_only_when_asked(self):
        agent.refresh(self.ctx)
        self.claude.unlink()
        self.new_version()
        self.assertEqual([], agent.refresh(self.ctx))
        self.assertFalse(self.claude.exists())
        agent.install(self.ctx, asked=True)
        self.assertTrue(self.claude.exists())

    def test_a_deleted_file_stays_deleted_after_a_version_without_the_skill(self):
        agent.refresh(self.ctx)
        self.claude.unlink()
        agent.withdraw(self.ctx)
        self.assertFalse(self.codex.exists())
        agent.refresh(self.ctx)
        self.assertEqual((False, True), (self.claude.exists(), self.codex.exists()))

    def test_a_version_that_is_no_longer_active_writes_nothing(self):
        def active():
            with self.assertRaises(BlockingIOError):    # Whoever changes the skill after the active version has to wait for this look.
                folder = os.open(self.ctx.config.parent, os.O_RDONLY)
                self.addCleanup(os.close, folder)
                fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        self.assertEqual([], agent.refresh(self.ctx, active))
        self.assertFalse(self.claude.exists())

    def test_removal_is_remembered_until_install(self):
        agent.refresh(self.ctx)
        self.assertEqual({'removed'}, {now for _, now, _ in agent.remove(self.ctx, remember=True)})
        self.assertEqual([False, False], [path.parent.exists() for path in (self.claude, self.codex)])
        self.new_version()
        self.assertEqual([], agent.refresh(self.ctx))
        self.assertFalse(self.claude.exists())
        agent.install(self.ctx, asked=True)
        self.assertTrue(self.claude.exists())

    def test_removal_keeps_a_changed_file_and_other_files_of_the_folder(self):
        agent.refresh(self.ctx)
        self.claude.write_text('changed')
        (self.codex.parent/'notes.md').write_text('mine')
        self.assertEqual({(self.claude, 'kept'), (self.codex, 'removed')}, {(path, now) for path, now, _ in agent.remove(self.ctx, remember=True)})
        self.assertEqual((True, True), (self.claude.exists(), (self.codex.parent/'notes.md').exists()))

    def linked(self, link):
        """A home with only Claude Code, where `link` leads to the returned folder."""
        outside = self.home/'outside'
        shutil.rmtree(self.home)
        outside.mkdir(parents=True)
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(outside/'SKILL.md' if link == self.claude else outside)
        return outside

    def test_symbolic_links_are_not_followed_without_a_request(self):
        for link in (self.home/'.claude', self.home/'.claude/skills', self.claude.parent, self.claude):
            with self.subTest(link=link.name):
                outside = self.linked(link)
                line, = agent.refresh(self.ctx)
                self.assertIn(str(link), line)
                self.assertEqual(link in (self.home/'.claude', self.home/'.claude/skills'), 'lattora agent install' in line)
                self.assertEqual([], list(outside.iterdir()))
                self.assertEqual([], agent.refresh(self.ctx))

    def test_an_explicit_install_follows_links_above_the_folder_of_the_skill(self):
        for link in (self.home/'.claude', self.home/'.claude/skills'):
            with self.subTest(link=link.name):
                self.linked(link)
                self.new_version('first\n')
                agent.refresh(self.ctx)
                self.assertEqual(['added'], [now for _, _, now, _ in agent.install(self.ctx, asked=True)])
                self.assertTrue(link.is_symlink())
                self.new_version('second\n')
                self.assertEqual([], agent.refresh(self.ctx))
                self.assertEqual('second\n', self.claude.read_text(), 'an update keeps it up to date')
                self.assertEqual(['removed'], [now for _, now, _ in agent.remove(self.ctx, remember=False)])
                self.assertFalse(self.claude.parent.exists())
                agent.refresh(self.ctx)
                self.assertTrue(self.claude.exists(), 'Lattora took it away itself, so the request still counts')
                agent.remove(self.ctx, remember=True)
                agent.refresh(self.ctx)
                self.assertFalse(self.claude.exists())
        for link in (self.claude.parent, self.claude):
            with self.subTest(link=link.name):
                outside = self.linked(link)
                (_, _, now, why), = agent.install(self.ctx, asked=True)
                self.assertEqual(('kept', []), (now, list(outside.iterdir())))
                self.assertIn(str(link), why)

    def test_a_folder_that_became_a_link_is_not_updated_but_can_be_removed(self):
        agent.refresh(self.ctx)
        (self.home/'.claude').rename(self.home/'dotfiles')
        (self.home/'.claude').symlink_to(self.home/'dotfiles')
        self.new_version()
        agent.refresh(self.ctx)
        self.assertNotEqual('a newer skill\n', self.claude.read_text())
        agent.remove(self.ctx, remember=True)
        self.assertFalse(self.claude.exists())

    def test_one_folder_that_fails_does_not_stop_the_other_agent(self):
        (self.home/'.claude/skills').symlink_to(self.home/'gone')
        failed, added = agent.install(self.ctx, asked=True)
        self.assertEqual(('failed', 'added'), (failed[2], added[2]))
        self.assertIn('.claude/skills is a link to a folder that does not exist', failed[3])
        self.assertTrue(self.codex.exists())
        self.assertEqual([], agent.refresh(self.ctx), 'automatic work stays silent')
        (self.home/'gone').mkdir()
        agent.refresh(self.ctx)
        self.assertTrue(self.claude.exists())

    def test_two_agents_that_share_one_linked_folder(self):
        shared = self.home/'dotfiles'
        shared.mkdir()
        for folder in (self.home/'.claude', self.home/'.agents'):
            folder.mkdir(exist_ok=True)
            (folder/'skills').symlink_to(shared)
        self.assertEqual(['added', 'current'], [now for _, _, now, _ in agent.install(self.ctx, asked=True)])
        self.new_version()
        self.assertEqual([], agent.refresh(self.ctx))
        self.assertEqual('a newer skill\n', self.codex.read_text())
        self.codex.unlink()
        agent.refresh(self.ctx)
        self.assertFalse(self.codex.exists(), 'a deleted file stays deleted')
        agent.install(self.ctx, asked=True)
        agent.remove(self.ctx, remember=True)
        self.assertEqual([], list(shared.iterdir()))

    def test_opting_out(self):
        silent = self.context(LATTORA_NO_AGENT_SKILL='1')
        self.assertEqual([], agent.refresh(silent))
        self.assertEqual(set(), self.files())
        agent.after_install(silent)
        self.assertEqual([], agent.refresh(self.ctx), 'the installer keeps the choice for later commands')
        self.assertFalse(self.claude.exists())

    @unittest.skipIf(os.geteuid() == 0, 'root ignores permissions')
    def test_a_read_only_home_is_silent_and_leaves_nothing(self):
        for folder in (self.home, self.home/'.claude', self.home/'.codex'):
            folder.chmod(0o555)
            self.addCleanup(folder.chmod, 0o755)
        self.assertEqual([], agent.refresh(self.ctx))
        self.assertEqual(set(), self.files())
        # Only the folder of the agent is closed: nothing half made stays, and it works later.
        self.home.chmod(0o755)
        agent.refresh(self.ctx)
        self.assertFalse((self.home/'.claude/skills').exists())
        (self.home/'.claude').chmod(0o755)
        agent.refresh(self.ctx)
        self.assertTrue(self.claude.exists())

    def test_a_damaged_state_writes_nothing_and_install_repairs_it(self):
        self.ctx.config.parent.mkdir(parents=True)
        for text in ('no json', '{}', '[]', '{"schema": 1, "enabled": 1, "files": {}, "told": {}}'):
            agent.state_file(self.ctx).write_text(text)
            self.assertEqual([], agent.refresh(self.ctx))
            self.assertFalse(self.claude.exists())
        agent.install(self.ctx, asked=True)
        self.assertTrue(self.claude.exists())

    def test_the_skill_file_follows_the_rules_for_skills(self):
        text = agent.SKILL.read_text(encoding='utf-8')
        head = dict(line.split(': ', 1) for line in text.split('---\n')[1].splitlines())
        self.assertEqual(agent.NAME, head['name'])
        self.assertLessEqual(len(head['description']), 1024)
        self.assertLess(len(text), 2000)


class GuideTest(unittest.TestCase):
    def test_it_is_small_and_names_only_what_exists(self):
        text = agent.GUIDE.read_text(encoding='utf-8')
        self.assertLess(len(text.encode()), 8 * 1024)
        for source in (text, agent.SKILL.read_text(encoding='utf-8')):
            named = set(re.findall(r'`lattora ([a-z]+)', source))
            self.assertLessEqual(named, set(lattora.COMMANDS.split()))
        with_json = set(re.findall(r'`lattora ([a-z]+)[^`]* --json`', text))
        self.assertLessEqual(with_json, lattora_commands.WITH_JSON)
        self.assertEqual(lattora_commands.WITH_JSON, with_json)
        codes = set(re.findall(r'`([A-Z]+(?:_[A-Z]+)+)`', text)) - set(lattora_commands.runs.CAUTIONS)
        self.assertLessEqual(codes, set(lattora_commands.CODES))

    def test_it_says_what_belongs_to_the_numbers_of_the_real_vms(self):
        for source in agent.GUIDE, agent.SKILL:
            text = source.read_text(encoding='utf-8')
            for part in '--preset recorded-cloud', '180 equal servers and 10 % CPU use are assumed', 'one sample', 'is calculated':
                self.assertIn(part, text)

    def test_the_help_lists_every_command(self):
        listed = {name.split()[1] for name, _, _ in lattora_commands.COMMANDS if ' ' in name}
        self.assertEqual(set(lattora.COMMANDS.split()) | {'--version'}, listed)


class InstalledSkillTest(unittest.TestCase):
    """The real scripts in a small installation, started through its launcher."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.home = self.folder/'home'
        (self.home/'.claude').mkdir(parents=True)
        self.skill = self.home/'.claude/skills/lattora-vm-placement/SKILL.md'
        self.env = {'HOME': str(self.home), 'PATH': os.environ['PATH'], 'SHELL': '/bin/sh'}

    def bundle(self, version, skill=True):
        root = self.folder/version
        (root/'bin').mkdir(parents=True)
        (root/'bin/lattora').write_text(f'#!/bin/sh\nexport LATTORA_BUNDLED=1\nexec "{sys.executable}" -B "$(dirname "$0")/../scripts/lattora.py" "$@"\n')
        (root/'bin/lattora').chmod(0o755)
        (root/'scripts').mkdir()
        if skill:
            for source in [path for kind in ('py', 'md', 'csv', 'json') for path in SCRIPTS.glob(f'*.{kind}')]:
                if not source.name.startswith('test_'):
                    shutil.copyfile(source, root/'scripts'/source.name)
            with (root/'scripts/agent_skill.md').open('a') as text:
                text.write('Version ' + version + '\n')
        files = {path.relative_to(root).as_posix(): {'sha256': lattora_context.sha256(path), 'size': path.stat().st_size}
                 for path in root.rglob('*') if path.is_file()}
        (root/'distribution.json').write_text(json.dumps({
            'schema': 1, 'product': 'lattora', 'version': version, 'platform': lattora_context.target_platform(), 'source_revision': 'a'*40,
            'source_dirty': False, 'verification': {'java': 'PASS', 'python': 'PASS'}, 'files': files}))
        return root

    def activate(self, *arguments, **options):
        return install.install_staged(self.bundle(*arguments, **options), env=self.env, health=lambda root: None, modify_path=False)

    def call(self, *arguments, code=0):
        found = subprocess.run([str(self.home/'.local/bin/lattora'), *arguments], env=self.env, cwd=self.folder, capture_output=True, text=True, timeout=60)
        self.assertEqual(code, found.returncode, found.stderr)
        return found

    def test_versions_that_come_and_go(self):
        # An older version activates this one and starts nothing afterwards. The first command writes the skill.
        self.activate('3.0.0')
        self.assertFalse(self.skill.exists())
        first = self.call('results', '--json')
        self.assertIn('Added the skill', first.stderr)
        self.assertEqual('results.list', json.loads(first.stdout)['kind'])
        self.assertIn('Version 3.0.0', self.skill.read_text())
        self.assertEqual('', self.call('results').stderr)
        # A staged version that is not active writes nothing, whatever it is asked.
        staged = self.bundle('3.1.0')
        for command in ('results', 'presets'):
            subprocess.run([str(staged/'bin/lattora'), command], env=self.env, cwd=self.folder, capture_output=True, timeout=60, check=True)
        self.assertIn('Version 3.0.0', self.skill.read_text())
        # This version updates: the new one brings its own text at once.
        install.install_staged(staged, env=self.env, health=lambda root: None, modify_path=False)
        install.follow_version(env=self.env)
        self.assertIn('Version 3.1.0', self.skill.read_text())
        # A version without `lattora agent` must not leave a skill that names it, but the choice stays.
        self.activate('2.0.0', skill=False)
        with patch('builtins.print') as said:
            install.follow_version(env=self.env)
        self.assertIn(str(self.skill), said.call_args.args[0])
        self.assertFalse(self.skill.exists())
        install.rollback(env=self.env, health=lambda root: None)
        self.call('results')
        self.assertIn('Version 3.1.0', self.skill.read_text())
        # Uninstalling takes the file away.
        with patch('builtins.print') as said:
            install.uninstall(env=self.env)
        self.assertIn('Removed: ' + str(self.skill), [call.args[0] for call in said.call_args_list])
        self.assertFalse(self.skill.exists())

    def test_the_first_command_after_an_old_updater_brings_the_skill(self):
        self.activate('3.0.0')
        for arguments in (['--version'], ['completion', 'bash'], ['uninstall', '--help']):
            self.call(*arguments)
            self.assertFalse(self.skill.exists(), arguments)
        for arguments in (['agent'], ['--help'], ['run', '--help'], ['agent', '--json'], ['--help', '--json']):
            with self.subTest(arguments=arguments):
                found = self.call(*arguments)
                self.assertTrue(self.skill.exists())
                self.assertIn('Added the skill', found.stderr)
                self.assertNotIn('Added the skill', found.stdout)
                if '--json' in arguments:
                    self.assertTrue(json.loads(found.stdout)['ok'])
                self.assertEqual('', self.call(*arguments).stderr)
                shutil.rmtree(self.skill.parent)
                state, = self.home.rglob('agent-skills.json')
                state.unlink()
        self.assertEqual(agent.GUIDE.read_text(), self.call('agent').stdout)

    def test_the_agent_command(self):
        self.activate('3.0.0')
        added = json.loads(self.call('agent', 'install', '--json').stdout)
        self.assertEqual([{'agent': 'Claude Code', 'path': str(self.skill), 'result': 'added', 'reason': None}], added['data']['files'])
        self.assertIn(str(self.skill), self.call('agent', 'remove').stdout)
        self.assertEqual('', self.call('results').stderr)
        self.assertFalse(self.skill.exists())
        self.skill.parents[1].rmdir()
        self.skill.parents[1].symlink_to('gone')
        self.assertEqual('FAILED', json.loads(self.call('agent', 'install', '--json', code=1).stdout)['error']['code'])


if __name__ == '__main__':
    unittest.main()
