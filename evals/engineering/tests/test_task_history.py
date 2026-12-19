import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / 'skills/engineering/auto-drew'
EVAL = ROOT / 'skills/engineering/agent-eval'
SUITES = Path(__file__).resolve().parents[1] / 'suites'
CATALOGUE = Path(__file__).resolve().parents[3] / 'skills/engineering/auto-drew/eval/catalogue.json'
sys.path.insert(0, str(EVAL / 'scripts'))
from session import read_history, prepare, review_directory

spec = importlib.util.spec_from_file_location('task_history', CORE / 'scripts/task.py')
task = importlib.util.module_from_spec(spec)
spec.loader.exec_module(task)
CASE = {'id': 'rubric', 'outcome_criteria': ['behaviour']}


class TaskHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / 'project'
        self.project.mkdir()
        self.store = self.root / 'store'
        self.raw = self.root / 'session.jsonl'
        self.raw.write_text('{"type":"thread.started","thread_id":"first"}\n')
        self.todo = self.project / 'TODO.md'
        self.todo.write_text('# Task: behaviour\n- [ ] Verify behaviour\n')

    def checkpoint(self, todo=None, raw=None, task_id='behaviour', **kwargs):
        return task.checkpoint(todo or self.todo, raw or self.raw, 'exec',
                               self.project, task_id, 'Verified slice', self.store, **kwargs)

    def test_task_continues_across_sessions_with_original_versions_and_times(self):
        first = self.checkpoint(from_line=1)
        self.todo.write_text(self.todo.read_text().replace('[ ]', '[x]') + '\nEvidence: regression passed\n')
        next_session = self.root / 'next.jsonl'
        next_session.write_text('{"type":"thread.started","thread_id":"second"}\n')
        second = self.checkpoint(raw=next_session)
        self.assertEqual(first['history'], second['history'])
        history = read_history(Path(first['history']))
        packet, obs = prepare([], None, CASE, 'test', history=history)
        self.assertEqual(len(packet['sources']), 2)
        self.assertEqual(len(packet['todo_snapshots']), 2)
        self.assertIn('[ ]', packet['todo_snapshots'][0]['text'])
        self.assertIn('[x]', packet['todo_snapshots'][1]['text'])
        self.assertNotEqual(packet['todo_snapshots'][0]['captured_at'], packet['todo_snapshots'][1]['captured_at'])
        self.assertEqual(len(list(Path(first['history']).parent.glob('todo/*.md'))), 2)
        self.assertIn('`first`', self.todo.read_text())
        self.assertIn('`second`', self.todo.read_text())
        self.assertFalse(obs['complete'])
        self.assertFalse(any(obs['coverage'].values()))
        self.assertEqual(packet['gaps'], [])

    def test_claude_session_identity_links_and_reloads(self):
        raw = self.root / 'claude.jsonl'
        raw.write_text('{"type":"permission-mode","sessionId":"claude-id"}\n'
                       '{"type":"user","sessionId":"claude-id","uuid":"u","message":{"role":"user","content":"Go"}}\n')
        result = task.checkpoint(self.todo, raw, 'claude', self.project, 'behaviour', 'Started', self.store)
        self.assertEqual(result['session_id'], 'claude-id')
        self.assertIn('(claude)', self.todo.read_text())
        packet, _ = prepare([], None, CASE, 'test', history=read_history(Path(result['history'])))
        self.assertEqual(packet['sources'][0]['format'], 'claude')
        self.assertEqual(packet['gaps'], [])
        empty = self.root / 'empty.jsonl'
        empty.write_text('{"type":"user","message":{"role":"user","content":"Go"}}\n')
        with self.assertRaises(ValueError):
            task.session_identity(empty, 'claude')

    def test_copilot_session_identity_links_and_reloads(self):
        raw = self.root / 'events.jsonl'
        raw.write_text('{"type":"session.start","data":{"sessionId":"copilot-id","copilotVersion":"1.0.0"},"id":"a","parentId":null}\n'
                       '{"type":"user.message","data":{"content":"Go"},"id":"b","parentId":"a"}\n')
        result = task.checkpoint(self.todo, raw, 'copilot', self.project, 'behaviour', 'Started', self.store)
        self.assertEqual(result['session_id'], 'copilot-id')
        self.assertIn('(copilot)', self.todo.read_text())
        packet, _ = prepare([], None, CASE, 'test', history=read_history(Path(result['history'])))
        self.assertEqual(packet['sources'][0]['format'], 'copilot')
        self.assertEqual(packet['gaps'], [])
        for text in ('{"type":"user.message","data":{"content":"Go"}}\n', '{"type":"session.start","data":{}}\n'):
            bad = self.root / 'bad.jsonl'
            bad.write_text(text)
            with self.assertRaises(ValueError):
                task.session_identity(bad, 'copilot')

    def test_several_tasks_share_session_without_merging_or_clearing_todos(self):
        old = self.checkpoint()
        old_bytes = self.todo.read_bytes()
        other = self.project / 'OTHER.md'
        other.write_text('# Task: unrelated\n- [ ] Still unfinished\n')
        fresh = self.checkpoint(todo=other, task_id='unrelated')
        self.assertNotEqual(old['history'], fresh['history'])
        self.assertEqual(self.todo.read_bytes(), old_bytes)
        packet, _ = prepare([self.raw], 'exec', CASE, 'test', history=read_history(Path(fresh['history'])))
        self.assertEqual(len(packet['sources']), 1)
        self.assertEqual(len(packet['todo_snapshots']), 1)
        self.assertIn('Still unfinished', packet['todo_snapshots'][0]['text'])
        self.assertNotIn('Verify behaviour', json.dumps(packet['todo_snapshots']))

    def test_stale_task_or_history_binding_cannot_be_silently_reused(self):
        self.checkpoint()
        before = self.todo.read_bytes()
        with self.assertRaisesRegex(ValueError, 'another task'):
            self.checkpoint(task_id='unrelated')
        with self.assertRaisesRegex(ValueError, 'another history'):
            task.checkpoint(self.todo, self.raw, 'exec', self.project, 'behaviour', 'slice', self.root / 'different')
        self.assertEqual(self.todo.read_bytes(), before)

    def test_repeated_state_reuses_copy_but_keeps_boundary_records_and_source_untouched(self):
        before = self.raw.read_bytes()
        first = self.checkpoint()
        second = self.checkpoint()
        self.assertEqual(first['snapshot'], second['snapshot'])
        self.assertEqual(len(read_history(Path(first['history']))['records']), 2)
        self.assertEqual(self.raw.read_bytes(), before)

    def test_missing_sources_and_snapshots_are_gaps_not_success(self):
        result = self.checkpoint()
        self.raw.unlink()
        Path(result['snapshot']).unlink()
        packet, obs = prepare([], None, CASE, 'test', history=read_history(Path(result['history'])))
        self.assertEqual(len(packet['gaps']), 2)
        self.assertEqual(packet['sources'], [])
        self.assertFalse(obs['complete'])
        self.assertFalse(any(obs['coverage'].values()))

    def test_snapshot_corruption_mixed_history_and_escaping_path_rejected(self):
        result = self.checkpoint()
        history_path = Path(result['history'])
        original = history_path.read_text()
        row = json.loads(original)
        row['task_id'] = 'other'
        history_path.write_text(original + json.dumps(row) + '\n')
        with self.assertRaisesRegex(ValueError, 'mixes'):
            read_history(history_path)
        row = json.loads(original)
        row['snapshot']['path'] = '../outside.md'
        history_path.write_text(json.dumps(row) + '\n')
        with self.assertRaisesRegex(ValueError, 'snapshot reference'):
            read_history(history_path)
        history_path.write_text(original)
        Path(result['snapshot']).write_text('Altered')
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            read_history(history_path)

    def test_session_identity_change_rejected_and_shortened_log_reported(self):
        self.raw.write_text(self.raw.read_text() + '{"type":"turn.completed"}\n')
        result = self.checkpoint(from_line=2)
        history = read_history(Path(result['history']))
        self.raw.write_text('{"type":"thread.started","thread_id":"first"}\n')
        packet, _ = prepare([], None, CASE, 'test', history=history)
        self.assertIn('shorter', packet['gaps'][0])
        self.raw.write_text('{"type":"thread.started","thread_id":"wrong"}\n')
        with self.assertRaisesRegex(ValueError, 'identity/format mismatch'):
            prepare([], None, CASE, 'test', history=history)

    def test_worktree_and_main_checkout_share_one_project_and_history(self):
        def git(*args):
            subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', *args],
                           check=True, capture_output=True)
        main = self.root / 'repo'
        git('init', '-q', str(main))
        git('-C', str(main), 'commit', '--allow-empty', '-qm', 'init')
        worktree = self.root / 'agent-worktree'
        git('-C', str(main), 'worktree', 'add', '-q', str(worktree))
        (worktree / 'sub').mkdir()
        self.assertEqual(task.project_identity(worktree), main.resolve())
        self.assertEqual(task.project_identity(worktree / 'sub'), main.resolve() / 'sub')
        self.assertEqual(task.task_directory(worktree, 'behaviour', self.store),
                         task.task_directory(main, 'behaviour', self.store))
        self.assertEqual(review_directory(worktree, 'behaviour', 'run', self.store).parent,
                         task.task_directory(main, 'behaviour', self.store))
        todo = worktree / 'TODO.md'
        todo.write_text('# Task: behaviour\n')
        from_worktree = task.checkpoint(todo, self.raw, 'exec', worktree, 'behaviour', 'Slice', self.store)
        from_main = task.checkpoint(self.todo, self.raw, 'exec', main, 'behaviour', 'Slice', self.store)
        self.assertEqual(from_worktree['history'], from_main['history'])
        history = read_history(Path(from_main['history']))
        self.assertEqual({r['project'] for r in history['records']}, {str(main.resolve())})
        script = EVAL / 'scripts/session.py'
        result = subprocess.run([sys.executable, str(script), '--history', from_main['history'],
                                 '--suite', str(SUITES / 'scenarios.json'), '--case-id', 'queue-walkthrough', '--label', 'review',
                                 '--store', self.store, '--project', worktree],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_installed_helpers_run_from_another_project_with_task_not_case_layout(self):
        installed = self.root / 'installed'
        for source in [CORE, EVAL]:
            shutil.copytree(source, installed / source.name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        other_project = self.root / 'other-project'
        other_project.mkdir()
        def run(script, *args):
            return subprocess.run([sys.executable, str(installed / script), *map(str, args)],
                                  cwd=other_project, capture_output=True, text=True)
        result = run('auto-drew/scripts/task.py', '--todo', self.todo, '--session', self.raw,
                     '--format', 'exec', '--project', self.project, '--task-id', 'behaviour',
                     '--reason', 'verified', '--store', self.store)
        self.assertEqual(result.returncode, 0, result.stderr)
        history = Path(json.loads(result.stdout)['history'])
        args = ['--history', history, '--suite', str(SUITES / 'scenarios.json'), '--case-id', 'queue-walkthrough', '--label', 'review', '--store', self.store]
        result = run('agent-eval/scripts/session.py', *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        packets = list(history.parent.glob('*/evidence.json'))
        self.assertEqual(len(packets), 1)
        self.assertEqual(json.loads(packets[0].read_text())['project'], str(self.project.resolve()))
        self.assertEqual(list(other_project.iterdir()), [])
        result = run('agent-eval/scripts/session.py', *args, '--project', other_project)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('does not match', result.stderr)
        self.assertEqual(task.task_directory(self.project, 'behaviour', self.store),
                         review_directory(self.project, 'behaviour', 'run', self.store).parent)


def git(*args, cwd=None):
    return subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                           '-c', 'init.defaultBranch=main', *map(str, args)],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout


class StoreHygieneTests(unittest.TestCase):
    """The store is private and reports its pile-up, the TODO's Git state is reported quietly, and --residue only lists."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / 'repo'
        git('init', '-q', self.repo)
        git('-C', self.repo, 'commit', '--allow-empty', '-qm', 'init')
        self.folder = self.repo / '.engineering/tasks/behaviour'
        self.folder.mkdir(parents=True)
        self.todo = self.folder / 'TODO.md'
        self.todo.write_text('# Task: behaviour\n')
        self.raw = self.root / 'session.jsonl'
        self.raw.write_text('{"type":"thread.started","thread_id":"first"}\n')
        self.store = self.root / 'home/.agent/auto-drew'

    def checkpoint(self):
        return task.checkpoint(self.todo, self.raw, 'exec', self.repo, 'behaviour', 'Slice', self.store)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(CORE / 'scripts/task.py'), *map(str, args)],
                              capture_output=True, text=True)

    def test_todo_names_home_paths_with_a_tilde_and_accepts_older_absolute_ones(self):
        from unittest import mock
        with mock.patch.object(Path, 'home', return_value=self.root):
            result = self.checkpoint()
            text = self.todo.read_text()
            self.assertIn('Task history: [history.jsonl](<~/', text)
            self.assertIn('[session](<~/session.jsonl>)', text)
            self.assertNotIn(str(self.root), text)
            self.checkpoint()
            self.assertEqual(self.todo.read_text().count('[session]('), 1)
        absolute = self.root / 'other-todo.md'
        absolute.write_text(f"Task history: [history.jsonl](<{result['history']}>)\n## Sessions\n"
                            f"- `first`: [session](<{self.raw.resolve()}>) (exec)\n# Task: behaviour\n")
        with mock.patch.object(Path, 'home', return_value=self.root):
            task.checkpoint(absolute, self.raw, 'exec', self.repo, 'behaviour', 'Slice', self.store)
        self.assertEqual(absolute.read_text().count('[session]('), 1)

    def test_store_directories_and_history_files_are_private(self):
        result = self.checkpoint()
        history = Path(result['history'])
        mode = lambda path: oct(path.stat().st_mode & 0o777)
        for directory in [self.root / 'home/.agent', self.store, history.parent.parent, history.parent,
                          Path(result['snapshot']).parent]:
            self.assertEqual(mode(directory), '0o700', directory)
        self.assertEqual(mode(history), '0o600')
        self.assertEqual(mode(Path(result['snapshot'])), '0o600')
        self.assertEqual(mode(self.root / 'home'), oct((self.root / 'home').stat().st_mode & 0o777))
        self.checkpoint()
        self.assertEqual(mode(history), '0o600')

    def test_todo_state_is_reported_without_a_warning(self):
        """Task state may be committed with the work: evaluations read it from branches. No note discourages it."""
        args = ('--todo', self.todo, '--session', self.raw, '--format', 'exec', '--project', self.repo,
                '--task-id', 'behaviour', '--reason', 'Slice', '--store', self.store)
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertEqual({k: v for k, v in json.loads(result.stdout).items() if k.startswith('todo_')},
                         {'todo_tracked': False, 'todo_ignored': False})
        (self.repo / '.gitignore').write_text('.engineering/\n')
        self.assertEqual({k: v for k, v in self.checkpoint().items() if k.startswith('todo_')},
                         {'todo_tracked': False, 'todo_ignored': True})
        git('-C', self.repo, 'add', '-f', self.todo)
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)['todo_tracked'])
        self.assertEqual(result.stderr, '')
        outside = self.root / 'loose'
        outside.mkdir()
        (outside / 'TODO.md').write_text('# Task: behaviour\n')
        loose = task.checkpoint(outside / 'TODO.md', self.raw, 'exec', outside, 'behaviour', 'Slice', self.root / 'other')
        self.assertEqual((loose['todo_tracked'], loose['todo_ignored']), (None, None))

    def finished_task(self, task_id, done=True, scored=False):
        folder = self.repo / '.engineering/tasks' / task_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'TODO.md').write_text(f'# Task: {task_id}\n\n- [{"x" if done else " "}] Slice\n')
        result = task.checkpoint(folder / 'TODO.md', self.raw, 'exec', self.repo, task_id, 'Slice', self.store)
        if scored:
            review = Path(result['history']).parent / 'review-20261201T000000Z'
            review.mkdir()
            (review / 'score.json').write_text('{"cases": []}')
        return result

    def test_store_pile_up_counts_finished_unevaluated_tasks(self):
        self.finished_task('done-one')
        self.finished_task('still-open', done=False)
        self.finished_task('reviewed', scored=True)
        usage = self.finished_task('done-two')['store']
        self.assertEqual(usage['tasks'], 4)
        self.assertEqual(sorted(usage['unevaluated_finished']), ['done-one', 'done-two'])
        self.assertEqual(usage['thresholds'], {'unevaluated_finished': 10, 'megabytes': 500})
        self.assertFalse(usage['pile_up'])
        self.assertEqual(usage['directory'], str(task.project_directory(self.repo, self.store)))
        self.assertGreater(usage['bytes'], 0)
        args = ('--todo', self.todo, '--session', self.raw, '--format', 'exec', '--project', self.repo,
                '--task-id', 'behaviour', '--reason', 'Slice', '--store', self.store)
        quiet = self.cli(*args, '--warn-unevaluated', '3')
        self.assertEqual((quiet.returncode, quiet.stderr), (0, ''))
        self.assertFalse(json.loads(quiet.stdout)['store']['pile_up'])
        piled = self.cli(*args, '--warn-unevaluated', '2')
        self.assertEqual(piled.returncode, 0, piled.stderr)
        self.assertTrue(json.loads(piled.stdout)['store']['pile_up'])
        self.assertEqual(len(piled.stderr.strip().splitlines()), 1)
        self.assertIn('2 finished tasks have no evaluation', piled.stderr)
        self.assertIn('suggest an agent-eval review', piled.stderr)
        self.assertIn('once they agree', piled.stderr)
        big = self.cli(*args, '--warn-mb', '0.0001')
        self.assertEqual(big.returncode, 0, big.stderr)
        self.assertIn('MB for this project', big.stderr)
        residue = self.cli('--residue', '--project', self.repo, '--store', self.store, '--warn-unevaluated', '2')
        self.assertEqual(residue.returncode, 0, residue.stderr)
        self.assertEqual(json.loads(residue.stdout)['store']['unevaluated_finished_count'], 2)
        self.assertIn('piled up', residue.stderr)
        self.assertEqual(self.cli(*args, '--warn-unevaluated', '0').returncode, 2)

    def test_an_unreadable_task_history_never_fails_a_checkpoint(self):
        self.finished_task('done-one')
        history = task.task_directory(self.repo, 'done-one', self.store) / 'history.jsonl'
        history.write_text('not json\n')
        result = self.checkpoint()
        self.assertIn('store', result)
        self.assertFalse(result['store']['pile_up'])
        self.assertEqual(result['store']['unevaluated_finished'], [])

    def residue_fixture(self):
        repo = self.repo
        git('-C', repo, 'branch', 'merged-work')
        git('-C', repo, 'checkout', '-qb', 'unmerged-work')
        git('-C', repo, 'commit', '--allow-empty', '-qm', 'more')
        git('-C', repo, 'checkout', '-q', 'main')
        git('-C', repo, 'branch', 'orphaned')
        git('-C', repo, 'config', 'remote.origin.url', str(self.root / 'nowhere'))
        git('-C', repo, 'config', 'remote.origin.fetch', '+refs/heads/*:refs/remotes/origin/*')
        git('-C', repo, 'config', 'branch.orphaned.remote', 'origin')
        git('-C', repo, 'config', 'branch.orphaned.merge', 'refs/heads/orphaned')
        dirty = self.root / 'dirty-worktree'
        git('-C', repo, 'worktree', 'add', '-q', dirty, 'unmerged-work')
        (dirty / 'scratch.txt').write_text('scratch')
        held = self.root / 'locked-worktree'
        git('-C', repo, 'worktree', 'add', '-q', '--detach', held)
        git('-C', repo, 'worktree', 'lock', '--reason', 'another task', held)
        (self.folder / 'run.log').write_text('task output')
        (repo / 'stray.txt').write_text('stray')
        (repo / 'stash-me.txt').write_text('x')
        git('-C', repo, 'stash', 'push', '-qum', 'tagged')
        (repo / 'stray.txt').write_text('stray')
        return dirty, held

    def test_residue_lists_candidates_and_removes_nothing(self):
        dirty, held = self.residue_fixture()
        before = (git('-C', self.repo, 'worktree', 'list', '--porcelain'), git('-C', self.repo, 'branch', '-a'),
                  git('-C', self.repo, 'status', '--porcelain', '-uall'), git('-C', self.repo, 'stash', 'list'))
        result = self.cli('--residue', '--project', self.repo, '--todo', self.todo)
        self.assertEqual(result.returncode, 0, result.stderr)
        found = json.loads(result.stdout)
        self.assertEqual(found['checkout'], str(self.repo.resolve()))
        self.assertEqual(found['default_branch'], 'main')
        worktrees = {Path(w['path']).name: w for w in found['worktrees']}
        self.assertEqual(set(worktrees), {'dirty-worktree', 'locked-worktree'})
        self.assertEqual((worktrees['dirty-worktree']['branch'], worktrees['dirty-worktree']['state'],
                          worktrees['dirty-worktree']['locked']), ('unmerged-work', 'dirty', False))
        self.assertEqual((worktrees['locked-worktree']['branch'], worktrees['locked-worktree']['state'],
                          worktrees['locked-worktree']['locked'], worktrees['locked-worktree']['lock_reason']),
                         (None, 'clean', True, 'another task'))
        branches = {b['name']: b['reasons'] for b in found['branches']}
        self.assertEqual(branches, {'merged-work': ['merged'], 'orphaned': ['merged', 'upstream gone']})
        self.assertEqual(found['untracked'], ['stray.txt'])
        self.assertEqual(found['untracked_count'], 1)
        self.assertEqual(found['stashes'], 1)
        after = (git('-C', self.repo, 'worktree', 'list', '--porcelain'), git('-C', self.repo, 'branch', '-a'),
                 git('-C', self.repo, 'status', '--porcelain', '-uall'), git('-C', self.repo, 'stash', 'list'))
        self.assertEqual(before, after)
        without_task = json.loads(self.cli('--residue', '--project', dirty).stdout)
        self.assertEqual(without_task['checkout'], str(dirty.resolve()))
        self.assertTrue(next(w for w in without_task['worktrees'] if w['path'] == str(dirty))['current'])
        self.assertEqual(without_task['untracked'], ['scratch.txt'])

    def test_residue_outside_a_checkout_is_refused(self):
        result = self.cli('--residue', '--project', self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn('not in a Git checkout', result.stderr)

    def test_checkpoint_without_its_arguments_names_them(self):
        result = self.cli('--todo', self.todo)
        self.assertEqual(result.returncode, 2)
        self.assertIn('--session, --task-id, --reason', result.stderr)

    def test_repository_configuration_runs_no_program(self):
        marker = self.root / 'ran'
        program = self.root / 'program.sh'
        program.write_text(f'#!/bin/sh\necho "$0 $*" >> {marker}\nexit 0\n')
        program.chmod(0o755)
        (self.repo / 'tracked.txt').write_text('same size\n')
        (self.repo / '.gitattributes').write_text('* filter=a=b diff=shown\n')
        git('-C', self.repo, 'add', '.')
        git('-C', self.repo, 'commit', '-qm', 'tracked')
        other = self.root / 'other'
        git('-C', self.repo, 'worktree', 'add', '-q', '--detach', other)
        hooks = self.root / 'hooks'
        hooks.mkdir()
        for name in ['post-checkout', 'pre-commit', 'reference-transaction', 'post-index-change']:
            shutil.copy(program, hooks / name)
        for key, value in [('core.fsmonitor', program), ('core.hooksPath', hooks), ('filter.a=b.clean', program),
                           ('filter.a=b.required', 'true'), ('diff.shown.textconv', program), ('core.pager', program)]:
            git('-C', self.repo, 'config', key, value)
        os.utime(other / 'tracked.txt', (1, 1))
        subprocess.run(['git', '-C', str(other), '-c', 'core.fsmonitor=false', 'status', '--porcelain'],
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
        self.assertTrue(marker.exists(), 'the fixture must run a filter under plain git status')
        marker.unlink()
        subprocess.run(['git', '-C', str(other), 'status', '--porcelain'], capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=30)
        self.assertTrue(marker.exists(), 'the fixture must run the file-system monitor under plain git status')
        marker.unlink()
        os.utime(other / 'tracked.txt', (2, 2))
        result = self.cli('--residue', '--project', self.repo, '--todo', self.todo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['worktrees'][0]['state'], 'clean')
        self.assertEqual(self.checkpoint()['todo_ignored'], False)
        self.assertEqual(task.project_identity(self.repo), self.repo.resolve())
        self.assertFalse(marker.exists(), marker.read_text() if marker.exists() else '')


if __name__ == '__main__':
    unittest.main()
