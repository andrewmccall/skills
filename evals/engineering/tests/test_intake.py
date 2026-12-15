"""Case intake: the session index a host hook feeds, drafts from a session, case status and the held-out split.

Every payload, session record, store and home here is synthetic and temporary; no host configuration of this machine
is read or written, and no agent runs.
"""
import hashlib
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[3] / 'skills/engineering/agent-eval'
BASE = SKILL / 'scripts'
INTAKE, EVALUATE = BASE / 'intake.py', BASE / 'evaluate.py'
sys.path.insert(0, str(BASE))
import evaluate  # noqa: E402

spec = importlib.util.spec_from_file_location('intake', INTAKE)
intake = importlib.util.module_from_spec(spec)
spec.loader.exec_module(intake)
session_spec = importlib.util.spec_from_file_location('session_for_intake', BASE / 'session.py')
session = importlib.util.module_from_spec(session_spec)
session_spec.loader.exec_module(session)

HOST_VARIABLES = ('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'COPILOT_HOME', 'COPILOT_CLI', 'COPILOT_HOOK_DIR',
                  'COPILOT_PROJECT_DIR', 'CLAUDE_PROJECT_DIR')


def git(*args, cwd):
    subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True)


def repository(path, remote=None):
    path.mkdir(parents=True, exist_ok=True)
    git('init', '-q', cwd=path)
    git('config', 'user.email', 'test@example.invalid', cwd=path)
    git('config', 'user.name', 'test', cwd=path)
    (path / 'README').write_text('start\n')
    git('add', '.', cwd=path)
    git('commit', '-qm', 'start', cwd=path)
    if remote:
        git('remote', 'add', 'origin', remote, cwd=path)
    return path


def head(path):
    return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=path, check=True, capture_output=True, text=True).stdout.strip()


