import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

SKILL = Path(__file__).resolve().parents[3] / 'skills/engineering/agent-eval'
SUITES = Path(__file__).resolve().parents[1] / 'suites'
CATALOGUE = Path(__file__).resolve().parents[3] / 'skills/engineering/auto-drew/eval/catalogue.json'
BASE = SKILL / 'scripts'
sys.path.insert(0, str(BASE))
import evaluate

spec = importlib.util.spec_from_file_location('session_review', BASE / 'session.py')
session = importlib.util.module_from_spec(spec)
spec.loader.exec_module(session)


class SessionTests(unittest.TestCase):
    def write(self, path, rows):
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))

    def test_rollout_public_only_dedup_and_gaps(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'session.jsonl'
            call = {'type': 'response_item', 'payload': {'type': 'custom_tool_call', 'call_id': 'a', 'name': 'exec', 'input': 'read SKILL.md'}}
            self.write(path, [
                {'type': 'session_meta', 'payload': {'id': 'session', 'cwd': temp, 'base_instructions': 'PRIVATE'}},
                {'type': 'response_item', 'payload': {'type': 'reasoning', 'text': 'PRIVATE'}},
                {'type': 'response_item', 'payload': {'type': 'message', 'role': 'developer', 'content': [{'type': 'input_text', 'text': 'PRIVATE'}]}},
                {'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant', 'phase': 'analysis', 'content': [{'type': 'output_text', 'text': 'PRIVATE'}]}},
                {'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant', 'phase': 'commentary', 'content': [{'type': 'output_text', 'text': 'Inspecting source'}]}},
                call, call,
                {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': call['payload']}},
                {'type': 'response_item', 'payload': {'type': 'custom_tool_call_output', 'call_id': 'a', 'output': 'source result'}},
                {'type': 'compacted', 'payload': {'summary': 'PRIVATE'}},
                {'type': 'new_record', 'payload': {'text': 'PRIVATE'}},
            ])
            before = path.read_bytes()
            packet = session.extract(path, 'rollout')
            self.assertEqual(len(packet['events']), 4)
            self.assertEqual(packet['skipped_records']['duplicate'], 1)
            self.assertEqual(packet['events'][2]['evidence'], str(path.resolve()) + ':6')
            self.assertEqual(packet['events'][3]['call_id'], 'a')
            self.assertNotIn('PRIVATE', json.dumps(packet))
            self.assertEqual(len(packet['warnings']), 3)
            self.assertEqual(path.read_bytes(), before)

    def test_exec_keeps_public_actions_and_failures_not_reasoning(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'exec.jsonl'
            self.write(path, [
                {'type': 'thread.started', 'thread_id': 'thread'},
                {'type': 'item.completed', 'item': {'id': 'r', 'type': 'reasoning', 'text': 'PRIVATE'}},
                {'type': 'item.started', 'item': {'id': 'c', 'type': 'command_execution', 'command': 'test'}},
                {'type': 'item.completed', 'item': {'id': 'c', 'type': 'command_execution', 'command': 'test', 'exit_code': 1, 'aggregated_output': 'failed'}},
                {'type': 'item.completed', 'item': {'id': 'm', 'type': 'agent_message', 'text': 'A check failed', 'unknown': 'PRIVATE'}},
                {'type': 'turn.failed', 'error': {'message': 'interrupted'}},
            ])
            packet = session.extract(path, 'exec')
            self.assertEqual(len(packet['events']), 5)
            self.assertEqual(packet['events'][2]['exit_code'], 1)
            self.assertEqual(packet['events'][-1]['kind'], 'turn.failed')
            self.assertNotIn('PRIVATE', json.dumps(packet))

    def claude_fixture(self, temp):
        """Synthetic Claude Code transcript; no real session content."""
        path = Path(temp) / 'abc.jsonl'
        base = {'sessionId': 'abc', 'cwd': temp, 'version': '2.0.0', 'gitBranch': 'main', 'isSidechain': False}

        def record(kind, uuid, **fields):
            return {'type': kind, 'uuid': uuid, 'timestamp': '2026-12-01T00:00:00Z', **base, **fields}
        self.write(path, [
            {'type': 'permission-mode', 'permissionMode': 'default', 'sessionId': 'abc'},
            record('user', 'u1', message={'role': 'user', 'content': 'Fix the queue'}),
            record('user', 'u2', isMeta=True, message={'role': 'user', 'content': [{'type': 'text', 'text': 'PRIVATE skill body'}]}),
            record('user', 'u3', message={'role': 'user', 'content': '<command-name>/clear</command-name> PRIVATE'}),
            record('assistant', 'a1', message={'role': 'assistant', 'model': 'claude-test', 'content': [{'type': 'thinking', 'thinking': 'PRIVATE'}]}),
            record('assistant', 'a2', message={'role': 'assistant', 'content': [{'type': 'tool_use', 'id': 's1', 'name': 'Skill', 'input': {'skill': 'auto-drew'}}]}),
            record('user', 'u4', message={'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 's1', 'content': 'Launching skill'}]}),
            record('assistant', 'a3', message={'role': 'assistant', 'content': [{'type': 'text', 'text': 'Running tests'}, {'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': 'make test'}}]}),
            record('user', 'u5', message={'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'is_error': True, 'content': [{'type': 'text', 'text': 'FAIL'}, {'type': 'image', 'source': 'PRIVATE'}]}, {'type': 'text', 'text': '<system-reminder>PRIVATE</system-reminder>'}]}),
            record('system', 'c1', subtype='compact_boundary', content='Conversation compacted'),
            record('user', 'u6', isCompactSummary=True, message={'role': 'user', 'content': 'This session is being continued from a previous conversation. PRIVATE summary'}),
            record('assistant', 'a4', isSidechain=True, agentId='child', message={'role': 'assistant', 'content': [{'type': 'text', 'text': 'Child finding'}]}),
            {'type': 'new-record', 'sessionId': 'abc', 'text': 'PRIVATE'},
            {'type': 'api-request-blob', 'sessionId': 'abc', 'message': {'content': 'PRIVATE'}},
        ])
        child = Path(temp) / 'abc/subagents/agent-child.jsonl'
        child.parent.mkdir(parents=True)
        self.write(child, [record('user', 'k1', isSidechain=True, agentId='child', message={'role': 'user', 'content': 'Research the queue'})])
        return path, child

    def test_claude_public_events_and_gaps(self):
        with tempfile.TemporaryDirectory() as temp:
            path, child = self.claude_fixture(temp)
            before = path.read_bytes()
            packet = session.extract(path, 'claude')
            events = packet['events']
            self.assertNotIn('PRIVATE', json.dumps(packet))
            self.assertEqual(events[0]['kind'], 'session_meta')
            self.assertEqual((events[0]['id'], events[0]['model'], events[0]['git_branch']), ('abc', 'claude-test', 'main'))
            self.assertEqual([e['kind'] for e in events[1:]],
                             ['message', 'tool_use', 'tool_result', 'message', 'tool_use', 'tool_result', 'message'])
            skill = events[2]
            self.assertEqual((skill['name'], skill['input']), ('Skill', {'skill': 'auto-drew'}))
            self.assertEqual(skill['evidence'], str(path.resolve()) + ':6')
            self.assertEqual(events[5]['name'], 'Bash')
            self.assertEqual(events[5]['evidence'], events[4]['evidence'])
            self.assertEqual((events[6]['call_id'], events[6]['output'], events[6]['is_error']), ('t1', 'FAIL', True))
            self.assertEqual(events[-1], {**events[-1], 'text': 'Child finding', 'sidechain': True, 'agent_id': 'child'})
            warnings = '\n'.join(packet['warnings'])
            for expected in ['Compaction occurred', 'Sidechain', 'Unsupported claude record: new-record', 'Non-text tool result']:
                self.assertIn(expected, warnings)
            self.assertEqual(packet['child_sessions'], [str(child.resolve())])
            self.assertEqual(path.read_bytes(), before)
            case = {'id': 'case', 'outcome_criteria': []}
            evidence, _ = session.prepare([path], 'claude', case, 'test')
            self.assertEqual(evidence['gaps'], [f'Child session not extracted (add it with --session): {child.resolve()}'])
            evidence, _ = session.prepare([path, child], 'claude', case, 'test')
            self.assertEqual(evidence['gaps'], [])
            self.assertTrue(evidence['sources'][1]['events'][1]['sidechain'])

    def test_every_model_seen_and_the_suite_hash_are_recorded_in_the_evidence_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            claude, rollout, suite = root / 'abc.jsonl', root / 'rollout.jsonl', root / 'suite.json'

            def said(uuid, model):
                return {'type': 'assistant', 'uuid': uuid, 'sessionId': 'abc',
                        'message': {'role': 'assistant', 'model': model, 'content': [{'type': 'text', 'text': uuid}]}}
            self.write(claude, [said('a1', 'model-b'), said('a2', 'model-a'), said('a3', 'model-b'), said('a4', '<synthetic>')])
            self.write(rollout, [{'type': 'session_meta', 'payload': {'id': 's', 'cwd': temp}},
                                 {'type': 'turn_context', 'payload': {'turn_id': '1', 'model': 'model-c'}},
                                 {'type': 'turn_context', 'payload': {'turn_id': '2', 'model': 'model-a'}}])
            suite.write_text('{"schema_version": 1}\n')
            case = {'id': 'case', 'outcome_criteria': ['done']}
            self.assertEqual(session.extract(claude, 'claude')['models'], ['model-a', 'model-b'])
            self.assertEqual(session.extract(claude, 'claude')['events'][0]['model'], 'model-b', 'the first model stays on the metadata')
            self.assertEqual(session.extract(rollout, 'rollout')['models'], ['model-a', 'model-c'])
            packet, observation = session.prepare([claude], 'claude', case, 'run', suite_path=suite)
            self.assertEqual(packet['models'], ['model-a', 'model-b'])
            self.assertEqual(packet['suite_sha256'], hashlib.sha256(suite.read_bytes()).hexdigest())
            self.assertEqual(sorted(observation), ['actions', 'case_id', 'complete', 'cost', 'coverage', 'decisions',
                                                   'invocations', 'label', 'outcome', 'provenance', 'questions', 'rubric_exposed'])
            self.write(root / 'exec.jsonl', [{'type': 'thread.started', 'thread_id': 't'}])
            packet, _ = session.prepare([root / 'exec.jsonl'], 'exec', case, 'run')
            self.assertEqual((packet['models'], packet['suite_sha256']), ([], None))

    def test_models_span_every_source_of_a_task(self):
        with tempfile.TemporaryDirectory() as temp:
            first, second = Path(temp) / 'one.jsonl', Path(temp) / 'two.jsonl'
            for path, model in [(first, 'model-z'), (second, 'model-y')]:
                self.write(path, [{'type': 'session_meta', 'payload': {'id': path.stem, 'model': model}}])
            packet, _ = session.prepare([first, second], 'rollout', {'id': 'case', 'outcome_criteria': []}, 'run')
            self.assertEqual(packet['models'], ['model-y', 'model-z'])

    def test_claude_rejects_invalid_message_shape(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'bad.jsonl'
            self.write(path, [{'type': 'user', 'sessionId': 'abc', 'message': {'role': 'user', 'content': 7}}])
            with self.assertRaises(ValueError):
                session.extract(path, 'claude')

    def test_skeleton_cannot_score_success_and_todo_is_current_snapshot(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'session.jsonl'
            todo = Path(temp) / 'TODO.md'
            todo.write_text('- [x] Claimed done\n')
            self.write(path, [{'type': 'thread.started', 'thread_id': 'thread'}, {'type': 'turn.completed'}])
            suite = evaluate.load(SUITES / 'scenarios.json')
            case = dict(suite['scenarios'][0])
            first, *rest = case['outcome_criteria']
            case['outcome_criteria'] = [{'id': first, 'kind': 'intent', 'severity': 'critical'}, *rest]
            packet, obs = session.prepare([path], 'exec', case, 'test', [todo])
            self.assertEqual(list(obs['outcome']), [first, *rest])
            self.assertEqual(obs['cost'], {})
            self.assertFalse(obs['complete'])
            self.assertFalse(any(obs['coverage'].values()))
            self.assertEqual(obs['invocations'], [])
            self.assertEqual(packet['todo_snapshots'][0]['text'], todo.read_text())
            self.assertIn('not historical', packet['todo_snapshots'][0]['scope'])
            report = evaluate.score({'schema_version': 1, 'scenarios': [case]}, evaluate.load(CATALOGUE), [obs])
            self.assertIsNone(report['summary']['routing_pass_rate'])
            self.assertIsNone(report['summary']['task_success_rate'])
            self.assertIsNone(report['summary']['zero_ceremony_pass_rate'])
            for content in [json.dumps(obs, indent=2), json.dumps([obs]), json.dumps(obs) + '\n' + json.dumps(obs)]:
                output = Path(temp) / 'observation.json'
                output.write_text(content)
                self.assertEqual(evaluate.read_observations(output)[0], obs)

    def test_cli_refuses_overwrite_and_missing_case_without_creating_output(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'exec.jsonl'
            output = Path(temp) / 'review'
            self.write(path, [{'type': 'thread.started', 'thread_id': 'thread'}])
            args = [sys.executable, str(BASE / 'session.py'), '--format', 'exec', '--session', str(path),
                    '--suite', str(SUITES / 'scenarios.json'), '--case-id', 'queue-walkthrough', '--label', 'test', '--output', str(output)]
            subprocess.run(args, check=True, capture_output=True)
            self.assertEqual(json.loads((output / 'evidence.json').read_text())['suite_sha256'],
                             hashlib.sha256((SUITES / 'scenarios.json').read_bytes()).hexdigest())
            before = (output / 'observation.json').read_bytes()
            second = subprocess.run(args, capture_output=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertEqual((output / 'observation.json').read_bytes(), before)
            args[args.index('queue-walkthrough')] = 'missing'
            args[-1] = str(Path(temp) / 'new')
            self.assertNotEqual(subprocess.run(args, capture_output=True).returncode, 0)
            self.assertFalse((Path(temp) / 'new').exists())

    def test_invalid_format_input_and_duplicate_source_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'session.jsonl'
            path.write_text('{"type":')
            with self.assertRaises(ValueError):
                session.extract(path, 'rollout')
            self.write(path, [{'type': 'thread.started', 'thread_id': 'thread'}])
            with self.assertRaises(ValueError):
                session.extract(path, 'rollout')
            with self.assertRaises(ValueError):
                session.prepare([path, path], 'exec', {'id': 'case'}, 'test')

    def test_default_store_is_shared_and_project_paths_do_not_collide(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(Path, 'home', return_value=root):
                first = session.review_directory(root / 'a/repo', '../../case', 'baseline')
                second = session.review_directory(root / 'b/repo', '../../case', 'baseline')
            store = (root / '.agent/agent-eval').resolve()
            self.assertTrue(first.is_relative_to(store))
            self.assertTrue(second.is_relative_to(store))
            self.assertNotEqual(first.parent.parent, second.parent.parent)
            self.assertNotIn('..', first.relative_to(store).parts)
            self.assertFalse(store.exists())

    def test_cli_default_layout_with_explicit_store_leaves_project_untouched(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = root / 'project'
            project.mkdir()
            raw = root / 'exec.jsonl'
            self.write(raw, [{'type': 'thread.started', 'thread_id': 'test'}])
            store = root / 'shared'
            subprocess.run([sys.executable, str(BASE / 'session.py'), '--format', 'exec',
                            '--session', str(raw), '--suite', str(SUITES / 'scenarios.json'), '--case-id', 'queue-walkthrough',
                            '--label', 'baseline', '--store', str(store)],
                           cwd=project, check=True, capture_output=True)
            observations = list(store.rglob('observation.json'))
            self.assertEqual(len(observations), 1)
            packet = json.loads(observations[0].with_name('evidence.json').read_text())
            self.assertEqual(packet['project'], str(project.resolve()))
            self.assertEqual(list(project.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
