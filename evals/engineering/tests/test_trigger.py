"""The trigger probe and the skill cost screen against stand-in host CLIs and synthetic sessions. No model runs here."""
import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[3] / 'skills/engineering/agent-eval/scripts'
sys.path.insert(0, str(BASE))
import adapter
import trigger

DESCRIPTION = 'Tabulate plum harvest weights by orchard row. Use when the user mentions a plum ledger.'

# Stand-in host CLIs. Each records its arguments and environment in its working directory, then writes the session its
# host would write: a prompt that says "plum" uses the skill; "near" opens a sibling's SKILL.md; "limit" is stopped by
# the turn limit; "crash" exits 1 mid-run; "silent" never gets a model response.
PRELUDE = ('import json, os, sys, pathlib, uuid\n'
           'if sys.argv[1:] == ["--version"]:\n    print("stand-in 1.0")\n    sys.exit()\n'
           'pathlib.Path("called.json").write_text(json.dumps({"argv": sys.argv[1:], "env": sorted(os.environ)}))\n')
CLAUDE = PRELUDE + '''
prompt = sys.argv[sys.argv.index("-p") + 1]
sid = sys.argv[sys.argv.index("--session-id") + 1]
folder = pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects/-work"
folder.mkdir(parents=True)
usage = {"input_tokens": 10, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 5}
rows = [{"type": "user", "sessionId": sid, "uuid": "u1", "message": {"role": "user", "content": prompt}},
        {"type": "attachment", "uuid": "a1", "attachment": {"type": "skill_listing",
         "content": "- plum-ledger: Tabulate plums.\\n- other-skill: Other things."}}]
def say(content):
    rows.append({"type": "assistant", "sessionId": sid, "uuid": "m" + str(len(rows)),
                 "message": {"id": "msg" + str(len(rows)), "role": "assistant", "model": "stand-in", "content": content, "usage": usage}})
if "plum" in prompt:
    say([{"type": "tool_use", "id": "t1", "name": "Skill", "input": {"skill": "plum-ledger"}}])
elif "limit" in prompt:
    say([{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}])
elif "slash" in prompt:
    rows[0]["message"]["content"] = "<command-name>/plum-ledger</command-name>"
    say([{"type": "text", "text": "Ran it."}])
elif "silent" not in prompt:
    say([{"type": "text", "text": "Done without a skill."}])
(folder / (sid + ".jsonl")).write_text("".join(json.dumps(row) + "\\n" for row in rows))
result = {"type": "result", "subtype": "error_max_turns" if "limit" in prompt else "success", "total_cost_usd": 0.01,
          "modelUsage": {"stand-in": {"inputTokens": 10, "outputTokens": 5}}}
print(json.dumps(result))
sys.exit(1 if "limit" in prompt or "crash" in prompt else 0)
'''
COPILOT = PRELUDE + '''
prompt = sys.argv[sys.argv.index("-p") + 1]
sid = sys.argv[sys.argv.index("--session-id") + 1]
folder = pathlib.Path(os.environ["COPILOT_HOME"]) / "session-state" / sid
folder.mkdir(parents=True)
listing = "<available_skills>\\n<skill>\\n  <name>plum-ledger</name>\\n  <description>Tabulate plums.</description>\\n</skill>\\n</available_skills>"
rows = [{"type": "session.start", "id": "e1", "data": {"sessionId": sid, "selectedModel": "stand-in"}},
        {"type": "system.message", "id": "e2", "data": {"content": "You are helpful.\\n<skill>\\n" + listing + "\\n</skill>"}},
        {"type": "user.message", "id": "e3", "data": {"content": prompt}}]
if "plum" in prompt:
    rows.append({"type": "assistant.message", "id": "e4", "data": {"content": "", "toolRequests": [
        {"toolCallId": "c1", "name": "skill", "arguments": {"skill": "plum-ledger"}}]}})
    rows.append({"type": "skill.invoked", "id": "e5", "data": {"name": "plum-ledger", "path": "/x/plum-ledger/SKILL.md", "content": "BODY"}})
else:
    rows.append({"type": "assistant.message", "id": "e4", "data": {"content": "Done.", "toolRequests": []}})
rows.append({"type": "session.usage_record", "id": "e6", "data": {"usage": {"inputTokens": 100, "outputTokens": 7}}})
(folder / "events.jsonl").write_text("".join(json.dumps(row) + "\\n" for row in rows))
print(json.dumps({"type": "result", "exitCode": 0, "usage": {"premiumRequests": 0}}))
'''
CODEX = PRELUDE + '''
prompt = sys.argv[-1]
thread = str(uuid.uuid4())
home = pathlib.Path(os.environ["HOME"])
folder = pathlib.Path(os.environ["CODEX_HOME"]) / "sessions/2026/12/15"
folder.mkdir(parents=True)
listing = ("<skills_instructions>\\n### Available skills\\n- imagegen: (file: r1/imagegen/SKILL.md)\\n"
           "- plum-ledger: (file: r0/plum-ledger/SKILL.md)\\n</skills_instructions>")
rollout = [{"type": "session_meta", "payload": {"id": thread}},
           {"type": "response_item", "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": listing}]}},
           {"type": "token_usage_record", "payload": {"response_id": "r1", "usage": {"input_tokens": 50, "cached_input_tokens": 0, "output_tokens": 3}}}]
(folder / ("rollout-2026-12-15T00-00-00-" + thread + ".jsonl")).write_text("".join(json.dumps(row) + "\\n" for row in rollout))
events = [{"type": "thread.started", "thread_id": thread}, {"type": "turn.started"}]
name = "plum-ledger" if "plum" in prompt else "plum-ledger-extra" if "near" in prompt else None
if name:
    command = "/bin/bash -lc 'cat " + str(home / ".agents/skills" / name / "SKILL.md") + "'"
    events.append({"type": "item.started", "item": {"id": "i1", "type": "command_execution", "command": command, "status": "in_progress"}})
    events.append({"type": "item.completed", "item": {"id": "i1", "type": "command_execution", "command": command, "exit_code": 0, "status": "completed"}})
events.append({"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": "Done."}})
events.append({"type": "turn.completed", "usage": {"input_tokens": 50, "cached_input_tokens": 0, "output_tokens": 3}})
print("\\n".join(json.dumps(event) for event in events))
'''