class Temporary(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.home = self.root / 'home'
        self.home.mkdir()
        self.store = self.root / 'store'
        # A clean environment: this machine's own host configuration is never in reach.
        self.environment = {key: value for key, value in os.environ.items() if key not in HOST_VARIABLES}
        self.environment['HOME'] = str(self.home)

    def run_intake(self, *args, payload=None, env=None, cwd=None):
        return subprocess.run([sys.executable, str(INTAKE), *map(str, args)], input=payload, capture_output=True,
                              text=True, env={**self.environment, **(env or {})}, cwd=cwd or self.root)

    def run_evaluate(self, *args, cwd=None):
        return subprocess.run([sys.executable, str(EVALUATE), '--profile', 'none', *map(str, args)],
                              capture_output=True, text=True, env=self.environment, cwd=cwd or self.root)

    def index(self, store=None):
        path = (store or self.store) / 'sessions.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def errors(self, store=None):
        path = (store or self.store) / 'intake-errors.log'
        return path.read_text() if path.exists() else ''

    def claude_transcript(self, project, session_id='c1a2b3c4-0000', secret='SECRET-TRANSCRIPT-TEXT'):
        path = self.home / '.claude/projects' / ('-' + str(project).strip('/').replace('/', '-')) / f'{session_id}.jsonl'
        path.parent.mkdir(parents=True)
        rows = [
            {'type': 'user', 'sessionId': session_id, 'cwd': str(project), 'gitBranch': 'main', 'version': '2.1.347',
             'message': {'role': 'user', 'content': '<system-reminder>injected context</system-reminder>'}},
            {'type': 'user', 'sessionId': session_id, 'cwd': str(project), 'gitBranch': 'main',
             'message': {'role': 'user', 'content': 'Fix the retry bug in the queue worker.'}},
            {'type': 'assistant', 'sessionId': session_id, 'cwd': str(project),
             'message': {'id': 'm1', 'role': 'assistant', 'model': 'claude-test', 'content': [{'type': 'text', 'text': secret}]}},
            {'type': 'user', 'sessionId': session_id, 'message': {'role': 'user', 'content': 'Also add a test.'}},
        ]
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        return path

    def claude_payload(self, transcript, project, event='SessionEnd', **extra):
        return json.dumps({'session_id': 'c1a2b3c4-0000', 'transcript_path': str(transcript), 'cwd': str(project),
                           'hook_event_name': event, **({'reason': 'other'} if event == 'SessionEnd' else
                                                        {'last_assistant_message': 'FINAL-ANSWER-TEXT'}), **extra})


class RecordTests(Temporary):
    def test_a_claude_session_end_is_indexed_as_metadata_only_and_silently(self):
        main = repository(self.root / 'main-checkout')
        git('worktree', 'add', '-q', str(self.root / 'worktree'), cwd=main)
        transcript = self.claude_transcript(self.root / 'worktree')
        result = self.run_intake('record', '--host', 'claude-code', '--store', self.store,
                                 payload=self.claude_payload(transcript, self.root / 'worktree'))
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))
        [entry] = self.index()
        data = transcript.read_bytes()
        self.assertEqual(entry['host'], 'claude-code')
        self.assertEqual(entry['format'], 'claude')
        self.assertEqual(entry['session_id'], 'c1a2b3c4-0000')
        self.assertEqual(entry['path'], str(transcript))
        self.assertEqual(entry['path_source'], 'payload')
        self.assertEqual((entry['size'], entry['sha256']), (len(data), hashlib.sha256(data).hexdigest()))
        self.assertTrue(entry['present'])
        self.assertEqual((entry['event'], entry['host_event'], entry['reason']), ('session_end', 'SessionEnd', 'other'))
        # A worktree files under its main checkout, as session.py's review directories do.
        self.assertEqual(entry['project'], str(main))
        self.assertEqual(entry['project_id'], session.project_key(self.root / 'worktree'))
        self.assertEqual(entry['id'], intake.entry_id('claude-code', 'c1a2b3c4-0000'))
        self.assertNotIn('SECRET-TRANSCRIPT-TEXT', (self.store / 'sessions.jsonl').read_text())
        self.assertEqual(oct((self.store / 'sessions.jsonl').stat().st_mode & 0o777), oct(0o600))

    def test_the_same_session_event_and_bytes_are_indexed_once(self):
        transcript = self.claude_transcript(self.root)
        for _ in range(2):
            self.run_intake('record', '--store', self.store, payload=self.claude_payload(transcript, self.root))
        self.assertEqual(len(self.index()), 1)
        self.run_intake('record', '--store', self.store, payload=self.claude_payload(transcript, self.root, 'Stop'))
        self.assertEqual([e['event'] for e in self.index()], ['session_end', 'turn_end'])
        self.assertNotIn('FINAL-ANSWER-TEXT', (self.store / 'sessions.jsonl').read_text())
        with transcript.open('a') as stream:
            stream.write(json.dumps({'type': 'user', 'sessionId': 'c1a2b3c4-0000',
                                     'message': {'role': 'user', 'content': 'more'}}) + '\n')
        self.run_intake('record', '--store', self.store, payload=self.claude_payload(transcript, self.root))
        self.assertEqual(len(self.index()), 3, 'a record that grew is indexed again')

    def test_record_never_fails_the_host_and_logs_one_line(self):
        transcript = self.claude_transcript(self.root)
        cases = [
            (['record', '--store', self.store], 'not json'),
            (['record', '--store', self.store, '--bogus'], self.claude_payload(transcript, self.root)),
            (['record', '--store', self.store, '--host', 'claude-code'],
             json.dumps({'session_id': 's', 'cwd': str(self.root), 'hook_event_name': 'SessionEnd'})),
            (['record', '--store', self.store], self.claude_payload(transcript, self.root, 'PreToolUse')),
            (['record', '--store', self.store], json.dumps({'transcript_path': str(transcript), 'hook_event_name': 'Stop'})),
            (['record', '--store', self.store], json.dumps(['a list'])),
        ]
        for argv, payload in cases:
            result = self.run_intake(*argv, payload=payload)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''), argv)
        log = self.errors().splitlines()
        self.assertEqual(len(log), len(cases))
        for expected in ['JSONDecodeError', 'unrecognized arguments', 'names no transcript path',
                         'not an end-of-session or end-of-turn event: PreToolUse', 'names no session id', 'not a JSON object']:
            self.assertTrue(any(expected in line for line in log), expected)
        self.assertEqual(self.index(), [])

    def test_options_before_record_are_still_parsed_quietly(self):
        transcript = self.claude_transcript(self.root)
        result = self.run_intake('--store', self.store, 'record', payload=self.claude_payload(transcript, self.root))
        self.assertEqual((result.returncode, result.stdout), (0, ''))
        self.assertEqual(len(self.index()), 1)

    def test_a_failure_with_no_usable_store_is_logged_in_the_default_store(self):
        result = self.run_intake('record', '--nonsense', payload='{}')
        self.assertEqual((result.returncode, result.stdout), (0, ''))
        self.assertIn('unrecognized arguments', self.errors(self.home / '.agent/agent-eval'))

    def test_without_store_the_profile_store_is_used(self):
        project = self.root / 'project'
        (project / '.agent-eval').mkdir(parents=True)
        (project / '.agent-eval/profile.json').write_text(json.dumps({'schema_version': 1, 'name': 'p', 'store': 'reviews'}))
        transcript = self.claude_transcript(project)
        self.run_intake('record', payload=self.claude_payload(transcript, project))
        self.assertEqual(len(self.index(project / '.agent-eval/reviews')), 1)

    def test_codex_payloads_name_their_rollout(self):
        rollout = self.home / '.codex/sessions/2026/12/15/rollout-2026-12-15T08-15-28-0199.jsonl'
        rollout.parent.mkdir(parents=True)
        rollout.write_text(json.dumps({'type': 'session_meta', 'payload': {'id': '0199', 'cwd': str(self.root)}}) + '\n')
        payload = {'session_id': '0199', 'transcript_path': str(rollout), 'cwd': str(self.root),
                   'hook_event_name': 'SessionEnd', 'reason': 'other'}
        self.run_intake('record', '--host', 'codex', '--store', self.store, payload=json.dumps(payload))
        [entry] = self.index()
        self.assertEqual((entry['host'], entry['format'], entry['event']), ('codex', 'rollout', 'session_end'))
        # An ephemeral Codex session has a null transcript path: nothing to index, and the host is not failed.
        self.run_intake('record', '--host', 'codex', '--store', self.store,
                        payload=json.dumps({**payload, 'session_id': '0200', 'transcript_path': None}))
        self.assertIn('names no transcript path', self.errors())

    def test_copilot_camel_case_payloads_and_a_derived_event_log(self):
        copilot_home = self.home / '.copilot'
        log = copilot_home / 'session-state/29acc215/events.jsonl'
        log.parent.mkdir(parents=True)
        log.write_text(json.dumps({'type': 'session.start', 'data': {'sessionId': '29acc215'}}) + '\n')
        env = {'COPILOT_CLI': '1', 'COPILOT_HOME': str(copilot_home), 'COPILOT_PROJECT_DIR': str(self.root)}
        stop = {'sessionId': '29acc215', 'timestamp': 1797322549395, 'cwd': str(self.root), 'transcriptPath': str(log),
                'stopReason': 'end_turn', 'stop_hook_active': False}
        self.run_intake('record', '--host', 'github-copilot', '--store', self.store, payload=json.dumps(stop), env=env)
        # Copilot runs a project's Claude Code hooks too; its SessionEnd payload there has no transcript path.
        end = {'hook_event_name': 'SessionEnd', 'session_id': '29acc215', 'cwd': str(self.root), 'reason': 'complete'}
        self.run_intake('record', '--host', 'claude-code', '--store', self.store, payload=json.dumps(end), env=env)
        first, second = self.index()
        self.assertEqual((first['host'], first['event'], first['host_event'], first['path_source']),
                         ('github-copilot', 'turn_end', 'agentStop', 'payload'))
        self.assertEqual((second['host'], second['event'], second['path_source'], second['registered_as']),
                         ('github-copilot', 'session_end', 'derived', 'claude-code'))
        self.assertEqual(second['path'], str(log))
        self.assertEqual(first['id'], second['id'])
        # The same turn end reported through both registrations, with the same bytes, is indexed once.
        claude_stop = {'hook_event_name': 'Stop', 'session_id': '29acc215', 'cwd': str(self.root),
                       'transcript_path': str(log), 'stop_reason': 'end_turn'}
        self.run_intake('record', '--host', 'claude-code', '--store', self.store, payload=json.dumps(claude_stop), env=env)
        self.assertEqual(len(self.index()), 2)

    def test_a_record_not_yet_written_is_indexed_as_absent(self):
        log = self.home / '.copilot/session-state/later/events.jsonl'
        payload = {'sessionId': 'later', 'cwd': str(self.root), 'transcriptPath': str(log), 'stopReason': 'end_turn'}
        self.run_intake('record', '--store', self.store, payload=json.dumps(payload), env={'COPILOT_CLI': '1'})
        [entry] = self.index()
        self.assertEqual((entry['present'], entry['size'], entry['sha256']), (False, None, None))
        rows, _ = intake.listing(self.store)
        self.assertEqual(rows[0]['state'], 'missing')
        log.parent.mkdir(parents=True)
        log.write_text('{}\n')
        rows, _ = intake.listing(self.store)
        self.assertEqual(rows[0]['state'], 'written after the hook')

    def test_the_host_is_read_from_the_record_location_before_the_declaration(self):
        claude = Path('/h/.claude/projects/-x/abc.jsonl')
        self.assertEqual(intake.host_of(claude, {'COPILOT_CLI': '1'}, 'codex'), 'claude-code')
        self.assertEqual(intake.host_of(Path('/h/.codex/sessions/2026/rollout-x.jsonl.zst'), {}, None), 'codex')
        self.assertEqual(intake.host_of(Path('/h/.copilot/session-state/s/events.jsonl'), {}, None), 'github-copilot')
        self.assertEqual(intake.host_of(Path('/elsewhere/x.jsonl'), {}, 'claude-code'), 'claude-code')
        self.assertEqual(intake.host_of(None, {'COPILOT_HOOK_DIR': '/x'}, 'claude-code'), 'github-copilot')


