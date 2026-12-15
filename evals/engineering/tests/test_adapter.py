"""The reference adapter against stub host CLIs. No live agent runs here."""
import hashlib
import importlib.util
import datetime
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
RUN_ONLY = 'if sys.argv[1:] == ["--version"]:\n    sys.exit()\n'  # the adapter asks a host its version before the run


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = self.root / 'fixture'
        (self.fixture / 'src').mkdir(parents=True)
        (self.fixture / 'src/queue.py').write_text('retries = 0\n')
        # The adapter's own environment in these tests: a login for each host, and tokens no host may be handed.
        self.ambient = {'PATH': os.environ['PATH'], 'HOME': str(self.root / 'own-home'), 'LC_ALL': 'C.UTF-8', 'HTTPS_PROXY': 'http://proxy:1',
                        'GH_TOKEN': 'gh-secret', 'GITHUB_TOKEN': 'github-secret', 'AWS_SECRET_ACCESS_KEY': 'aws-secret',
                        'ANTHROPIC_API_KEY': 'claude-secret', 'CODEX_API_KEY': 'codex-secret', 'COPILOT_GITHUB_TOKEN': 'copilot-secret',
                        'OWN_SETTING': 'named'}
        patcher = patch.object(adapter.tempfile, 'gettempdir', return_value=str(self.root / 'system-temporary'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def stub(self, body):
        """A stand-in host CLI that records its arguments, working directory, environment and standard input."""
        path = self.root / 'host-cli'
        path.write_text(f'#!{sys.executable}\nimport json, os, sys, pathlib\n'
                        'pathlib.Path("called.json").write_text(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), '
                        '"env": dict(os.environ), "stdin": sys.stdin.read()}))\n' + body)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        return str(path)

    def run_case(self, host, artifacts, fixture=None, binary=None, extra=(), request=REQUEST, **options):
        """One adapter run under a neutral root outside the system temporary directory, in the test's own environment."""
        options = {'workspace_root': self.root / 'w', 'ambient': self.ambient, **options}
        return adapter.run(request, host, self.root / artifacts, fixture, binary, extra, **options)

    def skill(self, name='plum-ledger', files=()):
        """A throwaway skill directory."""
        path = self.root / 'skills' / name
        path.mkdir(parents=True)
        (path / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: Tabulate plums.\n---\nBegin with PLUM.\n')
        for relative, text in files:
            (path / relative).parent.mkdir(parents=True, exist_ok=True)
            (path / relative).write_text(text)
        return path

    def called(self, observation):
        return json.loads((Path(observation['capture']['workspace']) / 'called.json').read_text())

    def test_codex_run_captures_a_session_the_extractor_reads(self):
        events = [{'type': 'thread.started', 'thread_id': 't1'},
                  {'type': 'item.completed', 'item': {'id': 'm', 'type': 'agent_message', 'text': 'Fixed.'}}]
        binary = self.stub(f'pathlib.Path("src/queue.py").write_text("retries = 3\\n")\nprint({json.dumps(chr(10).join(map(json.dumps, events)))})\n')
        before = datetime.datetime.now(datetime.timezone.utc)
        observation = self.run_case('codex', 'run', self.fixture, binary, ['--sandbox', 'workspace-write'])
        started = datetime.datetime.fromisoformat(observation['capture']['started_at'])
        self.assertTrue(before <= started <= datetime.datetime.now(datetime.timezone.utc), 'the launch time, in UTC')
        target = self.root / 'run' / adapter.case_directory('fix/queue')
        self.assertNotIn('queue', target.name)
        called = json.loads((target / 'workspace/called.json').read_text())
        self.assertEqual(called['argv'], ['exec', '--json', '--skip-git-repo-check', 'Fix the retry bug.', '--sandbox', 'workspace-write'])
        ran_in = Path(called['cwd'])
        self.assertEqual(str(ran_in), observation['capture']['ran_in'])
        self.assertFalse(ran_in.is_relative_to(self.root / 'run'), 'the agent must not work inside the artifacts')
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
            self.run_case('codex', 'run', self.fixture, binary)

    def test_claude_run_copies_the_saved_transcript_by_session_id(self):
        binary = self.stub(
            'sid = sys.argv[sys.argv.index("--session-id") + 1]\n'
            'home = pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects/-work-project"\nhome.mkdir(parents=True)\n'
            '(home / (sid + ".jsonl")).write_text(json.dumps({"type": "user", "sessionId": sid, "uuid": "u1",'
            ' "message": {"role": "user", "content": "Fix the retry bug."}}) + "\\n")\nprint("{}")\n')
        observation = self.run_case('claude-code', 'run', None, binary, workspace_root=self.root / 'w', ambient=self.ambient)
        called = json.loads((self.root / 'run' / adapter.case_directory('fix/queue') / 'workspace/called.json').read_text())
        self.assertEqual(called['argv'][:4], ['-p', 'Fix the retry bug.', '--output-format', 'json'])
        self.assertEqual(observation['capture']['session_format'], 'claude')
        source = session.extract(Path(observation['capture']['session']), 'claude')
        self.assertEqual(source['events'][0]['id'], called['argv'][called['argv'].index('--session-id') + 1])
        self.assertFalse(Path(called['cwd']).is_relative_to(self.root / 'run'), 'found by session id, wherever the agent worked')

    def test_failures_and_unreadable_hosts_are_gaps_not_successes(self):
        binary = self.stub('sys.exit(3)\n')
        observation = self.run_case('claude-code', 'a', None, binary)
        self.assertEqual(len(observation['capture']['gaps']), 2)
        self.assertIsNone(observation['capture']['session'])
        self.assertNotIn('unusable', observation, "a non-zero exit may be the agent's own failure")
        slow = self.stub('import time\ntime.sleep(5)\n')
        observation = self.run_case('codex', 'c', None, slow, timeout=0.5)
        self.assertIn('timed out', observation['capture']['gaps'][0])
        self.assertEqual(len(observation['capture']['gaps']), 1)
        self.assertEqual(observation['unusable'], 'timeout')
        self.assertEqual(json.loads((self.root / 'c' / adapter.case_directory('fix/queue') / 'observation.json').read_text()), observation)

    def test_host_exit_says_how_the_host_process_ended_on_every_observation(self):
        ended = self.run_case('codex', 'ended', None, self.stub('print()\n'))['capture']
        self.assertEqual(ended['host_exit'], {'status': 0, 'timed_out': False, 'launched': True})
        failed = self.run_case('codex', 'failed', None, self.stub(RUN_ONLY + 'sys.exit(3)\n'))
        self.assertEqual(failed['capture']['host_exit'], {'status': 3, 'timed_out': False, 'launched': True})
        self.assertNotIn('unusable', failed)
        slow = self.run_case('codex', 'slow', None, self.stub(RUN_ONLY + 'import time\ntime.sleep(5)\n'), timeout=0.5)
        self.assertEqual((slow['capture']['host_exit'], slow['unusable']), ({'status': None, 'timed_out': True, 'launched': True}, 'timeout'))
        absent = self.run_case('codex', 'absent', None, str(self.root / 'no-such-cli'))
        self.assertEqual((absent['capture']['host_exit'], absent['unusable']),
                         ({'status': None, 'timed_out': False, 'launched': False}, 'adapter_error'))
        # The scorer's `check --mark-complete` also reads these words in the gaps: keep them.
        self.assertEqual([[word for word in ('timed out', 'could not be launched') if any(word in gap for gap in run['capture']['gaps'])]
                          for run in (failed, slow, absent)], [[], ['timed out'], ['could not be launched']])
        for run in (failed, slow, absent):
            self.assertEqual(sorted(run['cost']), ['wall_minutes'])
            self.assertTrue(Path(run['capture']['workspace']).is_dir() and Path(run['capture']['home']['path']).is_dir())

    COPILOT = [{'type': 'session.start', 'data': {'sessionId': 'SID', 'copilotVersion': '1.0.0', 'selectedModel': 'model-x', 'context': {'cwd': '/w'}},
                'id': 'e1', 'timestamp': '2026-12-01T00:00:00.000Z', 'parentId': None},
               {'type': 'system.message', 'data': {'role': 'system', 'content': 'PRIVATE'}, 'id': 'e2', 'timestamp': '2026-12-01T00:00:01.000Z', 'parentId': 'e1'},
               {'type': 'user.message', 'data': {'content': 'Fix the retry bug.', 'transformedContent': 'PRIVATE'},
                'id': 'e3', 'timestamp': '2026-12-01T00:00:02.000Z', 'parentId': 'e2'},
               {'type': 'assistant.message', 'data': {'messageId': 'm1', 'content': 'Fixed.', 'toolRequests': [], 'model': 'model-x'},
                'id': 'e4', 'timestamp': '2026-12-01T00:00:03.000Z', 'parentId': 'e3'}]
    RESULT = {'type': 'result', 'timestamp': '2026-12-01T00:00:04.000Z', 'sessionId': 'SID', 'exitCode': 0, 'usage': {}}

    def copilot_stub(self, saved=None, printed=None, tail=''):
        """A stand-in copilot: saves `saved` as its event log under the session id it was given and prints `printed`."""
        lines = lambda rows: '\n'.join(json.dumps(row) for row in rows)
        body = 'sid = sys.argv[sys.argv.index("--session-id") + 1]\n'
        if saved is not None:
            body += ('log = pathlib.Path(os.environ["COPILOT_HOME"]) / "session-state" / sid / "events.jsonl"\nlog.parent.mkdir(parents=True)\n'
                     f'log.write_text({lines(saved)!r}.replace("SID", sid) + "\\n")\n')
        return self.stub(body + f'print({lines(printed or [self.RESULT])!r}.replace("SID", sid))\n' + tail)

    def test_copilot_run_copies_the_saved_event_log_by_session_id(self):
        observation = self.run_case('github-copilot', 'run', None, self.copilot_stub(saved=self.COPILOT))
        called = json.loads((Path(observation['capture']['workspace']) / 'called.json').read_text())
        self.assertEqual(called['argv'][:5], ['-p', 'Fix the retry bug.', '--output-format', 'json', '--session-id'])
        self.assertEqual((observation['capture']['session_format'], observation['capture']['gaps']), ('copilot', []))
        self.assertNotIn('unusable', observation)
        source = session.extract(Path(observation['capture']['session']), 'copilot')
        self.assertEqual(source['events'][0]['id'], called['argv'][5])
        self.assertEqual([(e['kind'], e.get('text')) for e in source['events'][1:]],
                         [('message', 'Fix the retry bug.'), ('message', 'Fixed.')])
        self.assertNotIn('PRIVATE', json.dumps(source))
        self.assertEqual(Path(observation['capture']['home']['config']), Path(observation['capture']['home']['path']) / '.copilot')

    def test_copilot_run_falls_back_to_its_output_and_no_records_is_a_gap_not_a_session(self):
        printed = self.run_case('github-copilot', 'a', None, self.copilot_stub(printed=[*self.COPILOT, self.RESULT]))['capture']
        self.assertEqual(printed['session_format'], 'copilot')
        self.assertEqual(len(printed['gaps']), 1)
        self.assertIn('No saved Copilot CLI event log', printed['gaps'][0])
        self.assertEqual(len(session.extract(Path(printed['session']), 'copilot')['events']), 3)
        # What a run without credentials prints: the closing result line and nothing else.
        for name, stub in [('b', self.copilot_stub()), ('c', self.copilot_stub(saved=[])), ('d', self.stub('print("{}")\n'))]:
            empty = self.run_case('github-copilot', name, None, stub)['capture']
            self.assertEqual((empty['session'], empty['session_format']), (None, None), name)
            self.assertEqual(len(empty['gaps']), 1)
            self.assertIn('No Copilot CLI session records', empty['gaps'][0])
            self.assertFalse((self.root / name / adapter.case_directory('fix/queue') / 'session.jsonl').exists())
        self.assertEqual(adapter.copilot_records('not json\n[1]\n{"type": 3}\n' + json.dumps(self.RESULT)), 0)
        slow = self.copilot_stub(saved=self.COPILOT, tail='import time\ntime.sleep(5)\n')
        late = self.run_case('github-copilot', 'e', None, slow, timeout=1.5)
        self.assertEqual((late['unusable'], late['capture']['session_format']), ('timeout', 'copilot'), 'the saved log outlives a timeout')

    def test_kept_home_finds_sessions_where_the_users_environment_puts_them(self):
        own = self.root / 'own-copilot'
        ambient = {**self.ambient, 'COPILOT_HOME': str(own)}
        observation = self.run_case('github-copilot', 'run', None, self.copilot_stub(saved=self.COPILOT), keep_home=True, ambient=ambient)
        capture = observation['capture']
        self.assertEqual((capture['home'], capture['session_format']), ({'mode': 'kept'}, 'copilot'))
        self.assertEqual(capture['gaps'], ['The host ran with your own home: its instructions, memory, installed skills and earlier sessions were in reach'])
        env = self.called(observation)['env']
        self.assertEqual((env['HOME'], env['COPILOT_HOME']), (self.ambient['HOME'], str(own)), 'the user\'s own, untouched')
        self.assertTrue(list(own.glob('session-state/*/events.jsonl')), 'the session stays where the host saved it')
        self.assertFalse((Path(capture['workspace']).parent / 'home').exists())
        self.assertNotIn('GH_TOKEN', env, 'keeping the home does not widen the environment')
        self.assertEqual(adapter.config_home('codex', {'CODEX_HOME': str(own)}), own)
        with patch.object(Path, 'home', return_value=self.root):
            self.assertEqual(adapter.config_home('claude-code', {}), self.root / '.claude')
        for refused in ({'skills': [self.skill()]}, {'credential_files': [self.root / 'auth.json']}):
            with self.assertRaisesRegex(ValueError, 'need the clean home'):
                self.run_case('codex', 'refused', None, self.stub('print()\n'), keep_home=True, **refused)
        self.assertFalse((self.root / 'refused').exists())

    def test_workspace_holding_the_eval_skill_or_a_rubric_is_refused(self):
        (self.fixture / '.claude/skills/agent-eval').mkdir(parents=True)
        (self.fixture / '.claude/skills/agent-eval/SKILL.md').write_text('---\nname: agent-eval\n---\n')
        with self.assertRaisesRegex(ValueError, 'exposes the eval skill or a rubric: .claude/skills/agent-eval'):
            self.run_case('codex', 'a', self.fixture, self.stub('print()\n'))
        other = self.root / 'other'
        other.mkdir()
        (other / 'suite.json').write_text(json.dumps({'scenarios': [{'outcome_criteria': ['x']}]}))
        request = {**REQUEST, 'context': {'fixture': str(other)}}
        with self.assertRaisesRegex(ValueError, 'suite.json'):
            self.run_case('codex', 'b', self.fixture, self.stub('print()\n'), request=request)
        self.assertFalse((self.root / 'b' / adapter.case_directory('fix/queue') / 'workspace/called.json').exists())

    def test_agent_works_under_a_neutral_root_and_the_workspace_is_kept_for_the_judge(self):
        work = self.root / 'w'
        binary = self.stub('pathlib.Path("made.txt").write_text("by the agent")\n')
        observation = self.run_case('codex', 'benchmark/runs/candidate', self.fixture, binary, workspace_root=work)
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
            observation = adapter.run(REQUEST, 'codex', self.root / 'default', None, binary, ambient=self.ambient)
        self.assertEqual(Path(observation['capture']['ran_in']).parent, (self.root / 'system-temporary').resolve())
        self.assertEqual(Path(observation['capture']['home']['ran_as']).parent, (self.root / 'own-home/.cache/agent-homes').resolve(),
                         'the clean home defaults to the cache directory, outside the system temporary directory')
        self.assertFalse(any('temporary directory' in gap for gap in observation['capture']['gaps']),
                         'a Codex run with default roots has its helper commands')
        cached = adapter.run(REQUEST, 'codex', self.root / 'cached', None, binary,
                             ambient={**self.ambient, 'XDG_CACHE_HOME': str(self.root / 'xdg')})
        self.assertEqual(Path(cached['capture']['home']['ran_as']).parent, (self.root / 'xdg/agent-homes').resolve())

    def test_revealing_working_path_is_refused_before_anything_is_created(self):
        binary = self.stub('print()\n')
        for word in adapter.REVEALING:
            self.assertEqual(adapter.revealing(f'/srv/Late{word.upper()}s/x'), [word])
        self.assertLessEqual({'eval', 'test', 'judge', 'rubric', 'score', 'benchmark', 'experiment', 'candidate', 'baseline'},
                             set(adapter.REVEALING))
        self.assertEqual(adapter.revealing('/srv/work/project-7f3a'), [])
        root = self.root / 'nightly-benchmark'
        with self.assertRaisesRegex(ValueError, 'says benchmark.*--workspace-root.*--allow-revealing-path'):
            self.run_case('codex', 'run', self.fixture, binary, workspace_root=root)
        self.assertFalse(root.exists())
        self.assertFalse((self.root / 'run').exists())
        observation = self.run_case('codex', 'run', self.fixture, binary, workspace_root=root, allow_revealing=True)
        self.assertIn('/nightly-benchmark/', observation['capture']['ran_in'])
        self.assertIn('says benchmark', observation['capture']['gaps'][0])

    def test_refused_or_failed_run_leaves_nothing_under_the_neutral_root(self):
        work = self.root / 'w'
        (self.fixture / 'suite.json').write_text(json.dumps({'scenarios': [{'outcome_criteria': ['x']}]}))
        with self.assertRaises(ValueError):
            self.run_case('codex', 'a', self.fixture, self.stub('print()\n'), workspace_root=work)
        observation = self.run_case('codex', 'b', None, str(self.root / 'no-such-cli'), workspace_root=work)
        self.assertEqual(observation['unusable'], 'adapter_error')
        self.assertIn('could not be launched', observation['capture']['gaps'][0])
        self.assertIsNone(observation['capture']['session'])
        self.assertEqual(list(work.iterdir()), [])

    def test_capture_records_the_cli_version_and_a_digest_of_the_starting_files(self):
        binary = self.stub('if sys.argv[1:] == ["--version"]:\n    print("host-cli 9.8.7 (build 1)\\nsecond line")\n    sys.exit()\n'
                           'pathlib.Path("src/queue.py").write_text("retries = 3\\n")\n')
        first = self.run_case('codex', 'a', self.fixture, binary)['capture']
        self.assertEqual(first['host_version'], 'host-cli 9.8.7 (build 1)')
        asked = json.loads((Path(first['workspace']).parent / 'called.json').read_text())
        self.assertEqual((asked['argv'], asked['cwd'] == first['ran_in']), (['--version'], False), 'the version is asked outside the workspace')
        self.assertRegex(first['fixture_sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(first['fixture_sha256'], adapter.tree_digest(self.fixture), 'taken before the agent edits anything')
        self.assertEqual(self.run_case('codex', 'b', self.fixture, binary)['capture']['fixture_sha256'], first['fixture_sha256'])
        (self.fixture / 'src/queue.py').write_text('retries = 1\n')
        changed = adapter.tree_digest(self.fixture)
        self.assertNotEqual(changed, first['fixture_sha256'])
        (self.fixture / 'src/queue.py').rename(self.fixture / 'src/other.py')
        renamed = adapter.tree_digest(self.fixture)
        self.assertNotEqual(renamed, changed)
        os.symlink('other.py', self.fixture / 'src/link.py')
        self.assertNotEqual(adapter.tree_digest(self.fixture), renamed)
        empty = self.run_case('codex', 'c', None, binary)['capture']['fixture_sha256']
        self.assertEqual(empty, hashlib.sha256().hexdigest())
        for silent in ['sys.exit(4)\n', 'pass\n']:
            self.assertIsNone(adapter.host_version(self.stub(silent), self.root))
        self.assertIsNone(adapter.host_version(str(self.root / 'no-such-cli'), self.root))
        self.assertIsNone(adapter.host_version(self.stub('import time\ntime.sleep(5)\n'), self.root, timeout=0.3))

    def test_each_attempt_is_echoed_and_keeps_its_own_artifacts(self):
        binary = self.stub('print()\n')
        plain = self.run_case('codex', 'run', self.fixture, binary)
        self.assertNotIn('attempt', plain)
        directory = adapter.case_directory('fix/queue')
        for attempt in (1, 2):
            observation = self.run_case('codex', 'run', self.fixture, binary, request={**REQUEST, 'attempt': attempt})
            self.assertEqual(observation['attempt'], attempt)
            self.assertEqual(Path(observation['capture']['workspace']).parent, (self.root / 'run' / f'{directory}-{attempt}').resolve())
            self.assertEqual(json.loads((self.root / 'run' / f'{directory}-{attempt}' / 'observation.json').read_text()), observation)
        with self.assertRaises(FileExistsError):
            self.run_case('codex', 'run', self.fixture, binary, request={**REQUEST, 'attempt': 2})
        for bad in (0, -1, '2', 1.0, True):
            with self.assertRaisesRegex(ValueError, 'attempt'):
                self.run_case('codex', 'bad', self.fixture, binary, request={**REQUEST, 'attempt': bad})
        self.assertFalse((self.root / 'bad').exists())

    def test_cli_takes_the_workspace_root_and_refuses_a_revealing_one(self):
        binary = self.stub('print(json.dumps({"type": "thread.started", "thread_id": "t"}))\n')
        request = json.dumps({**REQUEST, 'attempt': 3})

        (self.root / 'system-temporary').mkdir()

        def call(artifacts, root, *more):
            return subprocess.run([sys.executable, str(BASE / 'adapter.py'), '--host', 'codex', '--artifacts', str(self.root / artifacts),
                                   '--bin', binary, '--workspace-root', str(self.root / root), *more],
                                  input=request, capture_output=True, text=True,
                                  env={**os.environ, 'TMPDIR': str(self.root / 'system-temporary')})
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

    def test_host_gets_a_clean_home_outside_the_workspace_that_is_kept_with_the_run(self):
        binary = self.stub(RUN_ONLY + 'home = pathlib.Path(os.environ["HOME"])\n'
                           'pathlib.Path("seen.json").write_text(json.dumps(sorted(str(p.relative_to(home)) for p in home.rglob("*"))))\n'
                           '(pathlib.Path(os.environ["CODEX_HOME"]) / "state.txt").write_text("written by the host")\n')
        observation = self.run_case('codex', 'run', self.fixture, binary, home_root=self.root / 'h')
        called, home = self.called(observation), observation['capture']['home']
        ran_as = Path(home['ran_as'])
        self.assertEqual((called['env']['HOME'], called['env']['CODEX_HOME']), (str(ran_as), str(ran_as / '.codex')))
        self.assertEqual(ran_as.parent, (self.root / 'h').resolve())
        self.assertRegex(ran_as.name, r'^home-[0-9a-f]{12}$')
        self.assertFalse(ran_as.is_relative_to(Path(called['cwd'])), 'the home is not in the workspace')
        self.assertEqual(json.loads((Path(observation['capture']['workspace']) / 'seen.json').read_text()), ['.codex'], 'it starts empty')
        self.assertEqual(list((self.root / 'h').iterdir()), [], 'nothing is left under the home root')
        kept = Path(home['path'])
        self.assertEqual((home['mode'], home['variable'], kept), ('clean', 'CODEX_HOME', Path(observation['capture']['workspace']).parent / 'home'))
        self.assertEqual((Path(home['config']) / 'state.txt').read_text(), 'written by the host')
        self.assertEqual(called['stdin'], '', 'the host cannot read what the adapter was sent')
        self.assertEqual(observation['capture']['gaps'], [])
        for host, variable, config in [('claude-code', 'CLAUDE_CONFIG_DIR', '.claude'), ('github-copilot', 'COPILOT_HOME', '.copilot')]:
            env = self.called(self.run_case(host, host, None, self.stub('print()\n')))['env']
            self.assertEqual(env[variable], env['HOME'] + '/' + config)
            self.assertNotEqual(env['HOME'], self.ambient['HOME'])
        with self.assertRaisesRegex(ValueError, 'home at .*says score.*--home-root.*--allow-revealing-path'):
            self.run_case('codex', 'refused', None, binary, home_root=self.root / 'scores')
        self.assertFalse((self.root / 'refused').exists() or (self.root / 'scores').exists())
        allowed = self.run_case('codex', 'allowed', None, binary, home_root=self.root / 'scores', allow_revealing=True)
        self.assertIn("home was at a path that says score", allowed['capture']['gaps'][0])
        failed = self.run_case('codex', 'failed', None, str(self.root / 'no-such-cli'), home_root=self.root / 'h')
        self.assertEqual((failed['unusable'], list((self.root / 'h').iterdir())), ('adapter_error', []))
        self.assertTrue(Path(failed['capture']['home']['path']).is_dir())

    def test_codex_home_under_the_system_temporary_directory_is_a_gap(self):
        binary = self.stub('print()\n')
        temporary = self.root / 'system-temporary/h'
        under = self.run_case('codex', 'a', None, binary, workspace_root=self.root / 'system-temporary/w', home_root=temporary)
        self.assertEqual(len(under['capture']['gaps']), 1)
        self.assertIn('--home-root', under['capture']['gaps'][0])
        moved = self.run_case('codex', 'b', None, binary, workspace_root=self.root / 'system-temporary/w', home_root=self.root / 'h')
        self.assertEqual(moved['capture']['gaps'], [])
        default = self.run_case('codex', 'd', None, binary, workspace_root=self.root / 'system-temporary/w')
        self.assertEqual(default['capture']['gaps'], [], 'the default home root is outside the system temporary directory')
        other = self.run_case('github-copilot', 'c', None, binary, workspace_root=self.root / 'system-temporary/w', home_root=temporary)
        self.assertFalse([gap for gap in other['capture']['gaps'] if '--home-root' in gap], 'only Codex is known to mind')

    def test_host_environment_is_a_named_list_and_no_ambient_token_reaches_it(self):
        binary = self.stub('print()\n')
        secrets = [value for name, value in self.ambient.items() if name.endswith(('TOKEN', 'KEY'))]
        logins = {'claude-code': 'ANTHROPIC_API_KEY', 'codex': 'CODEX_API_KEY', 'github-copilot': 'COPILOT_GITHUB_TOKEN'}
        for host, login in logins.items():
            observation = self.run_case(host, host, None, binary)
            env = self.called(observation)['env']
            given = set(env) - {'LC_CTYPE', '__CF_USER_TEXT_ENCODING'}  # what Python itself may add to a child
            self.assertEqual(given, {'PATH', 'HOME', 'LC_ALL', 'HTTPS_PROXY', login, adapter.HOSTS[host]['variable']}, host)
            self.assertEqual(env[login], self.ambient[login], "the host's own documented login passes")
            self.assertEqual(set(observation['capture']['environment']), given)
            written = json.dumps(observation)
            self.assertFalse([secret for secret in secrets if secret in written], 'names are recorded, never values')
        named = self.run_case('github-copilot', 'named', None, binary, pass_env=['OWN_SETTING', 'GH_TOKEN'])
        env = self.called(named)['env']
        self.assertEqual((env['OWN_SETTING'], env['GH_TOKEN']), ('named', 'gh-secret'), 'only because the operator named them')
        self.assertNotIn('GITHUB_TOKEN', env)
        self.assertLessEqual({'OWN_SETTING', 'GH_TOKEN'}, set(named['capture']['environment']))
        self.assertNotIn('gh-secret', json.dumps(named))
        with self.assertRaisesRegex(ValueError, '--pass-env names a variable that is not set: MISSING_ONE'):
            self.run_case('codex', 'unset', None, binary, pass_env=['OWN_SETTING', 'MISSING_ONE'])
        self.assertFalse((self.root / 'unset').exists() or (self.root / 'w').exists() and list((self.root / 'w').iterdir()))
        for name in ('GH_TOKEN', 'GITHUB_TOKEN', 'AWS_SECRET_ACCESS_KEY', 'OPENAI_API_KEY'):
            self.assertNotIn(name, adapter.ENVIRONMENT + sum((spec['credentials'] for spec in adapter.HOSTS.values()), ()))
        version = self.stub('if sys.argv[1:] == ["--version"]:\n    print("v1 " + str("GH_TOKEN" in os.environ) + " " + os.environ["HOME"])\n')
        asked = self.run_case('github-copilot', 'version', None, version)['capture']
        self.assertEqual(asked['host_version'], 'v1 False ' + asked['home']['ran_as'], 'the version is asked in the same environment')

    def test_skill_option_installs_into_each_hosts_user_skill_location(self):
        plum, quince = self.skill(), self.skill('quince-roster', [('references/shifts.md', 'early, late\n')])
        binary = self.stub('home = pathlib.Path(os.environ["HOME"])\n'
                           'pathlib.Path("seen.json").write_text(json.dumps(sorted(str(p.relative_to(home)) for p in home.rglob("*") if p.is_file())))\n')
        places = {'claude-code': '.claude/skills', 'codex': '.agents/skills', 'github-copilot': '.copilot/skills'}
        for host, place in places.items():
            observation = self.run_case(host, host, None, binary, skills=[plum, quince])
            seen = json.loads((Path(observation['capture']['workspace']) / 'seen.json').read_text())
            self.assertEqual(seen, [f'{place}/plum-ledger/SKILL.md', f'{place}/quince-roster/SKILL.md', f'{place}/quince-roster/references/shifts.md'])
            recorded = observation['capture']['skills']
            self.assertEqual([(skill['name'], skill['installed'], skill['source']) for skill in recorded],
                             [('plum-ledger', f'{place}/plum-ledger', str(plum.resolve())), ('quince-roster', f'{place}/quince-roster', str(quince.resolve()))])
            self.assertEqual(recorded[0]['sha256'], adapter.tree_digest(plum))
            self.assertTrue((Path(observation['capture']['home']['path']) / place / 'plum-ledger/SKILL.md').is_file(), 'kept with the run')
        none = self.run_case('codex', 'none', None, binary)
        self.assertEqual(none['capture']['skills'], [], 'no --skill is the no-skill arm')
        self.assertEqual(json.loads((Path(none['capture']['workspace']) / 'seen.json').read_text()), [])
        self.assertEqual((plum / 'SKILL.md').read_text().count('PLUM'), 1, 'the source is copied, never moved')

    def test_skill_option_never_installs_a_rubric_and_the_eval_skill_only_by_name(self):
        binary = self.stub('print()\n')
        suite = json.dumps({'scenarios': [{'outcome_criteria': ['x']}]})
        cases = [(self.skill('carries-suite', [('evals/suite.json', suite)]), 'holds a rubric.*evals/suite.json', True),
                 (self.skill('carries-yaml', [('cases.yaml', 'outcome_criteria:\n  - x\n')]), 'holds a rubric.*cases.yaml', True),
                 (self.skill('agent-eval'), 'is or holds the eval skill.*--allow-eval-skill', False),
                 (self.skill('bundle', [('agent-eval/SKILL.md', '---\nname: agent-eval\n---\n')]), 'is or holds the eval skill', False)]
        for number, (source, message, always) in enumerate(cases):
            for allow in (False, True) if always else (False,):
                with self.assertRaisesRegex(ValueError, message):
                    self.run_case('codex', f'refused-{number}', None, binary, skills=[source], allow_eval_skill=allow)
            self.assertFalse((self.root / f'refused-{number}').exists())
        under_test = self.run_case('claude-code', 'under-test', None, binary, skills=[self.root / 'skills/agent-eval'], allow_eval_skill=True)
        self.assertIn('The eval skill was installed for the agent', under_test['capture']['gaps'])
        self.assertEqual(under_test['capture']['skills'][0]['installed'], '.claude/skills/agent-eval')
        (self.root / 'not-a-skill').mkdir()
        with self.assertRaisesRegex(ValueError, 'skill directory holding SKILL.md'):
            self.run_case('codex', 'plain', None, binary, skills=[self.root / 'not-a-skill'])
        (self.root / 'other/plum-ledger').mkdir(parents=True)
        (self.root / 'other/plum-ledger/SKILL.md').write_text('---\nname: plum-ledger\n---\n')
        with self.assertRaisesRegex(ValueError, 'Two skills are named plum-ledger'):
            self.run_case('codex', 'twice', None, binary, skills=[self.skill(), self.root / 'other/plum-ledger'])
        self.assertFalse((self.root / 'plain').exists() or (self.root / 'twice').exists())

    def test_credential_file_is_codex_auth_only_and_never_reaches_the_artifacts(self):
        auth = self.root / 'real-codex/auth.json'
        auth.parent.mkdir()
        auth.write_text('{"tokens": "login-secret"}')
        binary = self.stub(RUN_ONLY + 'auth = pathlib.Path(os.environ["CODEX_HOME"]) / "auth.json"\n'
                           'pathlib.Path("seen.txt").write_text(auth.read_text())\nauth.write_text("refreshed login-secret")\n')
        observation = self.run_case('codex', 'run', None, binary, credential_files=[auth])
        self.assertEqual((Path(observation['capture']['workspace']) / 'seen.txt').read_text(), auth.read_text(), 'the host could log in')
        self.assertEqual(observation['capture']['credential_files'], ['auth.json'])
        target = Path(observation['capture']['workspace']).parent
        self.assertEqual([p for p in (target / 'home').rglob('*') if p.is_file()], [], 'the login is removed before the home is kept')
        self.assertEqual(auth.read_text(), '{"tokens": "login-secret"}', 'your own file is untouched')
        slow = self.stub(RUN_ONLY + 'import time\ntime.sleep(5)\n')
        late = self.run_case('codex', 'late', None, slow, credential_files=[auth], timeout=0.5)
        self.assertFalse(list((Path(late['capture']['home']['path'])).rglob('auth.json')), 'also after a timeout')
        other = self.root / 'real-codex/config.toml'
        other.write_text('model = "x"\n')
        for host, file, message in [('codex', other, 'copies only an existing auth.json for codex'), ('codex', self.root / 'gone/auth.json', 'existing auth.json'),
                                    ('claude-code', auth, 'Pass a login variable instead: ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, CLAUDE_CODE_OAUTH_TOKEN'),
                                    ('github-copilot', auth, 'COPILOT_GITHUB_TOKEN')]:
            with self.assertRaisesRegex(ValueError, message):
                self.run_case(host, 'refused', None, binary, credential_files=[file])
        self.assertFalse((self.root / 'refused').exists())

    def test_request_fixture_overrides_the_option_and_must_be_a_clean_directory(self):
        binary = self.stub('print()\n')
        named, context = self.root / 'named', self.root / 'context'
        for path in (named, context):
            path.mkdir()
            (path / 'which.txt').write_text(path.name)
        both = {**REQUEST, 'fixture': str(named), 'context': {'fixture': str(context)}}
        chosen = self.run_case('codex', 'a', self.fixture, binary, request=both)
        self.assertEqual((Path(chosen['capture']['workspace']) / 'which.txt').read_text(), 'named')
        self.assertEqual(chosen['capture']['fixture_sha256'], adapter.tree_digest(named))
        fallback = self.run_case('codex', 'b', self.fixture, binary, request={**REQUEST, 'context': {'fixture': str(context)}})
        self.assertEqual((Path(fallback['capture']['workspace']) / 'which.txt').read_text(), 'context')
        option = self.run_case('codex', 'c', self.fixture, binary)
        self.assertTrue((Path(option['capture']['workspace']) / 'src/queue.py').is_file())
        for bad in (self.root / 'missing', named / 'which.txt'):
            with self.assertRaisesRegex(ValueError, 'The fixture is not a directory'):
                self.run_case('codex', 'bad', self.fixture, binary, request={**REQUEST, 'fixture': str(bad)})
        (named / 'suite.json').write_text(json.dumps({'scenarios': [{'outcome_criteria': ['x']}]}))
        with self.assertRaisesRegex(ValueError, 'exposes the eval skill or a rubric: suite.json'):
            self.run_case('codex', 'bad', self.fixture, binary, request=both)
        self.assertFalse((self.root / 'bad').exists(), 'refused before anything is created')

    CLAUDE_USAGE = {'input_tokens': 10, 'cache_creation_input_tokens': 200, 'cache_read_input_tokens': 3000, 'output_tokens': 40,
                    'output_tokens_details': {'thinking_tokens': 5}}

    def claude_stub(self, printed, child=True):
        """A stand-in claude: saves a transcript with usage, and a subagent transcript beside it, in the shape observed in December 2026."""
        def said(uuid, message_id, at, **more):
            return {'type': 'assistant', 'uuid': uuid, 'sessionId': 'SID', 'timestamp': f'2026-12-01T00:00:{at}.000Z', **more,
                    'message': {'id': message_id, 'role': 'assistant', 'model': 'model-x', 'usage': self.CLAUDE_USAGE,
                                'content': [{'type': 'text', 'text': uuid}]}}
        main = [{'type': 'user', 'uuid': 'u1', 'sessionId': 'SID', 'timestamp': '2026-12-01T00:00:00.000Z',
                 'message': {'role': 'user', 'content': 'Fix the retry bug.'}},
                said('a1', 'msg_1', '06'), said('a2', 'msg_2', '12')]
        side = [said('k1', 'msg_k', '09', isSidechain=True, agentId='child')]
        lines = lambda rows: '\n'.join(json.dumps(row) for row in rows)
        body = (RUN_ONLY + 'sid = sys.argv[sys.argv.index("--session-id") + 1]\n'
                'project = pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects/-work-project"\n(project / sid / "subagents").mkdir(parents=True)\n'
                f'(project / (sid + ".jsonl")).write_text({lines(main)!r}.replace("SID", sid) + "\\n")\n')
        if child:
            body += f'(project / sid / "subagents/agent-child.jsonl").write_text({lines(side)!r}.replace("SID", sid) + "\\n")\n'
        return self.stub(body + f'print({json.dumps(printed)!r})\n')

    def test_claude_tokens_come_from_the_transcripts_with_the_hosts_own_totals_beside_them(self):
        each = 10 + 200 + 3000 + 40
        printed = {'type': 'result', 'total_cost_usd': 0.25, 'duration_api_ms': 4200, 'num_turns': 2,
                   'modelUsage': {'model-x': {'inputTokens': 30, 'cacheCreationInputTokens': 600, 'cacheReadInputTokens': 9000, 'outputTokens': 120}}}
        observation = self.run_case('claude-code', 'run', None, self.claude_stub(printed))
        usage = observation['capture']['usage']
        self.assertEqual(observation['cost']['tokens'], 3 * each, 'the main thread and the subagent run')
        self.assertEqual(sorted(observation['cost']), ['tokens', 'wall_minutes'])
        self.assertEqual(usage['detail'], {'input_tokens': 3 * 3210, 'cached_input_tokens': 9000, 'cache_write_input_tokens': 600,
                                           'output_tokens': 120, 'reasoning_output_tokens': 15, 'total_tokens': 3 * each})
        self.assertEqual(usage['working_minutes'], 0.2, 'from the main transcript: the subagent overlaps it')
        self.assertEqual(usage['reported'], [{'source': 'stdout', 'usd': 0.25, 'api_seconds': 4.2, 'total_tokens': 3 * each,
                                              'models': ['model-x'], 'turns': 2}])
        self.assertEqual((usage['notes'], observation['capture']['gaps']), ([], []))
        self.assertNotIn('definitions', usage)
        self.assertEqual(evaluate.score({'schema_version': 1, 'scenarios': [{'id': 'fix/queue', 'prompt': 'p', 'outcome_criteria': ['fixed']}]},
                                        None, [observation])['summary']['tokens_observed'], 1)
        printed['modelUsage']['model-x']['outputTokens'] = 500
        differs = self.run_case('claude-code', 'differs', None, self.claude_stub(printed))['capture']['usage']
        self.assertEqual(differs['notes'], [f'The host printed a total of {3 * each + 380} tokens; the session records sum to {3 * each}'])
        alone = self.run_case('claude-code', 'alone', None, self.claude_stub({'type': 'result'}, child=False))
        self.assertEqual((alone['cost']['tokens'], alone['capture']['usage']['reported']), (2 * each, []))
        silent = self.run_case('claude-code', 'silent', None, self.stub('print("{}")\n'))
        self.assertEqual(sorted(silent['cost']), ['wall_minutes'], 'no session, no tokens')
        self.assertEqual((silent['capture']['usage']['tokens'], silent['capture']['usage']['detail']), (None, None))

    def test_codex_usage_comes_from_the_saved_rollout_found_by_thread_id_else_the_stream(self):
        use = {'input_tokens': 1200, 'cached_input_tokens': 800, 'cache_write_input_tokens': 0, 'output_tokens': 40, 'reasoning_output_tokens': 16}
        stream = [{'type': 'thread.started', 'thread_id': 'thread-7'}, {'type': 'turn.completed', 'usage': use}]

        def at(second, kind, payload):
            return {'timestamp': f'2026-12-01T00:00:{second:02d}.000Z', 'type': kind, 'payload': payload}
        rollout = [at(0, 'session_meta', {'id': 'thread-7', 'source': 'exec', 'thread_source': 'user'}),
                   at(0, 'response_item', {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'Fix the retry bug.'}]}),
                   at(9, 'response_item', {'type': 'message', 'role': 'assistant', 'phase': 'final_answer', 'content': [{'type': 'output_text', 'text': 'Fixed.'}]}),
                   at(9, 'token_usage_record', {'response_id': 'r1', 'usage': {**use, 'total_tokens': 1240}, 'thread_token_usage': {'total_tokens': 1240}}),
                   at(9, 'event_msg', {'type': 'task_complete', 'duration_ms': 9000})]
        lines = lambda rows: '\n'.join(json.dumps(row) for row in rows)
        save = (RUN_ONLY + 'day = pathlib.Path(os.environ["CODEX_HOME"]) / "sessions/2026/12/01"\nday.mkdir(parents=True)\n'
                f'(day / "rollout-2026-12-01T00-00-00-thread-7.jsonl").write_text({lines(rollout)!r} + "\\n")\n'
                '(day / "rollout-2026-12-01T00-00-00-another.jsonl").write_text("{}\\n")\n')
        saved = self.run_case('codex', 'saved', None, self.stub(save + f'print({lines(stream)!r})\n'))
        capture = saved['capture']
        self.assertEqual((saved['cost']['tokens'], capture['usage']['working_minutes']), (1240, 0.15))
        self.assertEqual(capture['session_format'], 'exec', 'the stream stays the session of record')
        self.assertEqual((Path(capture['saved_session']).name, capture['saved_session_format']), ('rollout.jsonl', 'rollout'))
        self.assertEqual(capture['usage']['reported'], [{'source': capture['saved_session'], 'total_tokens': 1240, 'turn_seconds': 9.0}])
        self.assertEqual(session.extract(Path(capture['saved_session']), 'rollout')['events'][-1]['text'], 'Fixed.')
        unsaved = self.run_case('codex', 'unsaved', None, self.stub(f'print({lines(stream)!r})\n'))
        self.assertEqual((unsaved['cost']['tokens'], unsaved['capture']['saved_session'], unsaved['capture']['usage']['working_minutes']),
                         (1240, None, None))
        self.assertIn('running total', unsaved['capture']['usage']['notes'][0])
        self.assertEqual(unsaved['capture']['gaps'], [], 'a stream without a saved rollout is still a whole capture')
        plain = self.run_case('codex', 'plain', None, self.stub(f'print({json.dumps(json.dumps(stream[0]))})\n'))
        self.assertNotIn('tokens', plain['cost'])
        self.assertEqual(plain['capture']['usage']['notes'][0], 'No token usage in ' + plain['capture']['session'])
        self.assertNotIn('saved_session', self.run_case('claude-code', 'other', None, self.stub('print()\n'))['capture'])

    def test_copilot_tokens_come_from_the_saved_log_and_its_output_alone_carries_none(self):
        record = {'type': 'session.usage_record', 'id': 'e9', 'timestamp': '2026-12-01T00:00:03.000Z', 'parentId': 'e3',
                  'data': {'usage': {'accounting': {'usageId': 'call-1'}, 'inputTokens': 1200, 'outputTokens': 40, 'cacheReadTokens': 800,
                                     'cacheWriteTokens': 0, 'reasoningTokens': 16}}}
        result = {**self.RESULT, 'usage': {'premiumRequests': 1, 'totalApiDurationMs': 2500, 'sessionDurationMs': 4000}}
        saved = self.run_case('github-copilot', 'saved', None, self.copilot_stub(saved=[*self.COPILOT, record], printed=[result]))
        self.assertEqual(saved['cost']['tokens'], 1240)
        self.assertEqual(saved['capture']['usage']['working_minutes'], 0.017, 'prompt at :02, last agent record at :03')
        self.assertEqual(saved['capture']['usage']['reported'], [{'source': 'stdout', 'premium_requests': 1, 'api_seconds': 2.5, 'session_seconds': 4.0}])
        printed = self.run_case('github-copilot', 'printed', None, self.copilot_stub(printed=[*self.COPILOT, result]))
        self.assertNotIn('tokens', printed['cost'], 'the JSON output carries no per-call usage')
        self.assertEqual(printed['capture']['usage']['notes'], ['No token usage in ' + printed['capture']['session']])

    def test_cli_installs_skills_passes_named_variables_and_can_keep_the_home(self):
        binary = self.stub('print(json.dumps({"type": "thread.started", "thread_id": "t"}))\n')
        (self.root / 'system-temporary').mkdir()

        def call(artifacts, *more, **env):
            return subprocess.run([sys.executable, str(BASE / 'adapter.py'), '--host', 'codex', '--artifacts', str(self.root / artifacts),
                                   '--bin', binary, '--workspace-root', str(self.root / 'w'), *more], input=json.dumps(REQUEST),
                                  capture_output=True, text=True, env={**self.ambient, 'TMPDIR': str(self.root / 'system-temporary'), **env})
        clean = call('a', '--skill', str(self.skill()), '--skill', str(self.skill('quince-roster')), '--pass-env', 'OWN_SETTING',
                     '--home-root', str(self.root / 'h'))
        self.assertEqual(clean.returncode, 0, clean.stderr)
        observation = json.loads(clean.stdout)
        env = self.called(observation)['env']
        self.assertEqual(Path(env['HOME']).parent, (self.root / 'h').resolve())
        self.assertEqual((env['OWN_SETTING'], 'GH_TOKEN' in env, 'GITHUB_TOKEN' in env), ('named', False, False))
        self.assertEqual([skill['installed'] for skill in observation['capture']['skills']], ['.agents/skills/plum-ledger', '.agents/skills/quince-roster'])
        self.assertEqual(observation['capture']['gaps'], [])
        kept = call('b', '--keep-home')
        self.assertEqual(kept.returncode, 0, kept.stderr)
        self.assertEqual(json.loads(kept.stdout)['capture']['home'], {'mode': 'kept'})
        self.assertEqual(self.called(json.loads(kept.stdout))['env']['HOME'], self.ambient['HOME'])
        for number, (more, message) in enumerate([(['--keep-home', '--skill', str(self.root / 'skills/plum-ledger')], 'need the clean home'),
                                                  (['--pass-env', 'NOT_SET'], 'not set: NOT_SET'),
                                                  (['--skill', str(self.skill('agent-eval'))], '--allow-eval-skill'),
                                                  (['--credential-file', str(self.root / 'nowhere/auth.json')], 'existing auth.json')]):
            refused = call(f'refused-{number}', *more)
            self.assertEqual(refused.returncode, 2, more)
            self.assertIn(message, refused.stderr)
            self.assertFalse((self.root / f'refused-{number}').exists())
        allowed = call('c', '--skill', str(self.root / 'skills/agent-eval'), '--allow-eval-skill')
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        self.assertIn('The eval skill was installed for the agent', json.loads(allowed.stdout)['capture']['gaps'])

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