def queries(*rows):
    return [dict(zip(('id', 'query', 'should_trigger', 'split'), row)) for row in rows]


STANDARD = queries(('s1', 'Total the plum ledger for row A', True, 'train'), ('s2', 'Sum my plum harvest', True, 'held-out'),
                   ('n1', 'Total the apple ledger', False, 'train'), ('n2', 'Count apple crates', False, 'held-out'))


class TriggerCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ambient = {'PATH': os.environ['PATH'], 'HOME': str(self.root / 'own-home'), 'GH_TOKEN': 'gh-secret',
                        'GITHUB_TOKEN': 'github-secret', 'ANTHROPIC_API_KEY': 'claude-secret'}

    def skill(self, name='plum-ledger', description=DESCRIPTION, files=(), front=None):
        path = self.root / 'skills' / name
        path.mkdir(parents=True, exist_ok=True)
        (path / 'SKILL.md').write_text(front if front is not None else f'---\nname: {name}\ndescription: {description}\n---\nBegin with PLUM.\n')
        for relative, text in files:
            (path / relative).parent.mkdir(parents=True, exist_ok=True)
            (path / relative).write_text(text)
        return path

    def query_file(self, rows=STANDARD, name='queries.json'):
        path = self.root / 'owner' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('\n'.join(json.dumps(row) for row in rows) if name.endswith('.jsonl') else json.dumps(rows))
        return path

    def stub(self, body, name='host-cli'):
        path = self.root / name
        path.write_text(f'#!{sys.executable}\n{body}')
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        return str(path)

    def probe(self, host, body, rows=STANDARD, artifacts='artifacts', **options):
        options = {'runs': 1, 'workspace_root': self.root / 'w', 'home_root': self.root / 'h', 'ambient': self.ambient, **options}
        skill = options.pop('skill', None) or self.skill()
        return trigger.probe(skill, host, self.query_file(rows), self.root / artifacts, binary=self.stub(body), **options)


