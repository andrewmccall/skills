"""The reference adapter against stub host CLIs. No live agent runs here."""
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
        self.assertEqual(Path(called['cwd']).resolve(), (target / 'workspace').resolve())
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

    def test_failures_and_unreadable_hosts_are_gaps_not_successes(self):
        binary = self.stub('sys.exit(3)\n')
        observation = adapter.run(REQUEST, 'claude-code', self.root / 'a', None, binary, claude_config=self.root / 'none')
        self.assertEqual(len(observation['capture']['gaps']), 2)
        self.assertIsNone(observation['capture']['session'])
        observation = adapter.run(REQUEST, 'github-copilot', self.root / 'b', None, self.stub('print("{}")\n'))
        self.assertIn('no reader for Copilot CLI', observation['capture']['gaps'][0])
        self.assertIsNone(observation['capture']['session_format'])
        slow = self.stub('import time\ntime.sleep(5)\n')
        observation = adapter.run(REQUEST, 'codex', self.root / 'c', None, slow, timeout=0.5)
        self.assertIn('timed out', observation['capture']['gaps'][0])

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


if __name__ == '__main__':
    unittest.main()