class ListTests(Temporary):
    def entry(self, host, session_id, at, project, event='session_end', path=None, size=1):
        path = path or self.root / f'{session_id}.jsonl'
        if not path.exists():
            path.write_text('x' * size)
        return {'schema_version': 1, 'id': intake.entry_id(host, session_id), 'recorded_at': at, 'host': host,
                'format': intake.FORMAT[host], 'session_id': session_id, 'path': str(path), 'path_source': 'payload',
                'cwd': str(project), 'project': str(project), 'project_id': session.project_key(project), 'event': event,
                'host_event': 'SessionEnd', 'present': True, 'size': size, 'sha256': '0' * 64}

    def test_sessions_are_listed_once_each_and_filtered(self):
        alpha, beta = repository(self.root / 'alpha'), self.root / 'beta'
        beta.mkdir()
        entries = [self.entry('claude-code', 'a1', '2026-12-01T10:00:00+00:00', alpha, 'turn_end'),
                   self.entry('claude-code', 'a1', '2026-12-01T10:05:00+00:00', alpha),
                   self.entry('codex', 'b1', '2026-12-10T09:00:00+00:00', beta),
                   self.entry('github-copilot', 'c1', '2026-12-14T09:00:00+00:00', alpha)]
        self.store.mkdir()
        (self.store / 'sessions.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in entries) + 'garbage\n')
        rows, bad = intake.listing(self.store)
        self.assertEqual(bad, 1)
        self.assertEqual([row['session_id'] for row in rows], ['c1', 'b1', 'a1'])
        self.assertEqual(rows[2]['events'], ['session_end', 'turn_end'])
        self.assertEqual(rows[2]['lines'], 2)
        self.assertEqual([r['session_id'] for r in intake.listing(self.store, project=alpha)[0]], ['c1', 'a1'])
        self.assertEqual([r['session_id'] for r in intake.listing(self.store, host='codex')[0]], ['b1'])
        self.assertEqual([r['session_id'] for r in intake.listing(self.store, since='2026-12-10')[0]], ['c1', 'b1'])
        self.assertEqual([r['session_id'] for r in intake.listing(self.store, until='2026-12-10')[0]], ['b1', 'a1'])
        # A review run in the store that extracted a session marks it reviewed.
        run = self.store / 'alpha-1234/fix/baseline-1'
        run.mkdir(parents=True)
        (run / 'observation.json').write_text(json.dumps({'provenance': 'session-review:' + entries[2]['path']}))
        self.assertEqual([r['session_id'] for r in intake.listing(self.store, unreviewed=True)[0]], ['c1', 'a1'])
        printed = self.run_intake('--store', self.store, 'list', '--host', 'codex')
        self.assertIn('1 sessions', printed.stdout)
        self.assertIn('reviewed', printed.stdout)
        listed = json.loads(self.run_intake('--store', self.store, 'list', '--json').stdout)
        self.assertEqual(len(listed), 3)
        refused = self.run_intake('--store', self.store, 'list', '--since', 'yesterday')
        self.assertEqual(refused.returncode, 2)


class DraftTests(Temporary):
    def test_a_draft_from_a_claude_session_has_its_prompt_origin_and_no_criteria(self):
        project = repository(self.root / 'project', 'https://example.invalid/acme/widget.git')
        transcript = self.claude_transcript(project)
        self.run_intake('record', '--store', self.store, payload=self.claude_payload(transcript, project))
        [entry] = self.index()
        review = self.root / 'review-run'
        review.mkdir()
        (review / 'review.md').write_text('The worker retried forever.\n')
        result = self.run_intake('--store', self.store, 'draft', '--entry', entry['id'][:6], '--review', review)
        self.assertEqual(result.returncode, 0, result.stderr)
        path = Path(result.stdout.strip())
        self.assertEqual(path, self.store / session.project_key(project) / 'cases/claude-c1a2b3c4.json')
        self.assertIn('trim it to the task', result.stderr)
        self.assertIn('before reading how the session ended', result.stderr)
        self.assertIn('names no starting commit', result.stderr)
        document = json.loads(path.read_text())
        [case] = document['scenarios']
        self.assertEqual(case['prompt'], 'Fix the retry bug in the queue worker.')
        self.assertEqual(case['status'], 'candidate')
        self.assertEqual(case['outcome_criteria'], [])
        origin = case['origin']
        self.assertEqual((origin['host'], origin['format'], origin['session_id']), ('claude-code', 'claude', 'c1a2b3c4-0000'))
        self.assertEqual(origin['sha256'], hashlib.sha256(transcript.read_bytes()).hexdigest())
        self.assertEqual(origin['index_entry'], entry['id'])
        self.assertEqual(origin['review']['path'], str(review / 'review.md'))
        self.assertEqual(origin['start'], {'cwd': str(project), 'git_branch': 'main', 'cli_version': '2.1.347'})
        self.assertTrue(origin['prompt_evidence'].endswith(':2'))
        # It never invents criteria: the draft does not validate until the owner writes them.
        refused = self.run_evaluate('--suite', path, 'validate')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('Outcome criteria required', refused.stderr)
        again = self.run_intake('--store', self.store, 'draft', '--entry', entry['id'])
        self.assertEqual(again.returncode, 2)
        self.assertIn('Refusing to overwrite', again.stderr)
        # The draft now marks the session reviewed.
        self.assertEqual(intake.listing(self.store, unreviewed=True)[0], [])

    def test_codex_context_in_the_user_role_is_not_the_prompt_and_the_commit_is_kept(self):
        rollout = self.root / 'rollout-2026-12-15T08-15-28-0199.jsonl'
        rows = [{'type': 'session_meta', 'payload': {'id': '0199', 'cwd': str(self.root), 'cli_version': '0.177.1',
                                                      'git': {'commit_hash': 'a' * 40, 'branch': 'main',
                                                              'repository_url': 'https://example.invalid/r.git'}}},
                {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [
                    {'type': 'input_text', 'text': '<environment_context>\n  <cwd>/x</cwd>\n</environment_context>'}]}},
                {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [
                    {'type': 'input_text', 'text': '# AGENTS.md instructions for /x\n\n<INSTRUCTIONS>...'}]}},
                {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [
                    {'type': 'input_text', 'text': 'Make the ledger total its rows.'}]}}]
        rollout.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        output = self.root / 'drafts/ledger.json'
        result = self.run_intake('--store', self.store, 'draft', '--session', rollout, '--format', 'rollout',
                                 '--id', 'ledger-total', '--output', output)
        self.assertEqual(result.returncode, 0, result.stderr)
        [case] = json.loads(output.read_text())['scenarios']
        self.assertEqual(case['prompt'], 'Make the ledger total its rows.')
        self.assertEqual(case['origin']['start'], {'cwd': str(self.root), 'commit': 'a' * 40, 'git_branch': 'main',
                                                   'repository': 'https://example.invalid/r.git', 'cli_version': '0.177.1'})
        self.assertEqual(case['origin']['host'], 'codex')

    def test_copilot_start_state_and_an_exec_stream_without_a_prompt(self):
        log = self.root / 'events.jsonl'
        rows = [{'type': 'session.start', 'data': {'sessionId': 's1', 'copilotVersion': '1.0.125', 'context': {'cwd': '/w'}}},
                {'type': 'session.context_changed', 'data': {'cwd': '/w', 'gitRoot': '/w', 'branch': 'main', 'headCommit': 'b' * 40}},
                {'type': 'user.message', 'data': {'content': 'Say hello.', 'transformedContent': 'PRIVATE'}}]
        log.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        path, document = intake.draft(self.store, log, 'copilot')
        [case] = document['scenarios']
        self.assertEqual(case['prompt'], 'Say hello.')
        self.assertEqual(case['origin']['start'], {'cwd': '/w', 'cli_version': '1.0.125', 'git_root': '/w',
                                                   'git_branch': 'main', 'commit': 'b' * 40})
        self.assertEqual(path, self.store / session.project_key(Path('/w')) / 'cases/copilot-s1.json')
        stream = self.root / 'exec.jsonl'
        stream.write_text(json.dumps({'type': 'thread.started', 'thread_id': 't-9'}) + '\n')
        _, document = intake.draft(self.store, stream, 'exec')
        self.assertEqual(document['scenarios'][0]['prompt'], '')
        self.assertTrue(any('No typed prompt' in warning for warning in document['draft']['warnings']))

    def test_a_fixture_is_archived_from_the_starting_commit_without_touching_the_working_copy(self):
        repo = repository(self.root / 'repo')
        start = head(repo)
        (repo / 'README').write_text('later\n')
        git('commit', '-qam', 'later', cwd=repo)
        (repo / 'dirty.txt').write_text('uncommitted\n')
        hooks = repo / '.git/hooks/post-checkout'
        hooks.write_text('#!/bin/sh\ntouch "$GIT_DIR/../HOOK-RAN"\n')
        hooks.chmod(0o755)
        status = subprocess.run(['git', 'status', '--porcelain'], cwd=repo, capture_output=True, text=True).stdout
        before = head(repo)
        transcript = self.claude_transcript(repo)
        result = self.run_intake('--store', self.store, 'draft', '--session', transcript, '--format', 'claude',
                                 '--fixture-from-git', repo, '--commit', start[:10])
        self.assertEqual(result.returncode, 0, result.stderr)
        path = Path(result.stdout.strip())
        [case] = json.loads(path.read_text())['scenarios']
        fixture = path.parent / case['fixture']
        self.assertEqual((fixture / 'README').read_text(), 'start\n')
        self.assertFalse((fixture / 'dirty.txt').exists())
        self.assertEqual(case['origin']['fixture']['commit'], start)
        self.assertEqual(case['origin']['fixture']['method'], 'git archive')
        self.assertEqual(head(repo), before)
        self.assertEqual(subprocess.run(['git', 'status', '--porcelain'], cwd=repo, capture_output=True, text=True).stdout, status)
        self.assertFalse((repo / 'HOOK-RAN').exists())
        self.assertEqual((repo / 'README').read_text(), 'later\n')

    def test_a_fixture_holding_rubric_material_is_refused_and_removed(self):
        repo = repository(self.root / 'repo')
        (repo / 'suite.json').write_text(json.dumps({'schema_version': 1, 'scenarios': [
            {'id': 'x', 'prompt': 'p', 'outcome_criteria': ['done']}]}))
        git('add', '.', cwd=repo)
        git('commit', '-qm', 'suite', cwd=repo)
        transcript = self.claude_transcript(repo)
        output = self.root / 'cases/x.json'
        result = self.run_intake('--store', self.store, 'draft', '--session', transcript, '--format', 'claude',
                                 '--output', output, '--fixture-from-git', repo, '--commit', 'HEAD')
        self.assertEqual(result.returncode, 2)
        self.assertIn('rubric material', result.stderr)
        self.assertFalse(output.exists())
        self.assertFalse((self.root / 'cases/fixtures/x').exists())
        missing = self.run_intake('--store', self.store, 'draft', '--session', transcript, '--format', 'claude',
                                  '--output', output, '--fixture-from-git', repo)
        self.assertEqual(missing.returncode, 2)
        self.assertIn('--commit', missing.stderr)

    def test_a_named_output_in_a_repository_with_a_remote_is_written_with_a_warning(self):
        repo = repository(self.root / 'public', 'https://example.invalid/acme/public.git')
        transcript = self.claude_transcript(self.root)
        result = self.run_intake('--store', self.store, 'draft', '--session', transcript, '--format', 'claude',
                                 '--output', repo / 'cases/x.json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('inside a Git repository with a remote', result.stderr)


def suite(*cases):
    return {'schema_version': 1, 'scenarios': list(cases)}


def case(case_id, **fields):
    return {'id': case_id, 'prompt': f'Do {case_id}.', 'outcome_criteria': [{'id': 'done', 'kind': 'intent'}], **fields}


class LifecycleTests(Temporary):
    def write(self, data, where=None):
        path = (where or self.root) / 'suite.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return path

    def test_status_split_and_origin_are_checked(self):
        for bad, message in [({'status': 'draft'}, 'status is one of'),
                             ({'status': 'retired'}, 'gives its retired_reason'),
                             ({'status': 'active', 'retired_reason': 'old'}, 'belongs to a retired case'),
                             ({'split': 'test'}, 'split is one of'),
                             ({'origin': 'a session'}, 'origin is an object'),
                             ({'origin': {'sha256': 'abc'}}, 'origin.sha256'),
                             ({'origin': {'path': ''}}, 'origin.path')]:
            with self.assertRaisesRegex(ValueError, message):
                evaluate.validate_suite(suite(case('x', **bad)))
        evaluate.validate_suite(suite(case('x', status='retired', retired_reason='saturated', split='train',
                                           origin={'host': 'codex', 'sha256': 'a' * 64, 'start': {}})))

    def test_validate_counts_status_and_split_and_warns_about_unrunnable_active_cases(self):
        fixture = self.root / 'fixtures/a'
        fixture.mkdir(parents=True)
        (self.root / 'check.py').write_text('')
        checked = {'id': 'done', 'kind': 'intent', 'check': ['python3', '{suite_dir}/check.py']}
        path = self.write(suite(
            case('ready', status='active', split='train', fixture='fixtures/a', outcome_criteria=[checked]),
            case('bare', status='active'), case('new', status='candidate', origin={'host': 'codex'}),
            case('old', status='retired', retired_reason='duplicate'), case('plain')))
        result = self.run_evaluate('--suite', path, 'validate')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Status: 1 candidate, 2 active, 1 retired, 1 unstated; split: 1 train, 0 held-out, 4 unassigned; '
                      '1 with an origin', result.stdout)
        self.assertIn('bare is active but declares no fixture and no check', result.stderr)
        self.assertNotIn('ready is active', result.stderr)

    def test_a_suite_without_lifecycle_fields_validates_as_before(self):
        result = self.run_evaluate('--suite', self.write(suite(case('plain'))), 'validate')
        self.assertEqual(result.returncode, 0)
        self.assertNotIn('Status:', result.stdout)

    def test_held_out_cases_are_refused_in_a_repository_with_a_remote(self):
        held = suite(case('a', status='active', split='held-out'))
        public = repository(self.root / 'public', 'https://example.invalid/acme/public.git')
        path = self.write(held, public / 'evals')
        refused = self.run_evaluate('--suite', path, 'validate')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('visibility is unknown', refused.stderr)
        self.assertNotIn('Valid:', refused.stdout)
        allowed = self.run_evaluate('--suite', path, 'validate', '--allow-public-held-out')
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        self.assertIn('accepted in a repository with a remote', allowed.stdout)
        train_only = self.write(suite(case('a', status='active', split='train')), public / 'train')
        self.assertEqual(self.run_evaluate('--suite', train_only, 'validate').returncode, 0)
        local = repository(self.root / 'local')
        self.assertEqual(self.run_evaluate('--suite', self.write(held, local), 'validate').returncode, 0)
        self.assertEqual(self.run_evaluate('--suite', self.write(held, self.root / 'plain'), 'validate').returncode, 0)

    def test_saturation_is_reported_from_reports_and_the_ledger_and_never_applied(self):
        path = self.write(suite(case('easy', status='active'), case('hard', status='active'), case('idle', status='candidate')))

        def report(name, outcomes):
            target = self.root / f'{name}.json'
            target.write_text(json.dumps({'cases': [{'id': i, 'outcome': o, 'unusable': None, 'rubric_exposed': False}
                                                    for i, o in outcomes]}))
            return target
        first = report('r1', [('easy', True), ('hard', True), ('idle', True)])
        second = report('r2', [('easy', True), ('hard', False), ('idle', True)])
        third = report('r3', [('easy', True), ('easy::variant', True), ('hard', True)])
        before = path.read_bytes()
        result = self.run_evaluate('--suite', path, 'validate', '--report', first, '--report', second, '--report', third)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Saturation: read 3 scored reports; 1 active cases passed every usable recorded run (at least 3): '
                      'easy (4 runs)', result.stdout)
        self.assertIn('Recommendation only', result.stdout)
        self.assertEqual(path.read_bytes(), before)
        ledger = self.root / 'ledger.jsonl'
        digest = hashlib.sha256(b'proposal').hexdigest()
        reports = {'baseline': {'path': str(first), 'sha256': hashlib.sha256(first.read_bytes()).hexdigest()},
                   'candidate': {'path': str(third), 'sha256': '0' * 64}, 'noise_baseline': None}
        ledger.write_text(json.dumps({'schema_version': 1, 'type': 'registration', 'recorded_at': '2026-12-01T00:00:00Z',
                                      'proposal_sha256': digest, 'skill': 's', 'surface': 'body', 'decision_rule': {}}) + '\n'
                          + json.dumps({'schema_version': 1, 'type': 'verdict', 'recorded_at': '2026-12-02T00:00:00Z',
                                        'proposal_sha256': digest, 'skill': 's', 'surface': 'body', 'verdict': 'keep',
                                        'gate': None, 'reports': reports}) + '\n')
        from_ledger = self.run_evaluate('--suite', path, 'validate', '--ledger', ledger, '--saturation-runs', '1')
        self.assertIn('changed after the ledger recorded it', from_ledger.stderr)
        self.assertIn('read 1 scored reports; 2 active cases', from_ledger.stdout)
        unusable = report('r4', [('easy', False)])
        rows = json.loads(unusable.read_text())
        rows['cases'][0]['unusable'] = 'timeout'
        unusable.write_text(json.dumps(rows))
        self.assertEqual(evaluate.saturation(evaluate.load(path), [json.loads(p.read_text()) for p in (first, unusable)], 1),
                         {'easy': 1, 'hard': 1})