class QueryFileTests(TriggerCase):
    def test_json_list_object_and_lines_load_alike(self):
        rows = queries(('a', 'Sum the plums', True, 'train'), ('b', 'Sum the apples', False, 'held-out'))
        expected = trigger.load_queries(self.query_file(rows))
        self.assertEqual(expected, [{'id': 'a', 'query': 'Sum the plums', 'should_trigger': True, 'split': 'train'},
                                    {'id': 'b', 'query': 'Sum the apples', 'should_trigger': False, 'split': 'held-out'}])
        self.assertEqual(trigger.load_queries(self.query_file({'queries': rows}, 'wrapped.json')), expected)
        self.assertEqual(trigger.load_queries(self.query_file(rows, 'lines.jsonl')), expected)
        unnamed = trigger.load_queries(self.query_file([{'query': 'x', 'should_trigger': True}, {'query': 'y', 'should_trigger': False}], 'u.json'))
        self.assertEqual([query['id'] for query in unnamed], ['q1', 'q2'])
        self.assertNotIn('split', unnamed[0])

    def test_every_malformed_file_is_refused_with_its_reason(self):
        good = {'query': 'Sum the apples', 'should_trigger': False}
        cases = {
            'unknown keys': [{'query': 'x', 'should-trigger': True}, good],
            'non-empty "query"': [{'query': ' ', 'should_trigger': True}, good],
            'true or false': [{'query': 'x', 'should_trigger': 'yes'}, good],
            '"split" is one of': [{'query': 'x', 'should_trigger': True, 'split': 'test'}, good],
            'used twice': [{'id': 'a', 'query': 'x', 'should_trigger': True}, {'id': 'a', **good}],
            'repeats an earlier query': [{'query': 'Sum  the APPLES', 'should_trigger': True}, good],
            'both should-trigger and should-not-trigger': [{'query': 'x', 'should_trigger': True}],
            'not an object': ['x', good],
            '"note" is a string': [{'query': 'x', 'should_trigger': True, 'note': 3}, good],
        }
        for number, (reason, rows) in enumerate(cases.items()):
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                trigger.load_queries(self.query_file(rows, f'bad{number}.json'))
        with self.assertRaisesRegex(ValueError, 'only key is "queries"'):
            trigger.load_queries(self.query_file({'queries': [], 'extra': 1}, 'object.json'))
        broken = self.root / 'owner/broken.jsonl'
        broken.write_text(json.dumps(good) + '\n{not json\n')
        with self.assertRaisesRegex(ValueError, 'broken.jsonl:2: not JSON'):
            trigger.load_queries(broken)


