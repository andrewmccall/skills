import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / 'skills/engineering/auto-drew-setup'
spec = importlib.util.spec_from_file_location('setup', SKILL / 'scripts/setup.py')
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)

# A stand-in for the skills CLI: installs `<repo>@<sha>` from that commit (or a plain directory),
# records commit and hashes in the CLI's global or project lock, and lists and removes skills.
FAKE_CLI = f'#!{sys.executable}\n' + '''
import importlib.util, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
spec = importlib.util.spec_from_file_location('setup', os.environ['AUTO_DREW_SETUP'])
setup = importlib.util.module_from_spec(spec); spec.loader.exec_module(setup)
args = sys.argv[1:]
root = Path(os.environ['AUTO_DREW_TEST_ROOT'])
with (root/'calls.jsonl').open('a') as out:
    out.write(json.dumps({'args': args, 'cwd': str(Path.cwd())})+'\\n')
glob = '--global' in args
target = Path.home()/'.agents/skills' if glob else Path.cwd()/'.agents/skills'
lock_path = Path.home()/'.agents/.skill-lock.json' if glob else Path.cwd()/'skills-lock.json'
lock = json.loads(lock_path.read_text()) if lock_path.exists() else {'skills': {}}
def names(flag):
    found = []
    for name in args[args.index(flag)+1:]:
        if name.startswith('-'): break
        found.append(name)
    return found
if 'add' in args:
    if os.environ.get('AUTO_DREW_TEST_FAIL'):
        sys.exit(7)
    source, _, commit = args[args.index('add')+1].rpartition('@')
    if not re.fullmatch('[0-9a-f]{40}', commit):
        source, commit = args[args.index('add')+1], None
    tree = Path(tempfile.mkdtemp())
    if commit:
        subprocess.run(f'git -C "{source}" archive {commit} | tar -x -C "{tree}"', shell=True, check=True)
    else:
        shutil.copytree(source, tree, dirs_exist_ok=True)
    catalog = setup.inventory(tree)
    for name in names('--skill'):
        destination = target/name
        if destination.exists(): shutil.rmtree(destination)
        shutil.copytree(catalog[name], destination)
        row = {'source': source}
        if commit:
            path = catalog[name].relative_to(tree).as_posix()
            row['commit'] = os.environ.get('AUTO_DREW_TEST_COMMIT', commit)
            row['skillFolderHash' if glob else 'computedHash'] = (
                subprocess.run(['git', '-C', source, 'rev-parse', f'{commit}:{path}'], capture_output=True,
                               text=True, check=True).stdout.strip() if glob else setup.content_hash(destination))
        lock['skills'][name] = row
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(json.dumps(lock))
elif 'list' in args:
    print(json.dumps([{'name': path.name, 'path': str(path)}
                      for path in sorted(target.iterdir()) if path.is_dir()] if target.is_dir() else []))
elif 'remove' in args:
    for name in names('--skill'):
        shutil.rmtree(target/name)
        lock['skills'].pop(name)
    lock_path.write_text(json.dumps(lock))
else:
    sys.exit(8)
'''


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='setup fixture ')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.project = self.root / 'project with spaces'
        self.project.mkdir()
        self.authored = self.root / 'authored'
        for name in setup.ENTRY:
            self.leaf(self.authored, name)
        self.leaf(self.authored, 'auto-drew', 'Read `../how/SKILL.md`, `../tdd/SKILL.md`, '
                  '`../principle-first/SKILL.md`, `../principle-second/SKILL.md` and `../diagram-design/SKILL.md` when earned.')
        self.leaf(self.authored, 'agent-eval', 'Read `../retro/SKILL.md` for friction.')
        self.matt, self.pstack, self.diagram = (self.root / name for name in ('matt', 'pstack', 'diagram'))
        self.leaf(self.matt, 'tdd', 'Refactor in review (see the `code-review` skill).')
        self.leaf(self.matt, 'code-review', 'Read `setup-matt-pocock-skills`.')
        self.leaf(self.matt, 'setup-matt-pocock-skills')
        self.leaf(self.matt, 'retro')
        self.leaf(self.matt, 'handoff', 'Not referenced by anything routed.')
        self.leaf(self.pstack, 'how')
        self.leaf(self.pstack, 'principle-first', 'Use [context](../support-check/SKILL.md).')
        self.leaf(self.pstack, 'support-check', 'Apply the **second** principle skill; mark each "handoff" clearly.')
        self.leaf(self.pstack, 'principle-second')
        self.leaf(self.pstack, 'unused-support')
        self.leaf(self.pstack, 'tdd', 'Wrong source for the routed tdd.')
        self.leaf(self.pstack, 'show-me-your-work', 'Sends transcripts elsewhere.')
        self.leaf(self.pstack, 'poteto-mode', 'Long work → **show-me-your-work** skill.')
        self.leaf(self.diagram, 'diagram-design')
        for repo in (self.matt, self.pstack, self.diagram):
            self.commit(repo, 'initial')
        self.lock = self.root / 'upstreams.lock.json'
        self.lock.write_text(json.dumps({'sources': {str(repo): {'commit': None, 'skills': {}}
                                                     for repo in (self.matt, self.pstack, self.diagram)}}))
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        (self.bin / 'npx').write_text(FAKE_CLI)
        (self.bin / 'npx').chmod(0o755)
        host = {key: value for key, value in os.environ.items()
                if key not in ('CLAUDECODE', 'CODEX_THREAD_ID', 'COPILOT_CLI', 'CODEX_HOME', 'COPILOT_HOME',
                               'XDG_STATE_HOME')}
        self.home = self.root / 'home'
        self.home.mkdir()
        self.env = {**host, 'PATH': str(self.bin) + os.pathsep + os.environ['PATH'], 'HOME': str(self.home),
                    'AUTO_DREW_TEST_ROOT': str(self.root), 'AUTO_DREW_SETUP': str(SKILL / 'scripts/setup.py')}
        accepted = self.run_setup('update', '--accept')
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        (self.root / 'calls.jsonl').unlink(missing_ok=True)

    def leaf(self, source, name, body='Fixture body.'):
        folder = source / 'skills' / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: Fixture skill.\n---\n\n{body}\n')
        return folder

    def commit(self, repo, message):
        for command in (['init', '-q'], ['add', '-A'],
                        ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', message]):
            if command[0] != 'init' or not (repo / '.git').exists():
                subprocess.run(['git', '-C', str(repo), *command], check=True)
        return subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'],
                              capture_output=True, text=True, check=True).stdout.strip()

    def run_setup(self, *args, script=None, env=None, agent='codex'):
        if agent and '--agent' not in args:
            args = (*args, '--agent', agent)
        return subprocess.run(['bash', str(script or SKILL / 'scripts/setup.sh'), *args,
                               '--source', str(self.authored), '--lock', str(self.lock)],
                              cwd=self.project, env=env or self.env, capture_output=True, text=True)

    def calls(self, verb=None):
        path = self.root / 'calls.jsonl'
        calls = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [call for call in calls if verb is None or verb in call['args']]

    def agents(self, call):
        args = call['args'][call['args'].index('--agent') + 1:]
        return args[:next(i for i, arg in enumerate(args) if arg.startswith('-'))]

    def locked(self):
        return json.loads(self.lock.read_text())['sources']

    def test_lock_selects_routes_and_declared_needs_only(self):
        sources = self.locked()
        self.assertEqual(sorted(sources[str(self.matt)]['skills']), ['code-review', 'retro', 'tdd'])
        self.assertEqual(sorted(sources[str(self.pstack)]['skills']),
                         ['how', 'principle-first', 'principle-second', 'support-check'])
        self.assertEqual(sorted(sources[str(self.diagram)]['skills']), ['diagram-design'])
        for repo in (self.matt, self.pstack, self.diagram):
            self.assertRegex(sources[str(repo)]['commit'], '^[0-9a-f]{40}$')

    def test_install_respects_lock_and_drops_unrouted_skills(self):
        unrelated = self.project / '.agents/skills/unrelated'
        unrelated.mkdir(parents=True)
        (unrelated / 'SKILL.md').write_text('untouched')
        locked = self.locked()[str(self.pstack)]['commit']
        self.leaf(self.pstack, 'how', 'Upstream moved past the lock.')
        self.commit(self.pstack, 'move')
        result = self.run_setup('install', '--project', str(self.project))
        self.assertEqual(result.returncode, 0, result.stderr)
        installed = self.project / '.agents/skills'
        self.assertIn('Fixture body.', (installed / 'how/SKILL.md').read_text())
        self.assertIn('see the `code-review` skill', (installed / 'tdd/SKILL.md').read_text())
        self.assertTrue((installed / 'principle-second/SKILL.md').is_file())
        for dropped in ('show-me-your-work', 'handoff', 'setup-matt-pocock-skills', 'poteto-mode', 'unused-support'):
            self.assertFalse((installed / dropped).exists(), dropped)
        self.assertIn(f'{self.pstack}@{locked}', [arg for call in self.calls('add') for arg in call['args']])
        self.assertEqual((unrelated / 'SKILL.md').read_text(), 'untouched')
        self.assertFalse((self.home / '.agents').exists())

    def test_update_without_accept_changes_nothing_and_accept_moves_the_lock(self):
        self.assertEqual(self.run_setup('install', '--project', str(self.project)).returncode, 0)
        before = self.lock.read_bytes()
        self.leaf(self.pstack, 'how', 'Updated upstream instructions.')
        self.leaf(self.pstack, 'principle-first', 'Now also apply `unused-support`.')
        head = self.commit(self.pstack, 'move')
        calls = len(self.calls())
        result = self.run_setup('update', '--patch')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('~ how: 1 file changed, 1 insertion(+), 1 deletion(-)', result.stdout)
        self.assertIn('+Updated upstream instructions.', result.stdout)
        self.assertIn('+ unused-support (needed by principle-first)', result.stdout)
        self.assertIn('Lock unchanged and nothing installed', result.stdout)
        self.assertEqual(self.lock.read_bytes(), before)
        self.assertEqual(len(self.calls()), calls)
        self.assertEqual(self.run_setup('install', '--project', str(self.project)).returncode, 0)
        self.assertIn('Fixture body.', (self.project / '.agents/skills/how/SKILL.md').read_text())
        result = self.run_setup('update', '--accept')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.locked()[str(self.pstack)]['commit'], head)
        self.assertEqual(self.run_setup('install', '--project', str(self.project)).returncode, 0)
        self.assertIn('Updated upstream instructions.', (self.project / '.agents/skills/how/SKILL.md').read_text())
        self.assertTrue((self.project / '.agents/skills/unused-support/SKILL.md').is_file())
        self.assertIn('selected skills unchanged', self.run_setup('update').stdout)

    def test_pinned_update_drops_an_unrouted_skill_and_takes_no_upstream_change(self):
        before = self.locked()
        self.assertIn('retro', before[str(self.matt)]['skills'])
        self.leaf(self.authored, 'agent-eval', 'Friction is found with its own method.')
        self.leaf(self.matt, 'tdd', 'Changed upstream after the lock.')
        self.leaf(self.matt, 'brand-new')
        self.commit(self.matt, 'move')
        result = self.run_setup('update', '--pinned')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('- retro: no longer routed or needed', result.stdout)
        self.assertNotIn('~ tdd', result.stdout)
        self.assertEqual(self.locked(), before)
        result = self.run_setup('update', '--pinned', '--accept')
        self.assertEqual(result.returncode, 0, result.stderr)
        after = self.locked()
        kept = {name: skill for name, skill in before[str(self.matt)]['skills'].items() if name != 'retro'}
        self.assertEqual(after[str(self.matt)], {'commit': before[str(self.matt)]['commit'], 'skills': kept})
        self.assertEqual(after[str(self.pstack)], before[str(self.pstack)])
        self.assertIn('~ tdd', self.run_setup('update').stdout)

    def test_mismatch_with_the_lock_fails_install(self):
        lock = json.loads(self.lock.read_text())
        lock['sources'][str(self.pstack)]['skills']['how']['computedHash'] = '0' * 64
        self.lock.write_text(json.dumps(lock))
        result = self.run_setup('install', '--global')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('how: installed files differ from the lock', result.stderr)
        lock['sources'][str(self.pstack)]['skills']['how']['skillFolderHash'] = '1' * 40
        self.lock.write_text(json.dumps(lock))
        result = self.run_setup('install', '--global')
        self.assertIn('how: the CLI recorded skillFolderHash', result.stderr)
        self.accept_again()
        result = self.run_setup('install', '--global', env={**self.env, 'AUTO_DREW_TEST_COMMIT': 'f' * 40})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f'the CLI recorded commit {"f" * 40}', result.stderr)

    def accept_again(self):
        self.lock.write_text(json.dumps({'sources': {source: {'commit': None, 'skills': {}}
                                                     for source in self.locked()}}))
        self.assertEqual(self.run_setup('update', '--accept').returncode, 0)

    def test_skills_the_lock_dropped_are_reported_then_pruned(self):
        self.lock_with(show_me_your_work=True)
        self.assertEqual(self.run_setup('install', '--global').returncode, 0)
        self.assertTrue((self.home / '.agents/skills/show-me-your-work').is_dir())
        self.accept_again()
        result = self.run_setup('install', '--global')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('not routed or needed: show-me-your-work', result.stdout)
        self.assertTrue((self.home / '.agents/skills/show-me-your-work').is_dir())
        result = self.run_setup('install', '--global', '--prune')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.home / '.agents/skills/show-me-your-work').exists())
        self.assertTrue((self.home / '.agents/skills/how').is_dir())
        for principle in ('principle-first', 'principle-second'):
            self.assertTrue((self.home / '.agents/skills' / principle / 'SKILL.md').is_file(), principle)

    def test_a_renamed_entry_skill_left_installed_is_named_with_its_removal(self):
        self.assertEqual(self.run_setup('install', '--global').returncode, 0)
        record = self.home / '.agents/.skill-lock.json'
        self.assertNotIn('is now', self.run_setup('install', '--global').stdout)
        data = json.loads(record.read_text())
        data['skills']['auto-drew-eval'] = {'source': 'andrewmccall/skills'}
        record.write_text(json.dumps(data))
        result = self.run_setup('install', '--global')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('auto-drew-eval is now agent-eval. Remove the old copy: '
                      f'npx --yes skills@{setup.CLI_VERSION} remove --skill auto-drew-eval --agent codex --yes --global', result.stdout)

    def test_update_refuses_an_upstream_principle_the_index_does_not_route(self):
        before = self.lock.read_bytes()
        self.leaf(self.pstack, 'principle-new')
        self.commit(self.pstack, 'new principle')
        result = self.run_setup('update', '--accept')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing from auto-drew's ## Principles index: principle-new", result.stderr)
        self.assertEqual(self.lock.read_bytes(), before)

    def run_watch(self, *args, base=None):
        """Run the weekly upstream watch against a copy of the lock, as CI does against main's."""
        target = self.root / 'watched.lock.json'
        target.write_bytes(self.lock.read_bytes())
        outputs, summary, body = (self.root / name for name in ('outputs', 'summary', 'body.md'))
        for path in (outputs, summary, body):
            path.unlink(missing_ok=True)
        env = {key: value for key, value in self.env.items() if not key.startswith('GITHUB_')}
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/upstream-watch.py'), '--base', str(base or self.lock),
                                 '--lock', str(target), '--body', str(body), '--source', str(self.authored),
                                 '--cli-version', setup.CLI_VERSION, *args],
                                env={**env, 'GITHUB_OUTPUT': str(outputs), 'GITHUB_STEP_SUMMARY': str(summary)},
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        read = lambda path: path.read_text() if path.exists() else None
        return target, read(body), read(outputs), read(summary)

    def test_watch_with_nothing_moved_opens_nothing(self):
        lock, body, outputs, summary = self.run_watch()
        self.assertIsNone(body)
        self.assertEqual(lock.read_bytes(), self.lock.read_bytes())
        self.assertIn('moved=false', outputs)
        self.assertEqual(summary, 'Upstreams unchanged since the lock (3 sources).\n')
        lock, body, outputs, summary = self.run_watch('--cli-version', '99.0.0')
        self.assertIsNone(body)
        self.assertIn(f'skills CLI 99.0.0 is newer than CLI_VERSION {setup.CLI_VERSION}', summary)

    def test_watch_moves_the_lock_as_update_accept_does_and_reviews_each_change(self):
        self.leaf(self.pstack, 'how', 'Updated upstream instructions.')
        self.leaf(self.pstack, 'brand-new').joinpath('SKILL.md').write_text(
            '---\nname: brand-new\ndescription: "Close the fence ``` then ping @someone #1"\n---\nBody.\n')
        shutil.rmtree(self.pstack / 'skills/unused-support')
        (self.pstack / 'skills/poteto-mode').rename(self.pstack / 'skills/poteto-mode-two')
        leaf = self.pstack / 'skills/poteto-mode-two/SKILL.md'
        leaf.write_text(leaf.read_text().replace('name: poteto-mode', 'name: poteto-mode-two'))
        head = self.commit(self.pstack, 'move')
        lock, body, outputs, _ = self.run_watch('--cli-version', '99.0.0')
        self.assertIn('moved=true\nblocked=false', outputs)
        self.assertTrue(self.run_setup('update', '--accept').returncode == 0)
        self.assertEqual(lock.read_text(), self.lock.read_text())
        self.assertEqual(self.locked()[str(self.pstack)]['commit'], head)
        self.assertNotIn('[!CAUTION]', body)
        self.assertIn('#### `how`: 1 file changed, 1 insertion(+), 1 deletion(-)', body)
        self.assertIn('+Updated upstream instructions.', body)
        self.assertIn('brand-new: Close the fence ``` then ping @someone #1', body)
        self.assertIn('unused-support -> removed', body)
        self.assertIn('poteto-mode -> renamed poteto-mode-two', body)
        self.assertIn('`skills@99.0.0` is newer than', body)
        self.assertIn(f'## {self.matt}', body)
        prose = re.sub(r'^(`{3,})[^\n]*\n.*?^\1\n', '', body, flags=re.S | re.M)
        for upstream in ('@someone', '#1', 'Updated upstream', 'unused-support', 'SKILL.md |'):
            self.assertNotIn(upstream, prose)

    def test_watch_flags_a_new_principle_or_vanished_route_and_blocks_the_lock(self):
        self.leaf(self.pstack, 'principle-new')
        shutil.rmtree(self.pstack / 'skills/how')
        self.commit(self.pstack, 'new principle, routed skill gone')
        lock, body, outputs, _ = self.run_watch()
        self.assertIn('moved=true\nblocked=true', outputs)
        self.assertTrue(body.startswith('> [!CAUTION]\n> **Needs an auto-drew index or route change'))
        self.assertIn('New upstream principle `principle-new`', body)
        self.assertIn('Routed skill `how` is in no upstream source', body)
        self.assertEqual(json.loads(lock.read_text())['blocked'], {'unindexed': ['principle-new'], 'missing': ['how']})
        self.lock.write_bytes(lock.read_bytes())
        result = self.run_setup('install', '--project', str(self.project))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('is blocked until auto-drew routes change', result.stderr)
        self.assertIn('Routed skills in no upstream source: how', self.run_setup('update').stderr)
        self.leaf(self.authored, 'auto-drew', 'Read `../tdd/SKILL.md`, `../principle-first/SKILL.md`, '
                  '`../principle-second/SKILL.md`, `../principle-new/SKILL.md` and `../diagram-design/SKILL.md`.')
        result = self.run_setup('update', '--accept')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('blocked', json.loads(self.lock.read_text()))
        self.assertIn('principle-new', self.locked()[str(self.pstack)]['skills'])
        self.assertEqual(self.run_setup('install', '--project', str(self.project)).returncode, 0)

    def test_bold_name_before_principle_skill_declares_that_principle(self):
        known = {'principle-second', 'handoff'}
        self.assertEqual(setup.needs(self.pstack / 'skills/support-check', known), {'principle-second'})

    def lock_with(self, show_me_your_work):
        lock = json.loads(self.lock.read_text())
        folder = self.pstack / 'skills/show-me-your-work'
        lock['sources'][str(self.pstack)]['skills']['show-me-your-work'] = {
            'path': 'skills/show-me-your-work', 'computedHash': setup.content_hash(folder),
            'skillFolderHash': subprocess.run(['git', '-C', str(self.pstack), 'rev-parse', 'HEAD:skills/show-me-your-work'],
                                              capture_output=True, text=True, check=True).stdout.strip()}
        self.lock.write_text(json.dumps(lock))

    def test_global_scope_and_agent_reach_cli_without_project_writes(self):
        result = self.run_setup('install', '--global', '--agent', 'cursor')
        self.assertIn('No worker agent definition for cursor', result.stdout)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / '.agents/skills/principle-first/SKILL.md').is_file())
        self.assertFalse((self.project / '.agents').exists())
        for call in self.calls():
            self.assertIn('--global', call['args'])
            self.assertEqual(call['args'][call['args'].index('--agent') + 1], 'cursor')

    def test_nearest_host_process_wins_and_unknown_host_is_an_error(self):
        self.assertEqual(setup.host_agent({'CLAUDECODE': '1'}, ['zsh', 'codex', 'zsh', 'claude']), 'codex')
        self.assertEqual(setup.host_agent({'CLAUDECODE': '1'}, ['bash', 'copilot', 'claude']), 'github-copilot')
        self.assertEqual(setup.host_agent({'CLAUDECODE': '1'}, ['zsh', 'tmux']), 'claude-code')
        self.assertEqual(setup.host_agent({'CODEX_THREAD_ID': 't'}, []), 'codex')
        with self.assertRaises(ValueError):
            setup.host_agent({'CLAUDECODE': '1', 'CODEX_THREAD_ID': 't'}, ['zsh'])
        with self.assertRaises(ValueError):
            setup.host_agent({}, ['zsh', 'launchd'])

    def test_worker_agent_is_registered_for_each_host(self):
        authored = self.project / '.codex/agents/auto-drew-worker.toml'
        result = self.run_setup('--project', str(self.project), '--agent', 'claude-code',
                                '--agent', 'github-copilot', '--agent', 'codex')
        self.assertEqual(result.returncode, 0, result.stderr)
        entry = self.project.resolve() / '.agents/skills/auto-drew'
        claude = (self.project / '.claude/agents/auto-drew-worker.md').read_text()
        copilot = (self.project / '.github/agents/auto-drew-worker.agent.md').read_text()
        codex = tomllib.loads(authored.read_text())
        for text in (claude, copilot):
            self.assertIn('skills:\n  - auto-drew\n', text)
            self.assertIn(f'Read {entry}/references/worker.md before anything else.', text)
        self.assertEqual(codex['name'], 'auto-drew-worker')
        self.assertIn(f'Read {entry}/references/worker.md', codex['developer_instructions'])
        self.assertIn(f'{entry}/SKILL.md', codex['developer_instructions'])
        self.assertIn('Verified', result.stdout)
        authored.write_text('name = "auto-drew-worker"\n')
        result = self.run_setup('install', '--project', str(self.project))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(authored.read_text(), 'name = "auto-drew-worker"\n')
        self.assertIn('Left alone', result.stdout)

    def test_global_worker_agents_follow_host_homes(self):
        codex_home = self.root / 'codex home'
        result = self.run_setup('--global', '--agent', 'codex', '--agent', 'claude-code',
                                env={**self.env, 'CODEX_HOME': str(codex_home)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((codex_home / 'agents/auto-drew-worker.toml').is_file())
        self.assertTrue((self.home / '.claude/agents/auto-drew-worker.md').is_file())
        self.assertFalse((self.project / '.codex').exists())

    def test_empty_host_home_variables_count_as_unset(self):
        result = self.run_setup('--global', '--agent', 'github-copilot', '--agent', 'codex',
                                env={**self.env, 'COPILOT_HOME': '', 'CODEX_HOME': ''})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / '.copilot/agents/auto-drew-worker.agent.md').is_file())
        self.assertTrue((self.home / '.codex/agents/auto-drew-worker.toml').is_file())
        self.assertFalse((self.project / 'agents').exists())

    def test_route_missing_from_the_lock_fails_before_install(self):
        self.leaf(self.authored, 'auto-drew', 'Read `../how/SKILL.md` and `../not-locked/SKILL.md`.')
        result = self.run_setup('--project', str(self.project))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Routed skills missing from', result.stderr)
        self.assertIn('not-locked', result.stderr)
        self.assertEqual(self.calls(), [])

    def test_missing_entry_skills_name_the_pinned_install_command(self):
        shutil.rmtree(self.authored / 'skills/auto-drew-setup')
        shutil.copytree(SKILL, self.authored / 'skills/auto-drew-setup', ignore=shutil.ignore_patterns('__pycache__'))
        self.assertEqual(self.run_setup('--global').returncode, 0)
        script = self.home / '.agents/skills/auto-drew-setup/scripts/setup.sh'
        result = subprocess.run(['bash', str(script), '--project', str(self.project), '--agent', 'codex',
                                 '--lock', str(self.lock)], cwd=self.project, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f'entry skills not installed: agent-eval, auto-drew, auto-drew-setup. Install them first: '
                      f'npx --yes skills@{setup.CLI_VERSION} add andrewmccall/skills', result.stderr)

    def test_repeated_agent_installs_once_and_verifies_each(self):
        result = self.run_setup('--global', '--agent', 'codex', '--agent', 'claude-code')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.calls('add')), 4)
        self.assertTrue(all(self.agents(call) == ['codex', 'claude-code'] for call in self.calls('add')))
        self.assertEqual([self.agents(call) for call in self.calls('list')], [['codex'], ['claude-code']])

    def test_packaged_script_runs_outside_repository(self):
        installed = self.root / 'installed setup'
        shutil.copytree(SKILL, installed, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        result = self.run_setup('--project', str(self.project), script=installed / 'scripts/setup.sh')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.project / '.agents/skills/auto-drew/SKILL.md').is_file())
        self.assertTrue((self.project / '.agents/skills/diagram-design/SKILL.md').is_file())

    def test_dry_run_prints_pinned_commands_without_calling_installer(self):
        result = self.run_setup('--global', '--dry-run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'skills@{setup.CLI_VERSION} add', result.stdout)
        self.assertIn(f'@{self.locked()[str(self.diagram)]["commit"]}', result.stdout)
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.home / '.agents').exists())

    def test_noninteractive_scope_is_required_and_conflicts_are_rejected(self):
        result = self.run_setup()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Choose local or global setup', result.stderr)
        result = self.run_setup('--global', '--project', str(self.project))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_interactive_choice_selects_global_or_default_local(self):
        args = type('Args', (), {'global_scope': False, 'project': None})()
        with patch.object(setup.sys.stdin, 'isatty', return_value=True), patch('builtins.input', return_value='2'):
            self.assertEqual(setup.choose_scope(args), (True, Path.cwd()))
        with patch.object(setup.sys.stdin, 'isatty', return_value=True), patch('builtins.input', return_value=''):
            self.assertEqual(setup.choose_scope(args), (False, Path.cwd()))

    def test_cli_failure_stops_before_later_sources(self):
        result = self.run_setup('--global', env={**self.env, 'AUTO_DREW_TEST_FAIL': '1'})
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.calls()), 1)
        self.assertFalse((self.home / '.agents').exists())


