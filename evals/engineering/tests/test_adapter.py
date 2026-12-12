"""The reference adapter against stub host CLIs. No live agent runs here."""
import hashlib
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[3] / 'skills/engineering/agent-eval/scripts'
sys.path.insert(0, str(BASE))
spec = importlib.util.spec_from_file_location('reference_adapter', BASE / 'adapter.py')
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
import evaluate
import session

REQUEST = {'schema_version': 1, 'case_id': 'fix/queue', 'prompt': 'Fix the retry bug.', 'context': {}}


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = self.root / 'fixture'
        (self.fixture / 'src').mkdir(parents=True)
        (self.fixture / 'src/queue.py').write_text('retries = 0\n')

    def stub(self, body):
        """A stand-in host CLI that records its arguments and working directory."""
        path = self.root / 'host-cli'
        path.write_text(f'#!{sys.executable}\nimport json, os, sys, pathlib\n'
                        'pathlib.Path("called.json").write_text(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}))\n' + body)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        return str(path)

    def test_codex_run_captures_a_session_the_extractor_reads(self):
        events = [{'type': 'thread.started', 'thread_id': 't1'},
                  {'type': 'item.completed', 'item': {'id': 'm', 'type': 'agent_message', 'text': 'Fixed.'}}]
        binary = self.stub(f'pathlib.Path("src/queue.py").write_text("retries = 3\\n")\nprint({json.dumps(chr(10).join(map(json.dumps, events)))})\n')
        observation = adapter.run(REQUEST, 'codex', self.root / 'run', self.fixture, binary, ['--sandbox', 'workspace-write'])
        target = self.root / 'run' / adapter.case_directory('fix/queue')
        self.assertNotIn('queue', target.name)
        called = json.loads((target / 'workspace/called.json').read_text())
        self.assertEqual(called['argv'], ['exec', '--json', '--skip-git-repo-check', 'Fix the retry bug.', '--sandbox', 'workspace-write'])
        ran_in = Path(called['cwd'])
        self.assertEqual(str(ran_in), observation['capture']['ran_in'])
        self.assertFalse(ran_in.is_relative_to(self.root), 'the agent must not work inside the artifacts')
        self.assertFalse(ran_in.exists(), 'the workspace moves into the artifacts after the run')
        self.assertEqual(observation['capture']['workspace'], str((target / 'workspace').resolve()))
        self.assertEqual((target / 'workspace/src/queue.py').read_text(), 'retries = 3\n')
        self.assertEqual((self.fixture / 'src/queue.py').read_text(), 'retries = 0\n')
        self.assertFalse(observation['complete'])
        self.assertFalse(any(observation['coverage'].values()))
        self.assertNotIn('outcome', observation)
        self.assertEqual(observation['capture']['gaps'], [])
        self.assertEqual(observation['capture']['session_format'], 'exec')
        source = session.extract(Path(observation['capture']['session']), 'exec')
        self.assertEqual([e['kind'] for e in source['events']], ['thread.started', 'item.completed'])
        with self.assertRaises(FileExistsError):
            adapter.run(REQUEST, 'codex', self.root / 'run', self.fixture, binary)

    def test_claude_run_copies_the_saved_transcript_by_session_id(self):
        config = self.root / 'claude-config'
        binary = self.stub(
            'sid = sys.argv[sys.argv.index("--session-id") + 1]\n'
            f'home = pathlib.Path({str(config)!r}) / "projects/-work-project"\nhome.mkdir(parents=True)\n'
            '(home / (sid + ".jsonl")).write_text(json.dumps({"type": "user", "sessionId": sid, "uuid": "u1",'
            ' "message": {"role": "user", "content": "Fix the retry bug."}}) + "\\n")\nprint("{}")\n')
        observation = adapter.run(REQUEST, 'claude-code', self.root / 'run', None, binary, claude_config=config)
        called = json.loads((self.root / 'run' / adapter.case_directory('fix/queue') / 'workspace/called.json').read_text())
        self.assertEqual(called['argv'][:4], ['-p', 'Fix the retry bug.', '--output-format', 'json'])
        self.assertEqual(observation['capture']['session_format'], 'claude')
        source = session.extract(Path(observation['capture']['session']), 'claude')
        self.assertEqual(source['events'][0]['id'], called['argv'][called['argv'].index('--session-id') + 1])
        self.assertFalse(Path(called['cwd']).is_relative_to(self.root / 'run'), 'found by session id, wherever the agent worked')

    def test_failures_and_unreadable_hosts_are_gaps_not_successes(self):
        binary = self.stub('sys.exit(3)\n')
        observation = adapter.run(REQUEST, 'claude-code', self.root / 'a', None, binary, claude_config=self.root / 'none')
        self.assertEqual(len(observation['capture']['gaps']), 2)
        self.assertIsNone(observation['capture']['session'])
        self.assertNotIn('unusable', observation, "a non-zero exit may be the agent's own failure")
        slow = self.stub('import time\ntime.sleep(5)\n')
        observation = adapter.run(REQUEST, 'codex', self.root / 'c', None, slow, timeout=0.5)
        self.assertIn('timed out', observation['capture']['gaps'][0])
        self.assertEqual(len(observation['capture']['gaps']), 1)
        self.assertEqual(observation['unusable'], 'timeout')
        self.assertEqual(json.loads((self.root / 'c' / adapter.case_directory('fix/queue') / 'observation.json').read_text()), observation)

    COPILOT = [{'type': 'session.start', 'data': {'sessionId': 'SID', 'copilotVersion': '1.0.0', 'selectedModel': 'model-x', 'context': {'cwd': '/w'}},
                'id': 'e1', 'timestamp': '2026-12-01T00:00:00.000Z', 'parentId': None},
               {'type': 'system.message', 'data': {'role': 'system', 'content': 'PRIVATE'}, 'id': 'e2', 'timestamp': '2026-12-01T00:00:01.000Z', 'parentId': 'e1'},
               {'type': 'user.message', 'data': {'content': 'Fix the retry bug.', 'transformedContent': 'PRIVATE'},
                'id': 'e3', 'timestamp': '2026-12-01T00:00:02.000Z', 'parentId': 'e2'},
               {'type': 'assistant.message', 'data': {'messageId': 'm1', 'content': 'Fixed.', 'toolRequests': [], 'model': 'model-x'},
                'id': 'e4', 'timestamp': '2026-12-01T00:00:03.000Z', 'parentId': 'e3'}]
    RESULT = {'type': 'result', 'timestamp': '2026-12-01T00:00:04.000Z', 'sessionId': 'SID', 'exitCode': 0, 'usage': {}}

    def copilot_stub(self, home, saved=None, printed=None, tail=''):
        """A stand-in copilot: saves `saved` as its event log under the session id it was given and prints `printed`."""
        lines = lambda rows: '\n'.join(json.dumps(row) for row in rows)
        body = 'sid = sys.argv[sys.argv.index("--session-id") + 1]\n'
        if saved is not None:
            body += (f'log = pathlib.Path({str(home)!r}) / "session-state" / sid / "events.jsonl"\nlog.parent.mkdir(parents=True)\n'
                     f'log.write_text({lines(saved)!r}.replace("SID", sid) + "\\n")\n')
        return self.stub(body + f'print({lines(printed or [self.RESULT])!r}.replace("SID", sid))\n' + tail)

    def test_copilot_run_copies_the_saved_event_log_by_session_id(self):
        home = self.root / 'copilot-home'
        observation = adapter.run(REQUEST, 'github-copilot', self.root / 'run', None, self.copilot_stub(home, saved=self.COPILOT),
                                  copilot_home=home)
        called = json.loads((Path(observation['capture']['workspace']) / 'called.json').read_text())
        self.assertEqual(called['argv'][:5], ['-p', 'Fix the retry bug.', '--output-format', 'json', '--session-id'])
        self.assertEqual((observation['capture']['session_format'], observation['capture']['gaps']), ('copilot', []))
        self.assertNotIn('unusable', observation)
        source = session.extract(Path(observation['capture']['session']), 'copilot')
        self.assertEqual(source['events'][0]['id'], called['argv'][5])
        self.assertEqual([(e['kind'], e.get('text')) for e in source['events'][1:]],
                         [('message', 'Fix the retry bug.'), ('message', 'Fixed.')])
        self.assertNotIn('PRIVATE', json.dumps(source))
        with patch.dict(os.environ, {'COPILOT_HOME': str(home)}):
            self.assertEqual(adapter.copilot_log('abc'), home / 'session-state/abc/events.jsonl')
        with patch.dict(os.environ, {'COPILOT_HOME': ''}), patch.object(Path, 'home', return_value=self.root):
            self.assertEqual(adapter.copilot_log('abc'), self.root / '.copilot/session-state/abc/events.jsonl')

    def test_copilot_run_falls_back_to_its_output_and_no_records_is_a_gap_not_a_session(self):
        home = self.root / 'copilot-home'
        printed = adapter.run(REQUEST, 'github-copilot', self.root / 'a', None,
                              self.copilot_stub(home, printed=[*self.COPILOT, self.RESULT]), copilot_home=home)['capture']
        self.assertEqual(printed['session_format'], 'copilot')
        self.assertEqual(len(printed['gaps']), 1)
        self.assertIn('No saved Copilot CLI event log', printed['gaps'][0])
        self.assertEqual(len(session.extract(Path(printed['session']), 'copilot')['events']), 3)
        # What a run without credentials prints: the closing result line and nothing else.
        for name, stub in [('b', self.copilot_stub(home)), ('c', self.copilot_stub(home, saved=[])), ('d', self.stub('print("{}")\n'))]:
            empty = adapter.run(REQUEST, 'github-copilot', self.root / name, None, stub, copilot_home=home)['capture']
            self.assertEqual((empty['session'], empty['session_format']), (None, None), name)
            self.assertEqual(len(empty['gaps']), 1)
            self.assertIn('No Copilot CLI session records', empty['gaps'][0])
            self.assertFalse((self.root / name / adapter.case_directory('fix/queue') / 'session.jsonl').exists())
        self.assertEqual(adapter.copilot_records('not json\n[1]\n{"type": 3}\n' + json.dumps(self.RESULT)), 0)
        slow = self.copilot_stub(home, saved=self.COPILOT, tail='import time\ntime.sleep(5)\n')
        late = adapter.run(REQUEST, 'github-copilot', self.root / 'e', None, slow, timeout=1.5, copilot_home=home)
        self.assertEqual((late['unusable'], late['capture']['session_format']), ('timeout', 'copilot'), 'the saved log outlives a timeout')

    def test_cli_takes_the_copilot_home(self):
        home = self.root / 'copilot-home'
        result = subprocess.run([sys.executable, str(BASE / 'adapter.py'), '--host', 'github-copilot', '--artifacts', str(self.root / 'run'),
                                 '--bin', self.copilot_stub(home, saved=self.COPILOT), '--copilot-home', str(home)],
                                input=json.dumps(REQUEST), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['capture']['session_format'], 'copilot')

    def test_workspace_holding_the_eval_skill_or_a_rubric_is_refused(self):
        (self.fixture / '.claude/skills/agent-eval').mkdir(parents=True)
        (self.fixture / '.claude/skills/agent-eval/SKILL.md').write_text('---\nname: agent-eval\n---\n')
        with self.assertRaisesRegex(ValueError, 'exposes the eval skill or a rubric: .claude/skills/agent-eval'):
            adapter.run(REQUEST, 'codex', self.root / 'a', self.fixture, self.stub('print()\n'))
        other = self.root / 'other'
        other.mkdir()
        (other / 'suite.json').write_text(json.dumps({'scenarios': [{'outcome_criteria': ['x']}]}))
        request = {**REQUEST, 'context': {'fixture': str(other)}}
        with self.assertRaisesRegex(ValueError, 'suite.json'):
            adapter.run(request, 'codex', self.root / 'b', self.fixture, self.stub('print()\n'))
        self.assertFalse((self.root / 'b' / adapter.case_directory('fix/queue') / 'workspace/called.json').exists())

    def test_agent_works_under_a_neutral_root_and_the_workspace_is_kept_for_the_judge(self):
        work = self.root / 'w'
        binary = self.stub('pathlib.Path("made.txt").write_text("by the agent")\n')
        observation = adapter.run(REQUEST, 'codex', self.root / 'benchmark/runs/candidate', self.fixture, binary, workspace_root=work)
        ran_in = Path(observation['capture']['ran_in'])
        self.assertEqual(ran_in.parent, work.resolve())
        self.assertRegex(ran_in.name, r'^work-[0-9a-f]{12}$')
        self.assertEqual(adapter.revealing(ran_in.name), [])
        self.assertEqual(list(work.iterdir()), [], 'nothing is left under the neutral root')
        kept = Path(observation['capture']['workspace'])
        self.assertTrue(kept.is_relative_to((self.root / 'benchmark/runs/candidate').resolve()))
        self.assertEqual((kept / 'made.txt').read_text(), 'by the agent')
        self.assertEqual(json.loads((kept / 'called.json').read_text())['cwd'], str(ran_in))
        self.assertEqual(observation['capture']['gaps'], [])
        with patch.object(adapter.tempfile, 'gettempdir', return_value=str(self.root / 'system-temporary')):
            observation = adapter.run(REQUEST, 'codex', self.root / 'default', None, binary)
        self.assertEqual(Path(observation['capture']['ran_in']).parent, (self.root / 'system-temporary').resolve())

    def test_revealing_working_path_is_refused_before_anything_is_created(self):
        binary = self.stub('print()\n')
        for word in adapter.REVEALING:
            self.assertEqual(adapter.revealing(f'/srv/Late{word.upper()}s/x'), [word])
        self.assertLessEqual({'eval', 'test', 'judge', 'rubric', 'score', 'benchmark', 'experiment', 'candidate', 'baseline'},
                             set(adapter.REVEALING))
        self.assertEqual(adapter.revealing('/srv/work/project-7f3a'), [])
        root = self.root / 'nightly-benchmark'
        with self.assertRaisesRegex(ValueError, 'says benchmark.*--workspace-root.*--allow-revealing-path'):
            adapter.run(REQUEST, 'codex', self.root / 'run', self.fixture, binary, workspace_root=root)
        self.assertFalse(root.exists())
        self.assertFalse((self.root / 'run').exists())
        observation = adapter.run(REQUEST, 'codex', self.root / 'run', self.fixture, binary, workspace_root=root, allow_revealing=True)
        self.assertIn('/nightly-benchmark/', observation['capture']['ran_in'])
        self.assertIn('says benchmark', observation['capture']['gaps'][0])

    def test_refused_or_failed_run_leaves_nothing_under_the_neutral_root(self):
        work = self.root / 'w'
        (self.fixture / 'suite.json').write_text(json.dumps({'scenarios': [{'outcome_criteria': ['x']}]}))
        with self.assertRaises(ValueError):
            adapter.run(REQUEST, 'codex', self.root / 'a', self.fixture, self.stub('print()\n'), workspace_root=work)
        observation = adapter.run(REQUEST, 'codex', self.root / 'b', None, str(self.root / 'no-such-cli'), workspace_root=work)
        self.assertEqual(observation['unusable'], 'adapter_error')
        self.assertIn('could not be launched', observation['capture']['gaps'][0])
        self.assertIsNone(observation['capture']['session'])
        self.assertEqual(list(work.iterdir()), [])

    def test_capture_records_the_cli_version_and_a_digest_of_the_starting_files(self):
        binary = self.stub('if sys.argv[1:] == ["--version"]:\n    print("host-cli 9.8.7 (build 1)\\nsecond line")\n    sys.exit()\n'
                           'pathlib.Path("src/queue.py").write_text("retries = 3\\n")\n')
        first = adapter.run(REQUEST, 'codex', self.root / 'a', self.fixture, binary)['capture']
        self.assertEqual(first['host_version'], 'host-cli 9.8.7 (build 1)')
        asked = json.loads((Path(first['workspace']).parent / 'called.json').read_text())
        self.assertEqual((asked['argv'], asked['cwd'] == first['ran_in']), (['--version'], False), 'the version is asked outside the workspace')
        self.assertRegex(first['fixture_sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(first['fixture_sha256'], adapter.tree_digest(self.fixture), 'taken before the agent edits anything')
        self.assertEqual(adapter.run(REQUEST, 'codex', self.root / 'b', self.fixture, binary)['capture']['fixture_sha256'], first['fixture_sha256'])
        (self.fixture / 'src/queue.py').write_text('retries = 1\n')
        changed = adapter.tree_digest(self.fixture)
        self.assertNotEqual(changed, first['fixture_sha256'])
        (self.fixture / 'src/queue.py').rename(self.fixture / 'src/other.py')
        renamed = adapter.tree_digest(self.fixture)
        self.assertNotEqual(renamed, changed)
        os.symlink('other.py', self.fixture / 'src/link.py')
        self.assertNotEqual(adapter.tree_digest(self.fixture), renamed)
        empty = adapter.run(REQUEST, 'codex', self.root / 'c', None, binary)['capture']['fixture_sha256']
        self.assertEqual(empty, hashlib.sha256().hexdigest())
        for silent in ['sys.exit(4)\n', 'pass\n']:
            self.assertIsNone(adapter.host_version(self.stub(silent), self.root))
        self.assertIsNone(adapter.host_version(str(self.root / 'no-such-cli'), self.root))
        self.assertIsNone(adapter.host_version(self.stub('import time\ntime.sleep(5)\n'), self.root, timeout=0.3))

    def test_each_attempt_is_echoed_and_keeps_its_own_artifacts(self):
        binary = self.stub('print()\n')
        plain = adapter.run(REQUEST, 'codex', self.root / 'run', self.fixture, binary)
        self.assertNotIn('attempt', plain)
        directory = adapter.case_directory('fix/queue')
        for attempt in (1, 2):
            observation = adapter.run({**REQUEST, 'attempt': attempt}, 'codex', self.root / 'run', self.fixture, binary)
            self.assertEqual(observation['attempt'], attempt)
            self.assertEqual(Path(observation['capture']['workspace']).parent, (self.root / 'run' / f'{directory}-{attempt}').resolve())
            self.assertEqual(json.loads((self.root / 'run' / f'{directory}-{attempt}' / 'observation.json').read_text()), observation)
        with self.assertRaises(FileExistsError):
            adapter.run({**REQUEST, 'attempt': 2}, 'codex', self.root / 'run', self.fixture, binary)
        for bad in (0, -1, '2', 1.0, True):
            with self.assertRaisesRegex(ValueError, 'attempt'):
                adapter.run({**REQUEST, 'attempt': bad}, 'codex', self.root / 'bad', self.fixture, binary)
        self.assertFalse((self.root / 'bad').exists())

    def test_cli_takes_the_workspace_root_and_refuses_a_revealing_one(self):
        binary = self.stub('print(json.dumps({"type": "thread.started", "thread_id": "t"}))\n')
        request = json.dumps({**REQUEST, 'attempt': 3})

        def call(artifacts, root, *more):
            return subprocess.run([sys.executable, str(BASE / 'adapter.py'), '--host', 'codex', '--artifacts', str(self.root / artifacts),
                                   '--bin', binary, '--workspace-root', str(self.root / root), *more],
                                  input=request, capture_output=True, text=True)
        refused = call('a', 'judge-runs')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('says judge', refused.stderr)
        self.assertFalse((self.root / 'a').exists())
        allowed = call('a', 'judge-runs', '--allow-revealing-path')
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        self.assertIn('says judge', json.loads(allowed.stdout)['capture']['gaps'][0])
        neutral = call('b', 'w')
        self.assertEqual(neutral.returncode, 0, neutral.stderr)
        observation = json.loads(neutral.stdout)
        self.assertEqual((observation['attempt'], observation['capture']['gaps']), (3, []))
        self.assertEqual(Path(observation['capture']['ran_in']).parent, (self.root / 'w').resolve())

    def test_runner_drives_the_adapter_and_the_result_scores_as_unjudged(self):
        binary = self.stub('print(json.dumps({"type": "thread.started", "thread_id": "t"}))\n')
        suite = {'schema_version': 1, 'scenarios': [{'id': 'fix/queue', 'prompt': 'Fix the retry bug.', 'outcome_criteria': ['fixed']}]}
        command = f'{sys.executable} {BASE / "adapter.py"} --host codex --artifacts {self.root / "run"} --bin {binary} -- --ephemeral'
        evaluate.run_adapter(suite, command, self.root / 'observations.jsonl', 'candidate', 30, 'stub host; nothing to hide')
        observation = evaluate.read_observations(self.root / 'observations.jsonl')[0]
        self.assertEqual(observation['capture']['host_arguments'], ['--ephemeral'])
        self.assertEqual(observation['isolation'], 'stub host; nothing to hide')
        summary = evaluate.score(suite, None, [observation])['summary']
        self.assertIsNone(summary['task_success_rate'])
        self.assertEqual(summary['wall_minutes_observed'], 1)

    def test_runner_repeats_reach_the_adapter_and_each_attempt_is_its_own_run(self):
        binary = self.stub('print(json.dumps({"type": "thread.started", "thread_id": "t"}))\n')
        suite = {'schema_version': 1, 'scenarios': [{'id': 'fix/queue', 'prompt': 'Fix the retry bug.', 'outcome_criteria': ['fixed']}]}
        (self.root / 'suite.json').write_text(json.dumps(suite))
        command = f'{sys.executable} {BASE / "adapter.py"} --host codex --artifacts {self.root / "run"} --bin {binary} --fixture {self.fixture}'
        result = subprocess.run([sys.executable, str(BASE / 'evaluate.py'), '--profile', 'none', '--suite', str(self.root / 'suite.json'), 'run',
                                 '--adapter', command, '--label', 'x', '--isolation', 'stub host', '--attempts', '2',
                                 '--output', str(self.root / 'observations.jsonl')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        observations = evaluate.read_observations(self.root / 'observations.jsonl')
        self.assertEqual([o['attempt'] for o in observations], [1, 2])
        directory = adapter.case_directory('fix/queue')
        self.assertEqual([Path(o['capture']['workspace']).parent.name for o in observations], [f'{directory}-1', f'{directory}-2'])
        self.assertEqual(len({o['capture']['fixture_sha256'] for o in observations}), 1, 'both attempts started from the same files')
        self.assertTrue(all(Path(o['capture']['session']).is_file() and 'unusable' not in o for o in observations))
        summary = evaluate.score(suite, None, observations)['summary']
        self.assertEqual((summary['observed_runs'], summary['observed_cases'], summary['unusable_runs']), (2, 1, 0))
        gone = f'{sys.executable} {BASE / "adapter.py"} --host codex --artifacts {self.root / "gone"} --bin {self.root / "no-such-cli"}'
        evaluate.run_adapter(suite, gone, self.root / 'gone.jsonl', 'x', 30, 'stub host')
        failed = evaluate.read_observations(self.root / 'gone.jsonl')
        self.assertEqual(failed[0]['unusable'], 'adapter_error')
        self.assertEqual(evaluate.score(suite, None, failed)['summary']['unusable_runs'], 1)


if __name__ == '__main__':
    unittest.main()