class RefusalTests(TriggerCase):
    def assert_refused(self, pattern, **options):
        calls = self.root / 'calls'
        body = f'import pathlib\npathlib.Path({str(calls)!r}).write_text("ran")\n'
        with self.assertRaisesRegex(ValueError, pattern):
            self.probe('claude-code', body, **options)
        self.assertFalse(calls.exists(), 'a refusal comes before any run')
        self.assertFalse((self.root / 'artifacts').exists() and any((self.root / 'artifacts').iterdir()))

    def test_a_query_file_is_never_installed_for_the_agent(self):
        skill = self.skill()
        inside = skill / 'evals/queries.json'
        inside.parent.mkdir()
        inside.write_text(json.dumps(STANDARD))
        with self.assertRaisesRegex(ValueError, 'inside .* which the agent is given'):
            trigger.probe(skill, 'claude-code', inside, self.root / 'a', ambient=self.ambient)
        with self.assertRaisesRegex(ValueError, 'holds a query file, which is never installed'):
            trigger.probe(skill, 'claude-code', self.query_file(), self.root / 'a', ambient=self.ambient)
        sibling = self.skill('apple-ledger', files=[('notes.yaml', 'should_trigger: true\n')])
        with self.assertRaisesRegex(ValueError, 'apple-ledger holds a query file'):
            trigger.probe(self.skill('pear-ledger'), 'claude-code', self.query_file(), self.root / 'a', siblings=[sibling],
                          ambient=self.ambient)
        fixture = self.root / 'project'
        fixture.mkdir()
        (fixture / 'q.jsonl').write_text(json.dumps(STANDARD[0]) + '\n')
        with self.assertRaisesRegex(ValueError, 'project holds a query file'):
            trigger.probe(self.skill('fig-ledger'), 'claude-code', self.query_file(), self.root / 'a', fixture=fixture,
                          ambient=self.ambient)

    def test_the_adapter_refusals_apply_before_any_run(self):
        self.assert_refused('holds a rubric', skill=self.skill(files=[('cases.json', '{"outcome_criteria": []}')]))

    def test_other_refusals_come_before_any_run(self):
        self.assert_refused('front matter names', skill=self.skill('fig', front='---\nname: other\ndescription: d\n---\n'))
        self.assert_refused('no front matter', skill=self.skill('kiwi', front='Just text.\n'))
        self.assert_refused('--runs', runs=0)
        self.assert_refused('--jobs', jobs=0)
        self.assert_refused('--turn-limit', turn_limit=-1)
        self.assert_refused('sibling skill has the name', siblings=[self.root / 'skills/plum-ledger'], skill=self.skill())
        self.assert_refused('a path that says', workspace_root=self.root / 'latest-runs')
        self.assert_refused('--pass-env names a variable that is not set', pass_env=['NOT_SET'])
        with self.assertRaisesRegex(ValueError, 'no turn limit the probe can set'):
            self.probe('codex', 'raise SystemExit(9)\n', turn_limit=2)
        (self.root / 'used').mkdir()
        (self.root / 'used/old').write_text('x')
        with self.assertRaisesRegex(ValueError, 'not empty'):
            self.probe('claude-code', 'raise SystemExit(9)\n', artifacts='used')


