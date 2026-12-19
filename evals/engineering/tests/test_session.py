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
            self.assertEqual(sorted(observation), ['actions', 'case_id', 'complete', 'cost', 'coverage', 'decisions', 'invocations',
                                                   'label', 'models', 'outcome', 'provenance', 'questions', 'rubric_exposed'])
            self.assertEqual(observation['models'], ['model-a', 'model-b'], 'what the records name, copied from the evidence')
            self.assertEqual(evaluate.score({'schema_version': 1, 'scenarios': [{**case, 'prompt': 'p'}]}, None,
                                            [observation])['cases'][0]['models'], ['model-a', 'model-b'])
            self.write(root / 'exec.jsonl', [{'type': 'thread.started', 'thread_id': 't'}])
            packet, observation = session.prepare([root / 'exec.jsonl'], 'exec', case, 'run')
            self.assertEqual((packet['models'], packet['suite_sha256']), ([], None))
            self.assertIsNone(observation['models'], 'unrecorded is null, never an empty claim')
            self.assertEqual(evaluate.score({'schema_version': 1, 'scenarios': [{**case, 'prompt': 'p'}]}, None,
                                            [observation])['cases'][0]['models'], [])

    def test_models_span_every_source_of_a_task(self):
        with tempfile.TemporaryDirectory() as temp:
            first, second = Path(temp) / 'one.jsonl', Path(temp) / 'two.jsonl'
            for path, model in [(first, 'model-z'), (second, 'model-y')]:
                self.write(path, [{'type': 'session_meta', 'payload': {'id': path.stem, 'model': model}}])
            packet, _ = session.prepare([first, second], 'rollout', {'id': 'case', 'outcome_criteria': []}, 'run')
            self.assertEqual(packet['models'], ['model-y', 'model-z'])

    def copilot_fixture(self, temp, name='events.jsonl', extra=()):
        """Synthetic Copilot CLI event log in the shape the CLI wrote in December 2026; no real session content."""
        path = Path(temp) / name
        rows, previous = [], None

        def record(kind, data, **envelope):
            nonlocal previous
            rows.append({'type': kind, 'data': data, 'id': f'e{len(rows)}', 'timestamp': '2026-12-01T00:00:00.000Z',
                         'parentId': previous, **envelope})
            previous = rows[-1]['id']
        record('session.start', {'sessionId': 'sid-1', 'version': 1, 'producer': 'copilot-agent', 'copilotVersion': '1.0.0',
                                 'selectedModel': 'model-b', 'context': {'cwd': temp, 'branch': 'main'}})
        record('session.context_changed', {'cwd': temp})
        record('instruction.update', {'content': '<system_reminder>PRIVATE</system_reminder>', 'authority': 'runtime'})
        record('user.message', {'content': 'Fix the queue', 'transformedContent': '<current_datetime>PRIVATE</current_datetime>\n\nFix the queue',
                                'messageId': 'm0', 'turnId': '0'})
        record('system.message', {'role': 'system', 'content': 'PRIVATE system prompt'})
        record('assistant.turn_start', {'turnId': '0'})
        record('session.tool_baseline', {'model': 'model-hidden', 'tools': [{'name': 'view'}]})
        record('session.usage_record', {'usage': {'model': 'model-b'}})
        record('assistant.reasoning', {'reasoningId': 'r', 'content': 'PRIVATE thinking'})
        record('assistant.message', {'messageId': 'm1', 'model': 'model-b', 'content': '', 'reasoningText': 'PRIVATE', 'reasoningOpaque': 'PRIVATE',
                                     'encryptedContent': 'PRIVATE', 'turnId': '0',
                                     'toolRequests': [{'toolCallId': 'call-1', 'name': 'view', 'arguments': {'path': 'queue.py'},
                                                       'type': 'function', 'intentionSummary': 'view the file'}]})
        record('tool.execution_start', {'toolCallId': 'call-1', 'toolName': 'view', 'arguments': {'path': 'queue.py'}, 'turnId': '0'})
        record('tool.execution_complete', {'toolCallId': 'call-1', 'success': True, 'turnId': '0',
                                           'result': {'content': 'retries = 0\n', 'detailedContent': 'PRIVATE diff'},
                                           'toolTelemetry': {'properties': {'command': 'PRIVATE'}}})
        record('assistant.turn_end', {'turnId': '0'})
        record('session.model_change', {'previousModel': 'model-b', 'newModel': 'model-a'})
        record('assistant.message', {'messageId': 'm2', 'model': 'model-a', 'content': 'Running tests', 'turnId': '1',
                                     'toolRequests': [{'toolCallId': 'call-2', 'name': 'bash', 'arguments': {'command': 'make test'}}]})
        record('tool.execution_start', {'toolCallId': 'call-2', 'toolName': 'bash', 'arguments': {'command': 'make test'}})
        record('tool.execution_complete', {'toolCallId': 'call-2', 'success': False, 'error': {'message': 'exit 2', 'code': 'failure'},
                                           'result': {'content': 'FAIL', 'contents': [{'type': 'image'}]}})
        record('assistant.message', {'messageId': 'm3', 'model': 'model-a', 'content': 'A check failed', 'toolRequests': []})
        for row in extra:
            record(*row[:2], **(row[2] if len(row) > 2 else {}))
        record('session.shutdown', {'shutdownType': 'routine', 'currentModel': 'model-hidden'})
        self.write(path, rows)
        return path, rows

    def test_copilot_public_events_only(self):
        with tempfile.TemporaryDirectory() as temp:
            path, rows = self.copilot_fixture(temp)
            before = path.read_bytes()
            packet = session.extract(path, 'copilot')
            events = packet['events']
            self.assertNotIn('PRIVATE', json.dumps(packet))
            self.assertEqual(events[0], {'kind': 'session_meta', 'id': 'sid-1', 'cli_version': '1.0.0', 'model': 'model-b', 'cwd': temp,
                                         'git_branch': 'main', 'evidence': f'{path.resolve()}:1', 'timestamp': '2026-12-01T00:00:00.000Z'})
            self.assertEqual([e['kind'] for e in events[1:]],
                             ['message', 'tool_use', 'tool_result', 'message', 'tool_use', 'tool_result', 'message'])
            self.assertEqual((events[1]['role'], events[1]['text']), ('user', 'Fix the queue'))
            self.assertEqual({k: events[2][k] for k in ('id', 'name', 'input')}, {'id': 'call-1', 'name': 'view', 'input': {'path': 'queue.py'}})
            self.assertEqual(events[2]['evidence'], f'{path.resolve()}:10', 'the request in the assistant message; its start record is the duplicate')
            self.assertEqual(packet['skipped_records']['duplicate'], 2)
            self.assertEqual({k: events[3][k] for k in ('call_id', 'output', 'is_error')}, {'call_id': 'call-1', 'output': 'retries = 0\n', 'is_error': False})
            self.assertEqual((events[4]['text'], events[4]['evidence']), ('Running tests', events[5]['evidence']))
            self.assertEqual({k: events[6][k] for k in ('call_id', 'output', 'is_error', 'error')},
                             {'call_id': 'call-2', 'output': 'FAIL', 'is_error': True, 'error': 'exit 2'})
            self.assertEqual(packet['models'], ['model-a', 'model-b'], 'models the run used, not ones housekeeping records mention')
            self.assertEqual(packet['warnings'], ['Non-text tool result content was omitted; inspect original attachments if needed.'])
            self.assertEqual(path.read_bytes(), before)
            # The CLI's JSON output is the same records plus transient ones and a closing result line.
            printed = Path(temp) / 'stdout.jsonl'
            visible = [row for row in rows if row['type'] != 'system.message']
            visible.insert(1, {'type': 'session.skills_loaded', 'ephemeral': True, 'data': {'skills': [{'name': 'PRIVATE'}]}, 'id': 'x1', 'parentId': 'e0'})
            visible.insert(9, {'type': 'assistant.message_delta', 'ephemeral': True, 'data': {'deltaContent': 'PRIVATE'}, 'id': 'x2', 'parentId': 'e0'})
            self.write(printed, [*visible, {'type': 'result', 'timestamp': '2026-12-01T00:00:09.000Z', 'sessionId': 'sid-1', 'exitCode': 0}])
            again = session.extract(printed, 'copilot')
            strip = lambda found: [{k: v for k, v in e.items() if k != 'evidence'} for e in found['events']]
            self.assertEqual(strip(again), strip(packet))
            self.assertEqual(again['warnings'], packet['warnings'])
            evidence, observation = session.prepare([path], 'copilot', {'id': 'case', 'outcome_criteria': []}, 'run')
            self.assertEqual((evidence['models'], observation['models'], evidence['gaps']), (['model-a', 'model-b'], ['model-a', 'model-b'], []))

    def test_copilot_schema_derived_records_carry_names_and_ids_only(self):
        with tempfile.TemporaryDirectory() as temp:
            path, _ = self.copilot_fixture(temp, extra=[
                ('skill.invoked', {'name': 'tdd', 'path': '/skills/tdd/SKILL.md', 'content': 'PRIVATE skill body', 'trigger': 'agent-invoked',
                                   'allowedTools': ['PRIVATE'], 'description': 'PRIVATE'}),
                ('user.message', {'content': 'PRIVATE skill body', 'source': 'skill-tdd'}),
                ('user.message', {'content': 'Research the queue', 'source': 'agent-7', 'agentAuthored': True}),
                ('subagent.started', {'toolCallId': 'call-3', 'agentName': 'explore', 'agentDisplayName': 'Explore', 'agentDescription': 'PRIVATE',
                                      'model': 'model-hidden'}),
                ('assistant.message', {'messageId': 'm4', 'content': 'Child finding', 'toolRequests': []}, {'agentId': 'child-1'}),
                ('subagent.completed', {'toolCallId': 'call-3', 'agentName': 'explore', 'agentDisplayName': 'Explore', 'totalTokens': 9}),
                ('subagent.failed', {'toolCallId': 'call-4', 'agentName': 'task', 'agentDisplayName': 'Task', 'error': 'PRIVATE'}),
                ('session.error', {'errorType': 'rate_limit', 'message': 'Too many requests', 'stack': 'PRIVATE'}),
                ('abort', {'reason': 'user_initiated'}),
                ('session.compaction_start', {'model': 'model-hidden'}),
                ('session.compaction_complete', {'success': True, 'summaryContent': 'PRIVATE summary'}),
                ('assistant.message', {'messageId': 'm5', 'content': 'Replayed', 'toolRequests': []}, {'checkpoint': True}),
                ('hook.start', {'hookInvocationId': 'PRIVATE'}),
                ('tool.user_requested', {'toolCallId': 'u1', 'toolName': 'bash', 'arguments': 'PRIVATE'}),
            ])
            packet = session.extract(path, 'copilot')
            self.assertNotIn('PRIVATE', json.dumps(packet))
            self.assertNotIn('model-hidden', json.dumps(packet))
            tail = [{k: v for k, v in e.items() if k not in ('evidence', 'timestamp')} for e in packet['events'][8:]]
            self.assertEqual(tail, [
                {'kind': 'skill.invoked', 'name': 'tdd', 'path': '/skills/tdd/SKILL.md', 'trigger': 'agent-invoked'},
                {'kind': 'message', 'role': 'user', 'text': 'Research the queue', 'source': 'agent-7'},
                {'kind': 'subagent.started', 'call_id': 'call-3', 'name': 'explore'},
                {'kind': 'message', 'role': 'assistant', 'text': 'Child finding', 'sidechain': True, 'agent_id': 'child-1'},
                {'kind': 'subagent.completed', 'call_id': 'call-3', 'name': 'explore'},
                {'kind': 'subagent.failed', 'call_id': 'call-4', 'name': 'task'},
                {'kind': 'session.error', 'error_type': 'rate_limit', 'message': 'Too many requests'},
                {'kind': 'abort', 'reason': 'user_initiated'},
                {'kind': 'message', 'role': 'assistant', 'text': 'Replayed'},
            ])
            warnings = '\n'.join(packet['warnings'])
            for expected in ['Compaction occurred', 'Sidechain', 'Replay checkpoint', 'Unsupported copilot record: hook.start',
                             'Unsupported copilot record: tool.user_requested']:
                self.assertIn(expected, warnings)
            self.assertEqual(packet['skipped_records']['user.message'], 1, 'the hidden skill injection')

    def test_copilot_rejects_invalid_shapes_and_a_log_without_public_records(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'events.jsonl'
            for row in [{'type': 'user.message', 'data': {'content': 7}}, {'type': 'user.message', 'data': 'text'},
                        {'type': 'assistant.message', 'data': {'content': None}},
                        {'type': 'assistant.message', 'data': {'content': '', 'toolRequests': ['view']}}]:
                self.write(path, [row])
                with self.assertRaises(ValueError, msg=row):
                    session.extract(path, 'copilot')
            # A run that could not start prints only the closing result line.
            self.write(path, [{'type': 'result', 'sessionId': 's', 'exitCode': 1}, {'type': 'system.message', 'data': {'content': 'x'}}])
            with self.assertRaisesRegex(ValueError, 'no supported public events for copilot'):
                session.extract(path, 'copilot')
            good, _ = self.copilot_fixture(temp, 'good.jsonl')
            output = Path(temp) / 'review'
            subprocess.run([sys.executable, str(BASE / 'session.py'), '--format', 'copilot', '--session', str(good), '--profile', 'none',
                            '--suite', str(SUITES / 'scenarios.json'), '--case-id', 'queue-walkthrough', '--label', 'run',
                            '--output', str(output)], check=True, capture_output=True)
            self.assertEqual(json.loads((output / 'evidence.json').read_text())['sources'][0]['format'], 'copilot')
            self.assertEqual(json.loads((output / 'observation.json').read_text())['models'], ['model-a', 'model-b'])

    CASE = {'id': 'case', 'outcome_criteria': []}

    def stamped(self, second, row):
        """A record at a number of seconds into a synthetic session."""
        return {'timestamp': f'2026-12-01T00:{second // 60:02d}:{second % 60:02d}.000Z', **row}

    def claude_usage_fixture(self, temp, reported=9750):
        """A synthetic Claude Code transcript with usage and timestamps in the shape observed in December 2026, and a subagent run."""
        use = {'input_tokens': 10, 'cache_creation_input_tokens': 200, 'cache_read_input_tokens': 3000, 'output_tokens': 40,
               'output_tokens_details': {'thinking_tokens': 5}}

        def said(second, uuid, message_id, content, **more):
            return self.stamped(second, {'type': 'assistant', 'uuid': uuid, 'sessionId': 'abc', **more,
                                         'message': {'id': message_id, 'role': 'assistant', 'model': 'model-x', 'usage': use, 'content': content}})

        def asked(second, uuid, content, **more):
            return self.stamped(second, {'type': 'user', 'uuid': uuid, 'sessionId': 'abc', **more, 'message': {'role': 'user', 'content': content}})
        path, child = Path(temp) / 'abc.jsonl', Path(temp) / 'abc/subagents/agent-child.jsonl'
        self.write(path, [
            asked(0, 'u1', 'Fix the queue'),
            said(10, 'a1', 'msg_1', [{'type': 'text', 'text': 'Reading'}]),
            said(12, 'a2', 'msg_1', [{'type': 'tool_use', 'id': 't1', 'name': 'Read', 'input': {'file_path': 'queue.py'}}]),  # one response, two records
            asked(20, 'u2', [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'retries = 0'}]),
            self.stamped(25, {'type': 'attachment', 'attachment': {'type': 'queued_command', 'commandMode': 'prompt', 'prompt': 'Also the tests'}}),
            said(30, 'a3', 'msg_2', [{'type': 'text', 'text': 'Fixed'}]),
            self.stamped(31, {'type': 'assistant', 'uuid': 'a4', 'sessionId': 'abc',
                              'message': {'id': 'x', 'role': 'assistant', 'model': '<synthetic>', 'usage': {'input_tokens': 7, 'output_tokens': 7},
                                          'content': [{'type': 'text', 'text': 'A notice the harness wrote'}]}}),
            asked(631, 'u3', 'Also the tests'),  # ten minutes later
            said(641, 'a5', 'msg_3', [{'type': 'text', 'text': 'Done'}]),
            self.stamped(700, {'type': 'cost-state', 'sessionId': 'abc', 'totalCostUSD': 0.5, 'totalAPIDuration': 12000,
                               'modelUsage': {'model-x': {'inputTokens': 30, 'cacheReadInputTokens': 9000, 'cacheCreationInputTokens': 600,
                                                          'outputTokens': reported - 9630}}}),
        ])
        child.parent.mkdir(parents=True)
        self.write(child, [asked(13, 'k1', 'Research the queue', isSidechain=True, agentId='child'),
                           said(18, 'k2', 'msg_k', [{'type': 'text', 'text': 'Found'}], isSidechain=True, agentId='child')])
        return path, child

    def test_claude_tokens_are_counted_once_a_response_and_idle_time_is_left_out(self):
        with tempfile.TemporaryDirectory() as temp:
            path, child = self.claude_usage_fixture(temp)
            source = session.extract(path, 'claude')
            self.assertEqual(source['usage'], {'input_tokens': 9630, 'cached_input_tokens': 9000, 'cache_write_input_tokens': 600, 'output_tokens': 120,
                                               'reasoning_output_tokens': 15, 'total_tokens': 9750, 'requests': 3,
                                               'basis': 'usage on assistant records, one per message id'})
            self.assertEqual(source['reported'], {'usd': 0.5, 'api_seconds': 12.0, 'total_tokens': 9750, 'models': ['model-x']})
            self.assertEqual(source['timing'], {'working_seconds': 41.0, 'spans': 2, 'elapsed_seconds': 700.0, 'first_record_at': '2026-12-01T00:00:00+00:00'},
                             'prompt to last agent record, twice: the ten minutes between are the human, and a queued prompt opens no span')
            self.assertNotIn('child', source)
            side = session.extract(child, 'claude')
            self.assertEqual((side['child'], side['usage']['total_tokens'], side['reported']), (True, 3250, None))
            packet, observation = session.prepare([path], 'claude', self.CASE, 'run')
            self.assertEqual((packet['usage']['tokens'], packet['usage']['detail']['total_tokens']), (None, 9750))
            self.assertEqual(packet['usage']['notes'], ['Tokens are left out: 1 child session(s) are not extracted'])
            self.assertEqual(observation['cost'], {'wall_minutes': 0.683}, 'a part of the task is not its token count')
            packet, observation = session.prepare([path, child], 'claude', self.CASE, 'run')
            self.assertEqual(observation['cost'], {'tokens': 13000, 'wall_minutes': 0.683}, 'the child adds tokens; its time overlaps the parent')
            self.assertEqual(observation['started_at'], '2026-12-01T00:00:00+00:00', 'the work began at the earliest record of the task itself')
            self.assertEqual(packet['usage']['detail'], {'input_tokens': 12840, 'cached_input_tokens': 12000, 'cache_write_input_tokens': 800,
                                                         'output_tokens': 160, 'reasoning_output_tokens': 20, 'total_tokens': 13000})
            self.assertEqual(packet['usage']['reported'], [{'source': str(path.resolve()), **source['reported']}])
            self.assertEqual((packet['usage']['notes'], packet['usage']['definitions']), ([], session.DEFINITIONS))
            self.assertEqual(evaluate.score({'schema_version': 1, 'scenarios': [{'id': 'case', 'prompt': 'p', 'outcome_criteria': ['done']}]}, None,
                                            [{**observation, 'outcome': {}}])['summary']['tokens_observed'], 1, 'the prefilled cost is valid')

    def test_host_total_that_differs_from_the_records_is_noted_not_substituted(self):
        with tempfile.TemporaryDirectory() as temp:
            path, _ = self.claude_usage_fixture(temp, reported=9999)
            (Path(temp) / 'abc/subagents/agent-child.jsonl').unlink()
            packet, observation = session.prepare([path], 'claude', self.CASE, 'run')
            self.assertEqual(observation['cost']['tokens'], 9750)
            self.assertEqual(packet['usage']['notes'], [f'The host reports 9999 tokens for {path.resolve()}; its records sum to 9750'])

    def test_sources_without_usage_or_timestamps_leave_the_cost_out(self):
        with tempfile.TemporaryDirectory() as temp:
            path, _ = self.claude_fixture(temp)  # one timestamp throughout, no usage
            (Path(temp) / 'abc/subagents/agent-child.jsonl').unlink()
            packet, observation = session.prepare([path], 'claude', self.CASE, 'run')
            self.assertEqual((observation['cost'], packet['usage']['tokens'], packet['usage']['detail']), ({'wall_minutes': 0.0}, None, None))
            self.assertEqual(packet['usage']['notes'], [f'No token usage in {path.resolve()}'])
            bare = Path(temp) / 'bare.jsonl'
            self.write(bare, [{'type': 'user', 'uuid': 'u', 'sessionId': 'b', 'message': {'role': 'user', 'content': 'Hello'}}])
            packet, observation = session.prepare([bare], 'claude', self.CASE, 'run')
            self.assertEqual(observation['cost'], {})
            self.assertEqual(packet['usage']['notes'], [f'No token usage in {bare.resolve()}', f'No usable timestamps in {bare.resolve()}'])
            (Path(temp) / 'counted').mkdir()
            counted, child = self.claude_usage_fixture(Path(temp) / 'counted')
            both, observation = session.prepare([counted, child, bare], 'claude', self.CASE, 'run')
            self.assertEqual(observation['cost'], {}, 'one source without the figure withholds the sum')
            self.assertEqual(both['usage']['detail']['total_tokens'], 13000, 'what was counted stays in the evidence')

    def test_copilot_usage_records_shutdown_totals_and_working_time(self):
        with tempfile.TemporaryDirectory() as temp:
            path, rows = Path(temp) / 'events.jsonl', []

            def record(second, kind, data, **more):
                rows.append(self.stamped(second, {'type': kind, 'data': data, 'id': f'e{len(rows)}', 'parentId': f'e{len(rows) - 1}', **more}))

            def used(second, identity):
                record(second, 'session.usage_record', {'usage': {'model': 'model-b', 'accounting': {'usageId': identity}, 'inputTokens': 1200,
                                                                  'outputTokens': 40, 'cacheReadTokens': 800, 'cacheWriteTokens': 0,
                                                                  'reasoningTokens': 16, 'cost': 1, 'duration': 900}})
            record(0, 'session.start', {'sessionId': 'sid-1', 'selectedModel': 'model-b', 'context': {'cwd': temp}})
            record(2, 'user.message', {'content': 'Fix the queue'})
            record(2, 'assistant.turn_start', {'turnId': '0'})
            used(5, 'call-a')
            used(5, 'call-a')  # the same call recorded twice counts once
            record(5, 'assistant.message', {'messageId': 'm1', 'model': 'model-b', 'content': 'Fixed', 'toolRequests': []})
            record(6, 'user.message', {'content': 'A notice', 'source': 'system'})  # written by the harness: not a prompt
            record(300, 'user.message', {'content': 'Also the tests'})
            used(304, 'call-b')
            record(304, 'assistant.message', {'messageId': 'm2', 'model': 'model-b', 'content': 'Done', 'toolRequests': []})
            record(305, 'session.shutdown', {'shutdownType': 'routine', 'totalNanoAiu': 1500000000, 'totalPremiumRequests': 2, 'totalApiDurationMs': 7000,
                                             'accountingSnapshot': {'aiCreditsStatus': 'unavailable'},
                                             'modelMetrics': {'model-b': {'usage': {'inputTokens': 2400, 'outputTokens': 80, 'cacheReadTokens': 1600}}},
                                             'agentMetrics': {'main': {}, 'explore': {}}})
            self.write(path, rows)
            source = session.extract(path, 'copilot')
            self.assertEqual(source['usage'], {'input_tokens': 2400, 'cached_input_tokens': 1600, 'cache_write_input_tokens': 0, 'output_tokens': 80,
                                               'reasoning_output_tokens': 32, 'total_tokens': 2480, 'requests': 2,
                                               'basis': 'session.usage_record records, one per model call'})
            self.assertEqual(source['reported'], {'ai_credits': 1.5, 'premium_requests': 2, 'api_seconds': 7.0, 'ai_credits_status': 'unavailable',
                                                  'total_tokens': 2480, 'agents': ['explore', 'main']})
            self.assertEqual(source['timing'], {'working_seconds': 7.0, 'spans': 2, 'elapsed_seconds': 305.0, 'first_record_at': '2026-12-01T00:00:00+00:00'})
            _, observation = session.prepare([path], 'copilot', self.CASE, 'run')
            self.assertEqual(observation['cost'], {'tokens': 2480, 'wall_minutes': 0.117})
            printed = Path(temp) / 'stdout.jsonl'  # what `copilot -p --output-format json` prints: no usage records
            self.write(printed, [row for row in rows if row['type'] in {'user.message', 'assistant.message'}]
                       + [self.stamped(306, {'type': 'result', 'sessionId': 'sid-1', 'exitCode': 0,
                                             'usage': {'premiumRequests': 2, 'totalApiDurationMs': 7000, 'sessionDurationMs': 306000}})])
            packet, observation = session.prepare([printed], 'copilot', self.CASE, 'run')
            self.assertEqual(observation['cost'], {'wall_minutes': 0.117})
            self.assertEqual(packet['usage']['reported'], [{'source': str(printed.resolve()), 'premium_requests': 2, 'api_seconds': 7.0, 'session_seconds': 306.0}])
            self.assertEqual(packet['usage']['notes'], [f'No token usage in {printed.resolve()}'])

    def rollout_usage_fixture(self, path, thread='thread-1', records=True, **meta):
        """A synthetic Codex rollout with usage and timestamps in the shape codex-cli wrote in December 2026."""
        use = {'input_tokens': 1200, 'cached_input_tokens': 800, 'cache_write_input_tokens': 0, 'output_tokens': 40, 'reasoning_output_tokens': 16}

        def row(second, kind, **payload):
            return self.stamped(second, {'type': kind, 'payload': payload})

        def message(second, role, text, **more):
            return row(second, 'response_item', type='message', role=role, **more,
                       content=[{'type': 'input_text' if role == 'user' else 'output_text', 'text': text}])

        def turn(start, answer, number):
            total = {**{field: count * number for field, count in use.items()}, 'total_tokens': 1240 * number}
            return [row(start, 'event_msg', type='task_started'), row(start, 'turn_context', model='model-c'),
                    message(start, 'user', f'Prompt {number}'),
                    row(start + 4, 'response_item', type='function_call', call_id=f'c{number}', name='shell', arguments='{}'),
                    row(start + 5, 'response_item', type='function_call_output', call_id=f'c{number}', output='ok'),
                    message(start + 9, 'assistant', answer, phase='final_answer'),
                    *([row(start + 9, 'token_usage_record', response_id=f'r{number}', usage={**use, 'total_tokens': 1240},
                           thread_token_usage=total)] if records else []),
                    row(start + 9, 'event_msg', type='token_count', info={'total_token_usage': total, 'last_token_usage': use}),
                    row(start + 9, 'event_msg', type='task_complete', duration_ms=9000)]
        self.write(path, [row(0, 'session_meta', **{'id': thread, 'source': 'exec', 'thread_source': 'user', **meta}), *turn(0, 'Fixed', 1),
                          row(400, 'world_state', note='written while idle'), *turn(600, 'Done', 2)])
        return path

    def test_rollout_tokens_per_response_with_the_running_total_as_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            source = session.extract(self.rollout_usage_fixture(Path(temp) / 'rollout.jsonl'), 'rollout')
            self.assertEqual(source['warnings'], [])
            self.assertEqual(source['usage'], {'input_tokens': 2400, 'cached_input_tokens': 1600, 'cache_write_input_tokens': 0, 'output_tokens': 80,
                                               'reasoning_output_tokens': 32, 'total_tokens': 2480, 'requests': 2,
                                               'basis': 'token_usage_record records, one per model response'})
            self.assertEqual(source['reported'], {'total_tokens': 2480, 'turn_seconds': 18.0})
            self.assertEqual(source['timing'], {'working_seconds': 18.0, 'spans': 2, 'elapsed_seconds': 609.0, 'first_record_at': '2026-12-01T00:00:00+00:00'},
                             'records written with a prompt, or while nothing ran, are not the agent working')
            self.assertNotIn('child', source)
            older = session.extract(self.rollout_usage_fixture(Path(temp) / 'older.jsonl', records=False), 'rollout')
            self.assertEqual((older['usage']['total_tokens'], older['usage']['running_total'], older['usage']['thread']), (2480, True, 'thread-1'))
            self.assertEqual(older['usage']['basis'], 'the last token_count running total')
            self.assertNotIn('requests', older['usage'])
            for number, meta in enumerate([{'thread_source': 'subagent'}, {'source': {'subagent': {'thread_spawn': {'depth': 1}}}}]):
                child = session.extract(self.rollout_usage_fixture(Path(temp) / f'child-{number}.jsonl', **meta), 'rollout')
                self.assertTrue(child['child'], meta)
            parent, child = Path(temp) / 'rollout.jsonl', Path(temp) / 'child-0.jsonl'
            _, observation = session.prepare([parent, child], 'rollout', self.CASE, 'run')
            self.assertEqual(observation['cost'], {'tokens': 4960, 'wall_minutes': 0.3})

    def test_exec_usage_is_a_running_total_counted_once_a_thread(self):
        with tempfile.TemporaryDirectory() as temp:
            use = {'input_tokens': 1200, 'cached_input_tokens': 800, 'output_tokens': 40, 'reasoning_output_tokens': 16}

            def stream(name, thread, turns):
                path = Path(temp) / name
                self.write(path, [{'type': 'thread.started', 'thread_id': thread},
                                  {'type': 'item.completed', 'item': {'id': 'e', 'type': 'error', 'message': 'A notice that did not end the turn'}},
                                  {'type': 'item.completed', 'item': {'id': 'm', 'type': 'agent_message', 'text': 'Done'}},
                                  {'type': 'turn.completed', 'usage': {field: count * turns for field, count in use.items()}}])
                return path
            first, resumed, other = stream('first.jsonl', 't1', 1), stream('resumed.jsonl', 't1', 2), stream('other.jsonl', 't2', 1)
            source = session.extract(first, 'exec')
            self.assertEqual(source['warnings'], [])
            self.assertEqual((source['events'][1]['item_type'], source['events'][1]['message']), ('error', 'A notice that did not end the turn'))
            self.assertEqual(source['usage'], {'input_tokens': 1200, 'cached_input_tokens': 800, 'cache_write_input_tokens': 0, 'output_tokens': 40,
                                               'reasoning_output_tokens': 16, 'total_tokens': 1240, 'running_total': True, 'thread': 't1',
                                               'basis': 'the last turn.completed usage, a running total for the thread'})
            self.assertEqual((source['timing'], source['reported']), (None, None), 'the stream carries no timestamps')
            packet, observation = session.prepare([first, resumed, other], 'exec', self.CASE, 'run')
            self.assertEqual(observation['cost'], {'tokens': 2480 + 1240}, 'the resumed run already holds the first; the other thread adds')
            self.assertIsNone(packet['usage']['working_minutes'])
            self.assertEqual(len([note for note in packet['usage']['notes'] if 'running total' in note]), 3)
            self.assertEqual(len([note for note in packet['usage']['notes'] if 'No usable timestamps' in note]), 3)

    def test_cli_writes_usage_to_the_evidence_and_prefills_the_cost(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = self.rollout_usage_fixture(root / 'rollout.jsonl')
            suite = root / 'suite.json'
            suite.write_text(json.dumps({'schema_version': 1, 'scenarios': [{'id': 'case', 'prompt': 'p', 'outcome_criteria': ['done']}]}))
            result = subprocess.run([sys.executable, str(BASE / 'session.py'), '--session', str(path), '--format', 'rollout', '--suite', str(suite),
                                     '--case-id', 'case', '--label', 'run', '--profile', 'none', '--output', str(root / 'out')], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            evidence = json.loads((root / 'out/evidence.json').read_text())
            self.assertEqual((evidence['usage']['tokens'], evidence['usage']['working_minutes']), (2480, 0.3))
            self.assertEqual(sorted(evidence['usage']['definitions']), ['tokens', 'working_minutes'])
            self.assertEqual(evidence['sources'][0]['usage']['requests'], 2)
            observation = json.loads((root / 'out/observation.json').read_text())
            self.assertEqual(observation['cost'], {'tokens': 2480, 'wall_minutes': 0.3})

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
