"""The guide and the skill file: what Lattora may write into the folders of an agent, and what it must leave alone."""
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
                self.assertFalse(self.claude.exists(), 'after the removal it needs a new request')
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
        self.assertLess(len(text.encode()), 6 * 1024)
        for source in (text, agent.SKILL.read_text(encoding='utf-8')):
            named = set(re.findall(r'`lattora ([a-z]+)', source))
            self.assertLessEqual(named, set(lattora.COMMANDS.split()))
        with_json = set(re.findall(r'`lattora ([a-z]+)[^`]* --json`', text))
        self.assertLessEqual(with_json, lattora_commands.WITH_JSON)
        self.assertEqual(lattora_commands.WITH_JSON, with_json)
        codes = set(re.findall(r'`([A-Z]+(?:_[A-Z]+)+)`', text)) - set(lattora_commands.runs.CAUTIONS)
        self.assertLessEqual(codes, set(lattora_commands.CODES))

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
            for source in [*SCRIPTS.glob('*.py'), *SCRIPTS.glob('*.md')]:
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

    def call(self, *arguments):
        found = subprocess.run([str(self.home/'.local/bin/lattora'), *arguments], env=self.env, cwd=self.folder, capture_output=True, text=True, timeout=60)
        self.assertEqual(0, found.returncode, found.stderr)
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

    def test_the_agent_command(self):
        self.activate('3.0.0')
        self.assertEqual(agent.GUIDE.read_text(), self.call('agent').stdout)
        self.assertFalse(self.skill.exists(), 'reading the guide writes nothing')
        added = json.loads(self.call('agent', 'install', '--json').stdout)
        self.assertEqual([{'agent': 'Claude Code', 'path': str(self.skill), 'result': 'added', 'reason': None}], added['data']['files'])
        self.assertIn(str(self.skill), self.call('agent', 'remove').stdout)
        self.assertEqual('', self.call('results').stderr)
        self.assertFalse(self.skill.exists())


if __name__ == '__main__':
    unittest.main()