class ProbeTests(TriggerCase):
    def called(self, report, query=0, run=0):
        return json.loads((Path(report['queries'][query]['runs'][run]['artifacts']) / 'workspace/called.json').read_text())

    def test_claude_code_recall_false_triggers_splits_and_cost(self):
        report = self.probe('claude-code', CLAUDE, runs=2)
        self.assertEqual([(query['id'], query['triggered'], query['not_triggered'], query['trigger_rate']) for query in report['queries']],
                         [('s1', 2, 0, 1.0), ('s2', 2, 0, 1.0), ('n1', 0, 2, 0.0), ('n2', 0, 2, 0.0)])
        summary = report['summary']
        self.assertEqual(summary['all']['should_trigger'], {'queries': 2, 'runs': 4, 'decided': 4, 'triggered': 4, 'undecided': 0, 'recall': 1.0})
        self.assertEqual(summary['all']['should_not_trigger']['false_trigger_rate'], 0.0)
        self.assertEqual((summary['train']['should_trigger']['queries'], summary['held-out']['should_not_trigger']['runs']), (1, 2))
        self.assertNotIn('unsplit', summary)
        run = report['queries'][0]['runs'][0]
        self.assertEqual((run['reason'], run['listed'], run['attempt']), ('Skill tool call', True, 1))
        self.assertTrue(run['evidence'].endswith('.jsonl:3'))
        called = self.called(report)
        self.assertEqual(called['argv'][-2:], ['--max-turns', '1'])
        self.assertEqual(report['turn_limit']['how'], '--max-turns 1')
        self.assertFalse({'GH_TOKEN', 'GITHUB_TOKEN'} & set(called['env']), 'the adapter scrubs GitHub tokens')
        self.assertEqual(report['cost']['tokens'], 8 * 15)
        self.assertEqual((report['cost']['runs'], report['cost']['runs_without_tokens'], report['cost']['usd_estimate']), (8, 0, 0.08))
        self.assertEqual(report['runs_per_query'], 2)
        self.assertEqual(report['host_versions'], ['stand-in 1.0'])
        self.assertEqual(report['listing'], {'listed': 8, 'not_listed': 0, 'unknown': 0, 'others': ['other-skill']})
        markdown = trigger.probe_markdown(report)
        self.assertIn('| all | 100% | 4 / 4 | 0 | 0% | 0 / 4 | 0 |', markdown)
        self.assertIn('| s1 | train | yes | 100% | 2 / 2 | 0 | Total the plum ledger for row A |', markdown)

    def test_undecided_runs_never_count_as_not_triggered(self):
        rows = queries(('s1', 'plum please', True), ('limit', 'limit apples', False), ('crash', 'crash apples', False),
                       ('silent', 'silent apples', False), ('slash', 'slash figs', True))
        report = self.probe('claude-code', CLAUDE, rows)
        decisions = {query['id']: (query['runs'][0]['decision'], query['runs'][0]['reason']) for query in report['queries']}
        self.assertEqual(decisions['limit'], ('not_triggered', 'the turn limit ended the run before the skill was used'))
        self.assertEqual(decisions['crash'][0], 'undecided')
        self.assertIn('exited 1', decisions['crash'][1])
        self.assertEqual(decisions['silent'], ('undecided', 'the session shows no model response'))
        self.assertEqual(decisions['slash'], ('triggered', 'slash command'))
        self.assertEqual(report['summary']['all']['should_not_trigger'],
                         {'queries': 3, 'runs': 3, 'decided': 1, 'triggered': 0, 'undecided': 2, 'false_trigger_rate': 0.0})
        self.assertIn('never counted as not triggered', ' '.join(report['notes']))
        unusable = self.probe('claude-code', 'import time\ntime.sleep(5)\n', rows[:2], 'slow', timeout=0.5)
        self.assertEqual([query['runs'][0]['reason'] for query in unusable['queries']], ['the adapter marked the run unusable: timeout'] * 2)
        self.assertEqual(unusable['summary']['all']['should_trigger']['recall'], None)
        absent = trigger.probe(self.skill('apple-ledger'), 'claude-code', self.query_file(rows[:2]), self.root / 'absent',
                               runs=1, binary=str(self.root / 'no-such-cli'), workspace_root=self.root / 'w', ambient=self.ambient)
        self.assertEqual({query['runs'][0]['decision'] for query in absent['queries']}, {'undecided'})

    def test_copilot_cli_reads_skill_invoked_and_the_listing(self):
        report = self.probe('github-copilot', COPILOT)
        self.assertEqual([query['triggered'] for query in report['queries']], [1, 1, 0, 0])
        run = report['queries'][0]['runs'][0]
        self.assertEqual((run['reason'], run['listed']), ('skill tool request', True))
        self.assertEqual(report['turn_limit']['how'], 'none')
        self.assertNotIn('--max-turns', self.called(report)['argv'])
        self.assertFalse({'GH_TOKEN', 'GITHUB_TOKEN'} & set(self.called(report)['env']))
        self.assertEqual(report['cost']['tokens'], 4 * 107)
        self.assertIn('Schema-derived', report['detection']['level'])

    def test_codex_infers_use_from_a_command_opening_skill_md_and_reads_the_listing(self):
        rows = [*STANDARD, {'id': 'near', 'query': 'near miss for a sibling', 'should_trigger': False}]
        report = self.probe('codex', CODEX, rows, siblings=[self.skill('plum-ledger-extra')], jobs=3)
        self.assertEqual([query['triggered'] for query in report['queries']], [1, 1, 0, 0, 0])
        self.assertEqual(report['queries'][4]['runs'][0]['decision'], 'not_triggered', "a sibling's SKILL.md is not this skill's")
        self.assertEqual(report['queries'][0]['runs'][0]['reason'], 'command opening SKILL.md')
        self.assertEqual(report['listing'], {'listed': 5, 'not_listed': 0, 'unknown': 0, 'others': ['imagegen']})
        self.assertEqual(report['siblings'][0]['name'], 'plum-ledger-extra')
        self.assertEqual(report['summary']['unsplit']['should_not_trigger']['runs'], 1)
        self.assertIn('Inferred', report['detection']['level'])
        self.assertTrue(any('name and path only' in note for note in report['notes']))
        self.assertEqual(report['cost']['tokens'], 5 * 53)
        described = self.probe('codex', CODEX, STANDARD, 'described', skill=self.skill('fig-ledger'),
                               extra=['--disable', 'omit_skill_descriptions'])
        self.assertFalse(any('name and path only' in note for note in described['notes']))
        self.assertEqual(described['listing']['not_listed'], 4, 'the stand-in lists plum-ledger, not fig-ledger')

    def test_the_command_line_writes_json_and_markdown_and_refuses_with_exit_2(self):
        skill, rows = self.skill(), self.query_file()
        output = self.root / 'out/report.json'
        env_backup = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(env_backup)))
        os.environ.pop('GH_TOKEN', None)
        with contextlib.redirect_stdout(io.StringIO()):
            trigger.main(['probe', '--skill', str(skill), '--host', 'claude-code', '--queries', str(rows), '--artifacts',
                          str(self.root / 'cli'), '--output', str(output), '--runs', '1', '--bin', self.stub(CLAUDE),
                          '--workspace-root', str(self.root / 'w'), '--home-root', str(self.root / 'h'), '--', '--model', 'x'])
        report = json.loads(output.read_text())
        self.assertEqual(report['host_arguments'], ['--model', 'x', '--max-turns', '1'])
        self.assertIn('# Trigger probe: plum-ledger on claude-code', output.with_suffix('.md').read_text())
        with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as stopped:
            trigger.main(['probe', '--skill', str(skill), '--host', 'claude-code', '--queries', str(skill / 'SKILL.md'),
                          '--artifacts', str(self.root / 'cli2'), '--output', str(output)])
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn('inside', error.getvalue())