class LockTests(unittest.TestCase):
    def test_content_hash_matches_the_cli_test_vectors(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self.assertEqual(setup.content_hash(folder),
                             'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855')
            (folder / 'SKILL.md').write_text('a\n')
            (folder / 'docs').mkdir()
            (folder / 'docs/b.md').write_text('b\n')
            (folder / 'metadata.json').write_text('{}')
            self.assertEqual(setup.content_hash(folder),
                             'b22c4d22aa319d2924312fa18fcbfedc88fa89c74dbd8f298c683e1caf7b7f24')

    def test_committed_lock_pins_every_route_and_nothing_unrouted(self):
        lock = json.loads(setup.LOCK.read_text())['sources']
        pinned = {name: entry for entry in lock.values() for name in entry['skills']}
        args = type('Args', (), {'source': None})()
        routed = setup.routes(args)
        self.assertLessEqual(routed, pinned.keys())
        extras = {'create-verification-skill', 'maintain-verification-skill', 'handoff', 'sharpen', 'show-me-your-work'}
        self.assertLessEqual(extras, routed)
        for source, entry in lock.items():
            self.assertRegex(source, r'^[\w.-]+/[\w.-]+$')
            self.assertRegex(entry['commit'], '^[0-9a-f]{40}$')
            for name, skill in entry['skills'].items():
                self.assertRegex(skill['skillFolderHash'], '^[0-9a-f]{40}$', name)
                self.assertRegex(skill['computedHash'], '^[0-9a-f]{64}$', name)

    def test_validation_rejects_a_blocked_lock(self):
        spec = importlib.util.spec_from_file_location('validate', ROOT / 'scripts/validate-engineering.py')
        validate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(validate)
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            shutil.copytree(SKILL.parent / 'auto-drew', source / 'auto-drew')
            (source / 'auto-drew-setup').mkdir()
            lock = json.loads(setup.LOCK.read_text())
            (source / 'auto-drew-setup/upstreams.lock.json').write_text(json.dumps(lock))
            validate.indexed_matches_lock(source)
            lock['blocked'] = {'unindexed': ['principle-new'], 'missing': []}
            (source / 'auto-drew-setup/upstreams.lock.json').write_text(json.dumps(lock))
            with self.assertRaisesRegex(ValueError, 'blocked until auto-drew routes change'):
                validate.indexed_matches_lock(source)

    def test_install_docs_pin_the_cli_and_track_main(self):
        for doc in ('README.md', 'docs/installation.md', 'docs/engineering.md'):
            text = (ROOT / doc).read_text()
            commands = re.findall(r'npx skills(@\S+)? [a-z]', text)
            self.assertTrue(commands, doc)
            self.assertEqual(set(commands) - {'@<version>'}, {f'@{setup.CLI_VERSION}'}, doc)
            self.assertNotRegex(text, r'andrewmccall/skills@', doc)

    def test_cli_version_is_pinned_in_one_place(self):
        self.assertRegex(setup.CLI_VERSION, r'^\d+\.\d+\.\d+$')
        self.assertEqual(setup.CLI, ('npx', '--yes', f'skills@{setup.CLI_VERSION}'))
        for path in SKILL.rglob('*'):
            if path.is_file() and path.suffix in {'.py', '.md', '.sh'}:
                self.assertNotIn('@latest', path.read_text(), path)
                self.assertEqual(path.read_text().count(setup.CLI_VERSION), int(path.name == 'setup.py'), path)


if __name__ == '__main__':
    unittest.main()