class SplitTests(Temporary):
    def suite_file(self, where=None, extra=()):
        cases = [case(f'p{i}', status='active', category='positive') for i in range(6)]
        cases += [case(f'n{i}', status='active', category='negative') for i in range(4)]
        cases += [case('draft', status='candidate'), *extra]
        path = (where or self.root) / 'suite.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(suite(*cases)))
        return path

    def test_a_stable_stratified_split_is_written_to_the_store_and_the_suite_is_left_alone(self):
        path = self.suite_file()
        before = path.read_bytes()
        result = self.run_intake('--store', self.store, 'split', '--suite', path, '--seed', '7')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(path.read_bytes(), before)
        self.assertIn('A proposer may read (train):', result.stdout)
        self.assertIn('Scores only, never their content (held-out):', result.stdout)
        [record] = list((self.store / 'splits').glob('suite-*.json'))
        data = json.loads(record.read_text())
        self.assertEqual(len(data['held_out']), 2 + 1)  # 30% of 6 positive and of 4 negative, rounded
        self.assertEqual(sum(i.startswith('p') for i in data['held_out']), 2)
        self.assertNotIn('draft', data['held_out'] + data['train'])
        self.run_intake('--store', self.store, 'split', '--suite', path, '--seed', '7')
        self.assertEqual(json.loads(record.read_text())['held_out'], data['held_out'], 'the same seed gives the same split')
        other = intake.assign(evaluate.load(path), seed=8)[0]
        self.assertEqual(len([i for i, s in other.items() if s == 'held-out']), 3)

    def test_declared_splits_are_kept_and_written_only_on_request(self):
        path = self.suite_file(extra=[case('p-kept', status='active', category='positive', split='held-out')])
        result, kept, _ = intake.assign(evaluate.load(path), seed=1)
        self.assertEqual(kept, ['p-kept'])
        self.assertEqual(result['p-kept'], 'held-out')
        self.assertEqual(sum(result[i] == 'held-out' for i in result if i.startswith('p')), 2)
        written = self.run_intake('--store', self.store, 'split', '--suite', path, '--seed', '1', '--write')
        self.assertEqual(written.returncode, 0, written.stderr)
        marked = {c['id']: c.get('split') for c in json.loads(path.read_text())['scenarios']}
        self.assertEqual({k: v for k, v in marked.items() if v}, result)
        self.assertIsNone(marked['draft'])
        # Once written, a new case changes nobody else's side.
        data = json.loads(path.read_text())
        data['scenarios'].append(case('p-new', status='active', category='positive'))
        path.write_text(json.dumps(data))
        again = intake.assign(evaluate.load(path), seed=1)[0]
        self.assertEqual({k: again[k] for k in result}, result)

    def test_writing_held_out_cases_into_a_repository_with_a_remote_is_refused(self):
        public = repository(self.root / 'public', 'https://example.invalid/acme/public.git')
        path = self.suite_file(public)
        before = path.read_bytes()
        refused = self.run_intake('--store', self.store, 'split', '--suite', path, '--write')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('Refusing to write', refused.stderr)
        self.assertEqual(path.read_bytes(), before)
        warned = self.run_intake('--store', self.store, 'split', '--suite', path)
        self.assertEqual(warned.returncode, 0)
        self.assertIn('visibility is unknown', warned.stderr)
        allowed = self.run_intake('--store', self.store, 'split', '--suite', path, '--write', '--allow-public-held-out')
        self.assertEqual(allowed.returncode, 0, allowed.stderr)

    def test_no_active_cases_or_a_bad_fraction_is_refused(self):
        path = self.root / 'suite.json'
        path.write_text(json.dumps(suite(case('x', status='candidate'))))
        refused = self.run_intake('--store', self.store, 'split', '--suite', path)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('No active cases', refused.stderr)
        with self.assertRaisesRegex(ValueError, 'between 0 and 1'):
            intake.assign(suite(case('x', status='active')), fraction=1)