class DetectionTests(TriggerCase):
    def source(self, format, rows):
        path = self.root / f'session-{format}-{len(rows)}.jsonl'
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        return path

    def test_each_format_names_the_skill_it_applied(self):
        claude = self.source('claude', [
            {'type': 'user', 'sessionId': 's', 'uuid': 'u', 'message': {'role': 'user', 'content': '<command-name>/tool-kit:lint</command-name>'}},
            {'type': 'assistant', 'uuid': 'a', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'id': 't1', 'name': 'Skill', 'input': {'skill': 'tool-kit:format'}},
                {'type': 'tool_use', 'id': 't2', 'name': 'Read', 'input': {'file_path': '/x/plum/SKILL.md'}}]}}])
        _, found = trigger.session_applications(claude, 'claude')
        self.assertEqual(sorted((hit['name'], hit['kind']) for hit in found), [('format', 'Skill tool call'), ('lint', 'slash command')])
        copilot = self.source('copilot', [
            {'type': 'session.start', 'id': 'e1', 'data': {'sessionId': 's'}},
            {'type': 'assistant.message', 'id': 'e2', 'data': {'content': '', 'toolRequests': [
                {'toolCallId': 'c1', 'name': 'skill', 'arguments': '{"skill": "pdf"}'}]}},
            {'type': 'skill.invoked', 'id': 'e3', 'data': {'name': 'pdf', 'path': '/x/pdf/SKILL.md'}}])
        self.assertEqual([hit['kind'] for hit in trigger.session_applications(copilot, 'copilot')[1]],
                         ['skill tool request', 'skill.invoked record'])
        command = "bash -lc 'sed -n 1,80p /h/.agents/skills/plum/SKILL.md && cat /h/.agents/skills/plum-extra/SKILL.md'"
        stream = self.source('exec', [{'type': 'thread.started', 'thread_id': 't'},
                                      {'type': 'item.started', 'item': {'id': 'i', 'type': 'command_execution', 'command': command}},
                                      {'type': 'item.completed', 'item': {'id': 'i', 'type': 'command_execution', 'command': command}},
                                      {'type': 'item.completed', 'item': {'id': 'j', 'type': 'command_execution', 'command': 'ls skills/*/SKILL.md'}}])
        self.assertEqual([hit['name'] for hit in trigger.session_applications(stream, 'exec')[1]], ['plum', 'plum-extra'])
        rollout = self.source('rollout', [{'type': 'session_meta', 'payload': {'id': 't'}},
                                          {'type': 'response_item', 'payload': {'type': 'function_call', 'call_id': 'c', 'name': 'exec_command',
                                                                                'arguments': '{"cmd": "cat /h/.codex/skills/plum/SKILL.md"}'}}])
        self.assertEqual([hit['name'] for hit in trigger.session_applications(rollout, 'rollout')[1]], ['plum'])

    def test_listing_is_none_when_the_records_do_not_show_it(self):
        stream = self.source('exec', [{'type': 'thread.started', 'thread_id': 't'}])
        self.assertIsNone(trigger.listing(stream, 'exec'))
        claude = self.source('claude', [{'type': 'attachment', 'attachment': {'type': 'skill_listing',
                                                                              'content': '- kit:lint: Lints.\n- pdf: PDFs: read them.'}}])
        self.assertEqual(trigger.listing(claude, 'claude'), {'lint', 'pdf'})


