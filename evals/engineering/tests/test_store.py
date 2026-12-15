"""agent-eval's store.py: what the private store holds, and what a scored review no longer needs.

Every store here is synthetic and temporary. Nothing expires by age: an item is removable only when a score report
cites its run or a ledger verdict releases its experiment, and cleanup deletes only with --delete.
"""
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / 'skills/engineering/agent-eval/scripts'
spec = importlib.util.spec_from_file_location('agent_eval_store', SCRIPTS / 'store.py')
store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(store)
task_spec = importlib.util.spec_from_file_location('task_for_store', ROOT / 'skills/engineering/auto-drew/scripts/task.py')
task = importlib.util.module_from_spec(task_spec)
task_spec.loader.exec_module(task)

KEPT = ('score.json', 'report.md', 'review.md', 'observation.json', 'evidence.json', 'proposal.json', 'probes.json',
        'ledger.jsonl', 'sessions.jsonl', 'history.jsonl')


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value))
    return path


def files(root):
    """Every file and link under root with its bytes' digest: what a listing must leave unchanged."""
    out = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            out[str(path.relative_to(root))] = 'link:' + str(path.readlink())
        elif path.is_file():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class StoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.store = self.root / 'store'
        self.project = self.store / 'project-1234'
        self.outside = self.root / 'outside'
        write(self.outside / 'precious.txt', 'not the store\'s')
        self.ledger_lines = []

    # --- fixtures ------------------------------------------------------------------------------------------------

    def adapter_run(self, run):
        write(run / 'observation.json', {'case_id': 'c1', 'provenance': f'adapter:codex:{run}'})
        for name in ('stdout.txt', 'stderr.txt', 'session.jsonl', 'rollout.jsonl'):
            write(run / name, 'x' * 100)
        write(run / 'workspace' / 'app.py', 'print(1)\n')
        write(run / 'workspace' / 'score.json', '{"cases": []}')  # the agent's own file, not the store's record
        write(run / 'home' / '.codex' / 'config.toml', '')
        return run

    def review(self, run, provenance, scored=True):
        write(run / 'evidence.json', {'project': '/project', 'sources': []})
        write(run / 'observation.json', {'case_id': 'c1', 'label': run.name, 'provenance': provenance})
        if scored:
            write(run / 'score.json', {'cases': [{'id': 'c1', 'provenance': provenance}]})
            write(run / 'report.md', '# report\n')
            write(run / 'review.md', '# review\n')
        return run

    def proposal(self, path, text, decided):
        write(path, text)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        rule = {'skill': 'alpha', 'surface': 'body'}
        self.ledger_lines.append({'schema_version': 1, 'type': 'registration', 'recorded_at': '2026-12-01T00:00:00+00:00',
                                  'proposal_sha256': digest, 'skill': 'alpha', 'surface': 'body', 'decision_rule': rule})
        if decided:
            self.ledger_lines.append({'schema_version': 1, 'type': 'verdict', 'recorded_at': '2026-12-02T00:00:00+00:00',
                                      'proposal_sha256': digest, 'skill': 'alpha', 'surface': 'body', 'verdict': 'keep',
                                      'gate': 'no gate'})

    def full_store(self):
        scored = self.project / 'scored-task'
        write(scored / 'history.jsonl', '{}\n')
        write(scored / 'todo' / ('a' * 64 + '.md'), '# Task\n')
        copy = write(scored / 'copies' / 'transcript.jsonl', '{"type":"session_meta"}\n')
        self.review(scored / 'review-1', f'session-review:{copy}')
        run = self.adapter_run(scored / 'runs' / 'abc123')
        write(scored / 'runs-score.json', {'cases': [{'id': 'c1', 'provenance': f'adapter:codex:{run}'}]})
        # A blind packet, unpacked beside it, every restored run scored.
        blind = scored / 'blind'
        for identity, label in (('A', 'baseline'), ('B', 'candidate')):
            judged = {'case_id': 'c1', 'label': identity, 'provenance': f'session-review:/sessions/{label}.jsonl',
                      'outcome': {'works': {'passed': True, 'evidence': ['x']}}}
            write(blind / 'packet' / identity / 'observation.json', judged)
            write(blind / 'packet' / identity / 'evidence.json', {'sources': [], 'bulk': 'y' * 500})
            write(scored / 'judged' / label / 'observation.json', {**judged, 'label': label})
        write(blind / 'key.json', {'schema_version': 1, 'case_id': 'c1', 'runs': {
            'A': {'label': 'baseline', 'source': '/s/baseline', 'role': 'run'},
            'B': {'label': 'candidate', 'source': '/s/candidate', 'role': 'run'}}})
        write(scored / 'judged' / 'score.json', {'cases': [
            {'id': 'c1', 'provenance': f'session-review:/sessions/{label}.jsonl'} for label in ('baseline', 'candidate')]})
        write(scored / 'judged' / 'probes.json', {'controls': []})

        # Unevaluated: a capture nobody scored, a session copy only an unscored review cites.
        open_ = self.project / 'open-task'
        write(open_ / 'history.jsonl', '{}\n')
        self.adapter_run(open_ / 'runs' / 'def456')
        loose = write(open_ / 'copies' / 'transcript.jsonl', '{}\n')
        self.review(open_ / 'review-1', f'session-review:{loose}', scored=False)

        # A session copy a scored review cites in another task, but an unscored review here still needs.
        shared = write(self.project / 'shared-task' / 'copies' / 'shared.jsonl', '{}\n')
        self.review(self.project / 'shared-task' / 'review-1', f'session-review:{shared}', scored=False)
        self.review(scored / 'review-2', f'session-review:{shared}')

        # Experiments: a decided and an undecided proposer packet; an ablation with one decided arm of two.
        for name, decided in (('decided', True), ('open', False)):
            packet = self.project / 'proposals' / name
            write(packet / 'manifest.json', {'id': name})
            write(packet / 'base' / 'SKILL.md', 'skill')
            write(packet / 'agent' / 'cases' / 'c1' / 'session.jsonl', 'raw evidence')
            self.adapter_run(packet / 'runs' / 'run1')
            self.proposal(packet / 'proposal.json', json.dumps({'decision': 'change', 'name': name}), decided)
            write(packet / 'change.diff', 'diff')
        ablation = self.project / 'ablations' / 'ab1'
        write(ablation / 'manifest.json', {'rules': []})
        write(ablation / 'with' / 'alpha' / 'SKILL.md', 'with')
        for arm, decided in (('r1', True), ('r2', False)):
            write(ablation / 'rules' / arm / 'without' / 'alpha' / 'SKILL.md', 'without')
            self.proposal(ablation / 'rules' / arm / 'proposal.json', json.dumps({'arm': arm}), decided)
        write(self.store / 'ledger.jsonl', ''.join(json.dumps(line) + '\n' for line in self.ledger_lines))
        write(self.store / 'sessions.jsonl', '{}\n')
        write(self.store / 'cycles' / '2026-12-14' / 'digest.md', '# digest\n')
        return scored, open_

    def cli(self, *args):
        return subprocess.run([sys.executable, '-B', str(SCRIPTS / 'store.py'), '--store', str(self.store), *map(str, args)],
                              capture_output=True, text=True)

    def digest(self, *args):
        return json.loads(self.cli('cleanup', *args, '--json').stdout)['digest']

    def removable(self):
        return {Path(item['path']).relative_to(self.store).as_posix()
                for item in store.cleanup(self.store)['items']}

    # --- tests ---------------------------------------------------------------------------------------------------

    def test_cleanup_lists_only_what_scored_reviews_and_verdicts_release(self):
        self.full_store()
        run = 'project-1234/scored-task/runs/abc123/'
        self.assertEqual(self.removable(), {
            *(run + name for name in ('home', 'rollout.jsonl', 'session.jsonl', 'stderr.txt', 'stdout.txt', 'workspace')),
            'project-1234/scored-task/copies/transcript.jsonl',
            'project-1234/scored-task/blind/packet',
            'project-1234/proposals/decided/base', 'project-1234/proposals/decided/agent',
            *('project-1234/proposals/decided/runs/run1/' + name
              for name in ('home', 'rollout.jsonl', 'session.jsonl', 'stderr.txt', 'stdout.txt', 'workspace')),
            'project-1234/ablations/ab1/rules/r1/without'})

    def test_listing_deletes_nothing(self):
        self.full_store()
        before = files(self.root)
        result = self.cli('cleanup')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Nothing was deleted', result.stdout)
        self.assertIn('--delete', result.stdout)
        listed = json.loads(self.cli('cleanup', '--json').stdout)
        self.assertFalse(listed['deleted'])
        self.assertTrue(listed['items'])
        self.assertEqual(files(self.root), before)

    def test_delete_removes_the_listing_and_keeps_records_unevaluated_work_and_the_outside(self):
        scored, open_ = self.full_store()
        before = files(self.root)
        listed = self.removable()
        result = self.cli('cleanup', '--delete', '--expect', self.digest())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for relative in listed:
            self.assertFalse((self.store / relative).exists(), relative)
        after = files(self.root)
        gone = {path for path in before if path not in after}
        self.assertTrue(all(any(path.startswith('store/' + relative) for relative in listed) for path in gone), gone)
        for path in before:
            if Path(path).name in KEPT and not any(path.startswith('store/' + r + '/') for r in listed):
                self.assertEqual(after.get(path), before[path], path)
        # Records, unevaluated tasks and everything outside the store are untouched.
        self.assertEqual({p: d for p, d in after.items() if p.startswith('store/project-1234/open-task')},
                         {p: d for p, d in before.items() if p.startswith('store/project-1234/open-task')})
        self.assertTrue((scored / 'history.jsonl').is_file())
        self.assertTrue((scored / 'todo' / ('a' * 64 + '.md')).is_file())
        self.assertTrue((scored / 'runs' / 'abc123' / 'observation.json').is_file())
        self.assertTrue((scored / 'blind' / 'key.json').is_file())
        self.assertTrue((self.project / 'shared-task' / 'copies' / 'shared.jsonl').is_file())
        self.assertTrue((self.project / 'proposals' / 'open' / 'base').is_dir())
        self.assertTrue((self.project / 'proposals' / 'decided' / 'proposal.json').is_file())
        self.assertTrue((self.project / 'ablations' / 'ab1' / 'with').is_dir())
        self.assertTrue((self.project / 'ablations' / 'ab1' / 'rules' / 'r2' / 'without').is_dir())
        self.assertEqual(self.cli('cleanup', '--json').stdout.count('"path"'), 0)
        self.assertEqual((self.outside / 'precious.txt').read_text(), 'not the store\'s')

    def test_delete_needs_the_digest_of_the_list_the_owner_saw(self):
        scored, _ = self.full_store()
        before = files(self.root)
        shown = self.cli('cleanup')
        digest = self.digest()
        self.assertIn(f'--delete --expect {digest}', shown.stdout)
        self.assertEqual(digest, self.digest(), 'the digest of an unchanged list is stable')
        for args, message in ((('--delete',), 'needs --expect'), (('--expect', digest), 'goes with --delete'),
                              (('--delete', '--expect', '0' * 64), 'has changed')):
            result = self.cli('cleanup', *args)
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn(message, result.stderr)
            self.assertEqual(files(self.root), before)
        # A new scored capture after the owner saw the list changes the digest: the old one deletes nothing.
        run = self.adapter_run(scored / 'runs' / 'later')
        write(scored / 'later-score.json', {'cases': [{'id': 'c1', 'provenance': f'adapter:codex:{run}'}]})
        grown = files(self.root)
        result = self.cli('cleanup', '--delete', '--expect', digest)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('has changed', result.stderr)
        self.assertEqual(files(self.root), grown)
        # A different scope is a different list.
        self.assertNotEqual(self.digest('--task', 'project-1234/scored-task'), self.digest())
        result = self.cli('cleanup', '--delete', '--expect', self.digest())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((run / 'workspace').exists())

    def test_an_undecided_arm_holds_the_shared_copy_until_every_arm_is_decided(self):
        self.full_store()
        arm = self.project / 'ablations' / 'ab1' / 'rules' / 'r2' / 'proposal.json'
        digest = hashlib.sha256(arm.read_bytes()).hexdigest()
        with (self.store / 'ledger.jsonl').open('a') as stream:
            stream.write(json.dumps({'schema_version': 1, 'type': 'verdict', 'recorded_at': '2026-12-03T00:00:00+00:00',
                                     'proposal_sha256': digest, 'skill': 'alpha', 'surface': 'body',
                                     'verdict': 'adopt', 'gate': 'outcome'}) + '\n')
        self.assertLessEqual({'project-1234/ablations/ab1/with', 'project-1234/ablations/ab1/rules/r2/without'},
                             self.removable())

    def test_a_malformed_ledger_releases_no_experiment(self):
        self.full_store()
        (self.store / 'ledger.jsonl').write_text('not json\n')
        result = store.cleanup(self.store)
        self.assertIn('ledger not read', result['warning'])
        self.assertFalse(any('/proposals/' in item['path'] or '/ablations/' in item['path'] for item in result['items']))

    def test_symlinks_that_leave_the_store_are_refused(self):
        scored, _ = self.full_store()
        run = scored / 'runs' / 'abc123'
        for name in ('workspace', 'home'):
            store.shutil.rmtree(run / name)
        (run / 'workspace').symlink_to(self.outside, target_is_directory=True)
        (run / 'home').symlink_to(scored / 'copies', target_is_directory=True)  # stays inside the store
        listed = {item['path']: item for item in store.Store(self.store).items()}
        self.assertEqual((listed[run / 'workspace']['removable'], listed[run / 'workspace']['why']),
                         (False, 'a symlink that leaves the store'))
        self.assertNotIn(str(run / 'workspace'), [item['path'] for item in store.cleanup(self.store)['items']])
        result = self.cli('cleanup', '--delete', '--expect', self.digest())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((run / 'workspace').is_symlink())
        self.assertFalse(os_lexists(run / 'home'))
        self.assertTrue((scored / 'copies').is_dir(), 'removing a link inside the store never follows it')
        self.assertEqual((self.outside / 'precious.txt').read_text(), 'not the store\'s')
        with self.assertRaisesRegex(ValueError, 'leaves the store'):
            store.remove(run / 'workspace', self.store)
        # A directory reached through a symlinked parent is refused too.
        (self.project / 'linked').symlink_to(self.outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'under the symlink'):
            store.remove(self.project / 'linked' / 'precious.txt', self.store)
        self.assertTrue((self.outside / 'precious.txt').is_file())

    def test_paths_outside_the_store_and_kept_records_are_refused(self):
        scored, _ = self.full_store()
        for bad in (self.outside, '../outside', 'project-1234/../../outside'):
            result = self.cli('cleanup', '--task', bad, '--delete', '--expect', '0' * 64)
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn('inside the store', result.stderr)
        with self.assertRaisesRegex(ValueError, 'outside the store'):
            store.remove(self.outside / 'precious.txt', self.store)
        with self.assertRaisesRegex(ValueError, 'kept record'):
            store.remove(scored / 'review-1' / 'score.json', self.store)
        self.assertTrue((self.outside / 'precious.txt').is_file())
        self.assertTrue((scored / 'review-1' / 'score.json').is_file())

    def test_cleanup_can_be_limited_to_one_task(self):
        self.full_store()
        result = json.loads(self.cli('cleanup', '--task', 'project-1234/scored-task', '--json').stdout)
        paths = [Path(item['path']).relative_to(self.store).as_posix() for item in result['items']]
        self.assertTrue(paths)
        self.assertTrue(all(path.startswith('project-1234/scored-task/') for path in paths), paths)

    def test_usage_reports_size_evaluation_bulky_items_and_pile_up(self):
        self.full_store()
        report = json.loads(self.cli('usage', '--json').stdout)
        project = report['projects'][0]
        tasks = {row['id']: row for row in project['tasks']}
        self.assertEqual(set(tasks), {'scored-task', 'open-task', 'shared-task'})
        self.assertTrue(tasks['scored-task']['evaluated'])
        self.assertFalse(tasks['open-task']['evaluated'])
        self.assertGreater(tasks['scored-task']['removable_bytes'], 0)
        self.assertEqual(tasks['open-task']['removable_bytes'], 0)
        self.assertTrue(tasks['open-task']['bulky'])
        self.assertFalse(any(item['removable'] for item in tasks['open-task']['bulky']))
        self.assertEqual({row['id'] for row in project['groups']}, {'proposals', 'ablations'})
        self.assertEqual(project['unevaluated'], ['open-task', 'shared-task'])
        self.assertFalse(project['pile_up'])
        self.assertEqual(report['piled_up'], [])
        self.assertEqual([Path(o['path']).name for o in report['other']], ['cycles', 'ledger.jsonl', 'sessions.jsonl'])
        piled = json.loads(self.cli('usage', '--json', '--warn-unevaluated', '2').stdout)
        self.assertEqual(piled['piled_up'], ['project-1234'])
        self.assertIn('2 tasks have no evaluation', piled['projects'][0]['reasons'][0])
        big = self.cli('usage', '--warn-mb', '0.001')
        self.assertIn('piled up', big.stdout)
        self.assertIn('Suggest an agent-eval review', big.stdout)

    def test_usage_and_task_py_agree_on_what_is_evaluated(self):
        """task.py, in another skill, applies the same rule to an Auto Drew store: a score report under the task."""
        self.full_store()
        for name in ('scored-task', 'open-task'):
            size, scored = task.tree(self.project / name)
            row = next(r for r in store.Store(self.store).usage()['projects'][0]['tasks'] if r['id'] == name)
            self.assertEqual((size, scored), (row['bytes'], row['evaluated']), name)
        self.assertEqual((store.WARN_UNEVALUATED, store.WARN_MB), (task.WARN_UNEVALUATED, task.WARN_MB))
        self.assertEqual(store.SCORE_REPORT.pattern, task.SCORE_REPORT.pattern)

    def test_an_empty_or_missing_store_is_not_an_error(self):
        result = self.cli('usage', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['projects'], [])
        result = self.cli('cleanup')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.store.exists())


def os_lexists(path):
    return path.is_symlink() or path.exists()


if __name__ == '__main__':
    unittest.main()