class InstallHookTests(Temporary):
    def install(self, host, scope, *more, env=None):
        return self.run_intake('--store', self.store, 'install-hook', '--host', host, '--scope', scope, *more, env=env)

    def test_dry_run_prints_the_addition_and_writes_nothing(self):
        for host, target in [('claude-code', self.home / '.claude/settings.json'),
                             ('codex', self.home / '.codex/hooks.json'),
                             ('github-copilot', self.home / '.copilot/hooks/agent-eval-intake.json')]:
            result = self.install(host, 'user', '--dry-run')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f'file: {target} (new)', result.stdout)
            self.assertIn('intake.py record --host ' + host, result.stdout)
            self.assertIn('Dry run: nothing written', result.stdout)
            self.assertFalse(target.exists())
        self.assertEqual(list(self.home.iterdir()), [])

    def test_each_host_gets_its_own_shape_and_location(self):
        self.install('claude-code', 'user')
        self.install('codex', 'user')
        self.install('github-copilot', 'user')
        claude = json.loads((self.home / '.claude/settings.json').read_text())
        [group] = claude['hooks']['SessionEnd']
        self.assertEqual(group['hooks'][0]['type'], 'command')
        self.assertEqual(group['hooks'][0]['timeout'], 10)
        codex = json.loads((self.home / '.codex/hooks.json').read_text())
        self.assertEqual(codex['hooks']['SessionEnd'][0]['hooks'][0]['timeout'], 3)
        copilot = json.loads((self.home / '.copilot/hooks/agent-eval-intake.json').read_text())
        self.assertEqual(copilot['version'], 1)
        self.assertIn('--event agentStop', copilot['hooks']['agentStop'][0]['bash'])
        moved = self.root / 'moved'
        result = self.install('codex', 'user', env={'CODEX_HOME': str(moved)})
        self.assertIn(str(moved / 'hooks.json'), result.stdout)
        project = self.root / 'project'
        project.mkdir()
        for host, relative in [('claude-code', '.claude/settings.local.json'), ('codex', '.codex/hooks.json'),
                               ('github-copilot', '.github/copilot/settings.local.json')]:
            self.install(host, 'project', '--project', project)
            data = json.loads((project / relative).read_text())
            self.assertNotIn('version', data)
            self.assertEqual(len(data['hooks'][intake.INSTALL[host]]), 1)
        self.assertIn('/hooks', self.install('codex', 'project', '--project', project, '--event', 'Stop').stdout)
        wrong = self.install('codex', 'user', '--event', 'agentStop')
        self.assertEqual(wrong.returncode, 2)
        self.assertIn('codex configuration names these events: SessionEnd, Stop', wrong.stderr)

    def test_existing_configuration_is_kept_and_a_second_install_adds_nothing(self):
        settings = self.home / '.claude/settings.json'
        settings.parent.mkdir()
        existing = {'model': 'opus', 'permissions': {'allow': ['Bash(ls)']},
                    'hooks': {'SessionEnd': [{'matcher': 'clear', 'hooks': [{'type': 'command', 'command': 'echo bye'}]}],
                              'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'check'}]}]}}
        settings.write_text(json.dumps(existing))
        settings.chmod(0o640)
        result = self.install('claude-code', 'user')
        self.assertEqual(result.returncode, 0, result.stderr)
        after = json.loads(settings.read_text())
        self.assertEqual(after['model'], 'opus')
        self.assertEqual(after['permissions'], existing['permissions'])
        self.assertEqual(after['hooks']['PreToolUse'], existing['hooks']['PreToolUse'])
        self.assertEqual(after['hooks']['SessionEnd'][0], existing['hooks']['SessionEnd'][0])
        self.assertEqual(len(after['hooks']['SessionEnd']), 2)
        self.assertEqual(oct(settings.stat().st_mode & 0o777), oct(0o640))
        again = self.install('claude-code', 'user')
        self.assertIn('already installed', again.stdout)
        self.assertEqual(json.loads(settings.read_text()), after)

    def test_configuration_that_cannot_be_merged_safely_is_refused(self):
        settings = self.home / '.claude/settings.json'
        settings.parent.mkdir()
        for content, message in [('{"hooks": {} // comment\n}', 'not plain JSON'), ('[]', 'does not hold a JSON object'),
                                 ('{"hooks": {"SessionEnd": {}}}', 'is not a list'),
                                 ('{"hooks": {"SessionEnd": [{"matcher": "x"}]}}', 'has no hooks list'),
                                 ('{"hooks": {"SessionEnd": [{"hooks": [{"type": "command", "command": '
                                  '"python3 /old/intake.py record --host claude-code"}]}]}}', 'another intake hook')]:
            settings.write_text(content)
            result = self.install('claude-code', 'user')
            self.assertEqual(result.returncode, 2, content)
            self.assertIn(message, result.stderr)
            self.assertEqual(settings.read_text(), content)
        copilot = self.home / '.copilot/hooks/agent-eval-intake.json'
        copilot.parent.mkdir(parents=True)
        copilot.write_text('{"version": 2, "hooks": {}}')
        self.assertIn('not a version 1 Copilot hook file', self.install('github-copilot', 'user').stderr)

    def test_the_installed_command_records_a_session(self):
        self.install('claude-code', 'user')
        settings = json.loads((self.home / '.claude/settings.json').read_text())
        command = settings['hooks']['SessionEnd'][0]['hooks'][0]['command']
        self.assertEqual(shlex.split(command)[-2:], ['--store', str(self.store)])
        transcript = self.claude_transcript(self.root)
        result = subprocess.run(['sh', '-c', command], input=self.claude_payload(transcript, self.root),
                                capture_output=True, text=True, env=self.environment)
        self.assertEqual((result.returncode, result.stdout), (0, ''))
        self.assertEqual(self.index()[0]['host'], 'claude-code')


class StoreLayoutTests(unittest.TestCase):
    def test_the_project_key_is_the_review_directory_project(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / 'my project'
            project.mkdir()
            run = session.review_directory(project, 'case', 'label', Path(temp) / 'store')
            self.assertEqual(run.parents[1].name, session.project_key(project))


if __name__ == '__main__':
    unittest.main()