class FrontMatterTests(unittest.TestCase):
    def test_plain_quoted_folded_and_literal_scalars(self):
        text = ('---\nname: plum\ndescription: >\n  Tabulate plums\n  by row.\n\n  Second paragraph.\nwhen_to_use: "Use for \\"plums\\"."\n'
                "license: 'it''s MIT'\nnote: |\n  line one\n  line two\nplain: words go\n  on here # a comment\nmetadata:\n  author: x\n---\nBody\n")
        fields, body, problems = trigger.frontmatter(text)
        self.assertEqual(fields['description'], 'Tabulate plums by row.\nSecond paragraph.')
        self.assertEqual(fields['when_to_use'], 'Use for "plums".')
        self.assertEqual(fields['license'], "it's MIT")
        self.assertEqual(fields['note'], 'line one\nline two')
        self.assertEqual(fields['plain'], 'words go on here')
        self.assertEqual((body, problems), ('Body', []))
        self.assertEqual(trigger.frontmatter('---\nname: x\n')[2], ['SKILL.md front matter is not closed'])


class ScreenTests(TriggerCase):
    def test_costs_limits_files_totals_and_order(self):
        long = 'x' * 1100
        self.skill('short-one', 'Short.', files=[('references/a.md', 'a'), ('references/b.md', 'b'), ('scripts/run.py', 'pass')])
        self.skill('long-one', front=f'---\nname: long-one\ndescription: {long}\nwhen_to_use: {"y" * 500}\n---\none\ntwo\n')
        self.skill('mismatch', front='---\nname: other-name\ndescription: d\ndisable-model-invocation: true\n---\n')
        nested = self.root / 'skills/mismatch/examples/inner'
        nested.mkdir(parents=True)
        (nested / 'SKILL.md').write_text('---\nname: inner\ndescription: not a skill of its own\n---\n')
        report = trigger.screen([self.root / 'skills'])
        names = [skill['name'] for skill in report['skills']]
        self.assertEqual(names, ['long-one', 'short-one', 'other-name'], 'sorted by always-on cost; a skill\'s own folders are not searched')
        first = report['skills'][0]
        self.assertEqual(first['always_on']['claude-code']['chars'], len('- long-one: ') + 1536)
        self.assertEqual(first['always_on']['claude-code']['tokens'], -(-(len('- long-one: ') + 1536) // 4))
        self.assertEqual(first['always_on']['codex']['chars'], len('- long-one: (file: r0/long-one/SKILL.md)'))
        self.assertIn('cut at 1,536', ' '.join(first['flags']))
        self.assertIn('over the 1,024 limit', ' '.join(first['flags']))
        self.assertEqual(first['body'], {'lines': 2, 'chars': 7, 'tokens': 2})
        short = report['skills'][1]
        self.assertEqual(short['files'], {'references': 2, 'scripts': 1, 'assets': 0, 'other': 0})
        self.assertEqual(short['flags'], [])
        odd = ' '.join(report['skills'][2]['flags'])
        self.assertIn("front matter names 'other-name'", odd)
        self.assertIn('Codex still lists it', odd)
        self.assertEqual(report['skills'][2]['files']['other'], 1)
        self.assertEqual({host: entry['listed'] for host, entry in report['skills'][2]['always_on'].items()},
                         {'claude-code': False, 'codex': True, 'codex_with_descriptions': True, 'github-copilot': False})
        self.assertEqual(report['totals']['claude-code']['tokens'], sum(skill['always_on']['claude-code']['tokens'] for skill in report['skills'][:2]))
        self.assertEqual((report['totals']['claude-code']['listed'], report['totals']['codex']['listed'], report['totals']['codex']['skills']), (2, 3, 3))
        self.assertNotIn('sessions', report)
        markdown = trigger.screen_markdown(report)
        self.assertIn('| long-one | 1100 |', markdown)
        self.assertIn('| other-name | 1 | not listed |', markdown)
        self.assertIn('1,024', markdown)
        self.assertEqual(trigger.screen([self.root / 'skills/short-one'])['skills'][0]['name'], 'short-one')
        with self.assertRaisesRegex(ValueError, 'Not a directory'):
            trigger.screen([self.root / 'nowhere'])

    def test_explicit_only_marks_are_read_per_host(self):
        both = self.skill('both', front='---\nname: both\ndescription: d\ndisable-model-invocation: true\n---\n',
                          files=[('agents/openai.yaml', 'interface:\n  x: 1\npolicy:\n  allow_implicit_invocation: false\n')])
        codex_only = self.skill('codex-only', files=[('agents/openai.yaml', 'policy:\n  allow_implicit_invocation: false  # set\n')])
        listed = {skill['name']: {host: entry['listed'] for host, entry in skill['always_on'].items()}
                  for skill in trigger.screen([both, codex_only])['skills']}
        self.assertEqual(set(listed['both'].values()), {False})
        self.assertEqual(listed['codex-only'], {'claude-code': True, 'codex': False, 'codex_with_descriptions': False, 'github-copilot': True})
        self.assertIn('explicit-only for Codex only', ' '.join(trigger.screen_skill(codex_only)['flags']))

    def test_sessions_count_applications_and_list_skills_never_applied(self):
        for name in ('pdf', 'lint', 'unused'):
            self.skill(name, 'Does things.')
        claude = self.root / 'claude.jsonl'
        claude.write_text(json.dumps({'type': 'assistant', 'uuid': 'a', 'message': {'role': 'assistant', 'content': [
            {'type': 'tool_use', 'id': 't1', 'name': 'Skill', 'input': {'skill': 'pdf'}},
            {'type': 'tool_use', 'id': 't2', 'name': 'Skill', 'input': {'skill': 'kit:elsewhere'}}]}}) + '\n')
        stream = self.root / 'codex.jsonl'
        stream.write_text(json.dumps({'type': 'item.completed', 'item': {'id': 'i', 'type': 'command_execution',
                                                                         'command': 'cat /h/.agents/skills/lint/SKILL.md'}}) + '\n')
        broken = self.root / 'broken.jsonl'
        broken.write_text('{not json\n')
        report = trigger.screen([self.root / 'skills'], [('claude', claude), ('exec', stream), ('copilot', broken), ('claude', claude)])
        applied = {skill['name']: skill['applied'] for skill in report['skills']}
        self.assertEqual(applied['pdf'], {'sessions': 2, 'applications': 2, 'formats': ['claude']})
        self.assertEqual(applied['lint'], {'sessions': 1, 'applications': 1, 'formats': ['exec']})
        self.assertEqual(report['never_applied'], ['unused'])
        self.assertEqual(list(report['applied_outside_set']), ['elsewhere'])
        self.assertEqual([entry['read'] for entry in report['sessions']], [True, True, False, True])
        self.assertIn('only as complete', ' '.join(report['notes']))
        self.assertIn('Never applied in the sessions given: unused', trigger.screen_markdown(report))
        with self.assertRaisesRegex(ValueError, 'session format'):
            trigger.screen([self.root / 'skills'], [('codex', stream)])

    def test_the_screen_command_writes_both_files(self):
        self.skill('pdf', 'Reads PDFs.')
        output = self.root / 'screen.json'
        with contextlib.redirect_stdout(io.StringIO()):
            trigger.main(['screen', '--skills', str(self.root / 'skills'), '--output', str(output), '--markdown', str(self.root / 's.md')])
        self.assertEqual(json.loads(output.read_text())['skills'][0]['name'], 'pdf')
        self.assertIn('| pdf |', (self.root / 's.md').read_text())


if __name__ == '__main__':
    unittest.main()
