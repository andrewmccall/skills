"""Cases a machine can start and decide: per-case fixtures, and checks whose exit status is a criterion's verdict."""
import copy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / 'skills/engineering/agent-eval/scripts'


def module(name):
    spec = importlib.util.spec_from_file_location(f'checks_{name}', BASE / f'{name}.py')
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


evaluate, blind = module('evaluate'), module('blind')
PYTHON = sys.executable


def check(script, *arguments):
    return [PYTHON, '{suite_dir}/checks/' + script, *arguments]


class Layout(unittest.TestCase):
    """A suite directory with graders and a fixture beside the suite file, and captured workspaces elsewhere."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / 'suites'
        (self.home / 'checks').mkdir(parents=True)
        (self.home / 'fixtures/queue').mkdir(parents=True)
        (self.home / 'fixtures/queue/queue.py').write_text('RETRIES = 0\n')
        self.grader('retries.py', 'import sys\nsys.exit(0 if "RETRIES = 3" in open("queue.py").read() else 1)\n')
        self.grader('never.py', 'import sys\nprint("the interface changed")\nsys.exit(3)\n')
        self.suite_path = self.home / 'suite.json'
        self.suite = {'schema_version': 1, 'scenarios': [{
            'id': 'fix-queue', 'prompt': 'Fix the retry bug.', 'fixture': 'fixtures/queue',
            'outcome_criteria': [{'id': 'retries_succeed', 'kind': 'intent', 'check': check('retries.py')},
                                 {'id': 'interface_kept', 'kind': 'proxy', 'check': check('never.py')},
                                 {'id': 'explained', 'kind': 'proxy'}, 'merged']}]}
        self.write()

    def grader(self, name, body):
        (self.home / 'checks' / name).write_text(body)

    def write(self, suite=None):
        self.suite_path.write_text(json.dumps(suite or self.suite))

    def workspace(self, name=None, retries=3):
        path = self.root / 'artifacts' / (name or f'run-{len(list(self.root.glob("artifacts/*")))}') / 'workspace'
        path.mkdir(parents=True)
        (path / 'queue.py').write_text(f'RETRIES = {retries}\n')
        return path

    def captured(self, workspace=None, **changes):
        """An observation as the reference adapter leaves it: unjudged, with the workspace it kept."""
        return {'case_id': 'fix-queue', 'complete': False, 'coverage': {}, 'label': 'candidate', 'cost': {'wall_minutes': 4},
                **({'capture': {'host': 'stub', 'workspace': str(workspace)}} if workspace else {}), **changes}

    def checked(self, observations, **options):
        return evaluate.run_checks(self.suite, self.suite_path, observations, self.root / 'logs', **options)

    def cli(self, *args):
        return subprocess.run([PYTHON, str(BASE / 'evaluate.py'), '--profile', 'none', '--suite', str(self.suite_path), *map(str, args)],
                              capture_output=True, text=True)


class SuiteTests(Layout):
    def test_a_check_is_a_non_empty_argv_of_strings_with_known_placeholders(self):
        for bad, words in [([], 'non-empty argv'), ('python3 check.py', 'non-empty argv'), (['python3', 3], 'non-empty argv'),
                           (['python3', ''], 'non-empty argv'), ({'argv': ['true']}, 'non-empty argv'),
                           (['python3', '{home}/check.py'], r'unknown placeholder in check: \{home\}'),
                           (['{suite_dir}/x', '{case_id}', '{Workspace}'], r'\{Workspace\}, \{case_id\}')]:
            suite = copy.deepcopy(self.suite)
            suite['scenarios'][0]['outcome_criteria'][0]['check'] = bad
            with self.assertRaisesRegex(ValueError, words, msg=bad):
                evaluate.validate_suite(suite)
        suite = copy.deepcopy(self.suite)
        suite['scenarios'][0]['outcome_criteria'][0]['check'] = [PYTHON, '-c', 'print({"a": 1})', '{workspace}/queue.py', '{fixture}']
        evaluate.validate_suite(suite)
        del suite['scenarios'][0]['fixture']
        with self.assertRaisesRegex(ValueError, 'declares no fixture'):
            evaluate.validate_suite(suite)
        suite['scenarios'][0]['outcome_criteria'] = [{'id': 'merged', 'check': ['true']}]
        with self.assertRaisesRegex(ValueError, 'Outcome criteria are names or'):
            evaluate.validate_suite(suite)

    def test_validate_checks_each_fixture_is_a_directory(self):
        self.assertEqual(self.cli('validate').returncode, 0)
        for fixture, words in [('fixtures/missing', 'fixture is not a directory'), ('checks/retries.py', 'fixture is not a directory'),
                               (str(self.home / 'fixtures/queue'), 'relative to the suite file'), ('', 'relative to the suite file'),
                               (['fixtures/queue'], 'relative to the suite file'), ('~/fixtures', 'relative to the suite file')]:
            suite = copy.deepcopy(self.suite)
            suite['scenarios'][0]['fixture'] = fixture
            self.write(suite)
            refused = self.cli('validate')
            self.assertEqual(refused.returncode, 2, fixture)
            self.assertIn(words, refused.stderr)
        suite = copy.deepcopy(self.suite)
        suite['scenarios'][0]['context'] = {'fixture': '/elsewhere'}
        with self.assertRaisesRegex(ValueError, 'declare the fixture once'):
            evaluate.validate_suite(suite)

    def test_a_fixture_holding_rubric_material_is_refused_and_named(self):
        fixture = self.home / 'fixtures/queue'
        for name, make, words in [
                ('docs/notes.md', lambda path: path.write_text('The outcome_criteria are retries_succeed.\n'), 'docs/notes.md contains outcome_criteria'),
                ('suite-copy.json', lambda path: path.write_bytes(self.suite_path.read_bytes()), 'suite-copy.json contains outcome_criteria'),
                ('big.bin', lambda path: path.write_bytes(b'x' * ((1 << 20) - 7) + b'outcome_criteria' + b'y' * 100), 'big.bin contains outcome_criteria'),
                ('rubric', lambda path: path.symlink_to(self.suite_path), 'rubric is or leads to the suite file'),
                ('up', lambda path: path.symlink_to(self.home, target_is_directory=True), 'up is or leads to the suite file')]:
            path = fixture / name
            path.parent.mkdir(exist_ok=True)
            make(path)
            refused = self.cli('validate')
            self.assertEqual(refused.returncode, 2, name)
            self.assertIn('holds rubric material an agent started from it could read', refused.stderr)
            self.assertIn(words, refused.stderr)
            path.unlink()
            self.assertEqual(self.cli('validate').returncode, 0, name)
        for inside in ['.', '..']:
            suite = copy.deepcopy(self.suite)
            suite['scenarios'][0]['fixture'] = inside
            self.write(suite)
            refused = self.cli('validate')
            self.assertEqual(refused.returncode, 2)
            self.assertIn('contains the suite file', refused.stderr)

    def test_a_check_file_must_exist_and_sit_outside_the_fixture(self):
        suite = copy.deepcopy(self.suite)
        suite['scenarios'][0]['outcome_criteria'][0]['check'] = check('gone.py')
        self.write(suite)
        refused = self.cli('validate')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('fix-queue: retries_succeed: check file not found', refused.stderr)
        (self.home / 'fixtures/queue/grade.py').write_text('raise SystemExit(0)\n')
        suite['scenarios'][0]['outcome_criteria'][0]['check'] = [PYTHON, '{suite_dir}/fixtures/queue/grade.py']
        self.write(suite)
        refused = self.cli('validate')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('inside the fixture the agent gets a copy of', refused.stderr)
        suite['scenarios'][0]['outcome_criteria'][0]['check'] = [PYTHON, '{fixture}/grade.py']
        self.write(suite)
        self.assertEqual(self.cli('validate').returncode, 0)

    def test_checks_without_a_fixture_warn_and_validate_counts_what_can_run(self):
        result = self.cli('validate')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn('Runnable: 1 of 1 scenarios declare a fixture; 2 of 4 outcome criteria declare a check', result.stdout)
        suite = copy.deepcopy(self.suite)
        del suite['scenarios'][0]['fixture']
        suite['scenarios'].append({'id': 'tidy-docs', 'prompt': 'Fix the links.', 'outcome_criteria': [{'id': 'links_resolve', 'kind': 'intent'}]})
        self.write(suite)
        result = self.cli('validate')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.count('Warning'), 1)
        self.assertIn('Warning: fix-queue declares checks (retries_succeed, interface_kept) but no fixture', result.stderr)
        self.assertIn('Runnable: 0 of 2 scenarios declare a fixture; 2 of 5 outcome criteria declare a check', result.stdout)
        suite['scenarios'][0]['context'] = {'fixture': '/prepared/elsewhere'}
        self.assertEqual(evaluate.lint_runnable(suite)[0], [])


class RunnerTests(Layout):
    def adapter(self):
        log, script = self.root / 'requests.jsonl', self.root / 'adapter.py'
        script.write_text('import json, sys\nrequest = json.load(sys.stdin)\n'
                          f'open({str(log)!r}, "a").write(json.dumps(request) + "\\n")\n'
                          'print(json.dumps({"case_id": request["case_id"], "complete": False}))\n')
        return f'{PYTHON} {script}', log

    def test_the_request_names_the_fixture_and_nothing_of_the_rubric(self):
        self.suite['scenarios'][0].update(
            variants=[{'id': 'terse', 'prompt': 'Retries are broken.'}], human_decisions=['retry-limit'], tensions=['Local fix / root cause'],
            category='boundary', context={'branch': 'main'})
        self.suite['scenarios'].append({'id': 'tidy-docs', 'prompt': 'Fix the links.', 'outcome_criteria': ['links_resolve']})
        self.write()
        command, log = self.adapter()
        evaluate.run_adapter(self.suite, command, self.root / 'run.jsonl', 'candidate', 10, 'suite out of reach', suite_path=self.suite_path)
        requests = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual([r['case_id'] for r in requests], ['fix-queue', 'fix-queue::terse', 'tidy-docs'])
        for request in requests[:2]:
            self.assertEqual(set(request), {'schema_version', 'case_id', 'prompt', 'context', 'fixture'})
            self.assertEqual(request['fixture'], str(self.home / 'fixtures/queue'))
            self.assertTrue(Path(request['fixture']).is_absolute())
            self.assertEqual(request['context'], {'branch': 'main'})
        self.assertEqual(set(requests[2]), {'schema_version', 'case_id', 'prompt', 'context'})
        sent = log.read_text()
        for private in ['outcome_criteria', 'retries_succeed', 'interface_kept', 'explained', 'merged', 'links_resolve', 'checks',
                        'retries.py', 'suite.json', 'retry-limit', 'human_decisions', 'tensions', 'Local fix', 'boundary', 'intent', 'proxy']:
            self.assertNotIn(private, sent, private)
        repeated = self.root / 'repeated.jsonl'
        log.unlink()
        evaluate.run_adapter(self.suite, command, repeated, 'candidate', 10, 'suite out of reach', attempts=2, suite_path=self.suite_path)
        self.assertEqual(set(json.loads(log.read_text().splitlines()[0])), {'schema_version', 'case_id', 'prompt', 'context', 'attempt', 'fixture'})

    def test_the_runner_refuses_a_fixture_it_cannot_place_or_trust_before_any_agent_starts(self):
        command, log = self.adapter()
        with self.assertRaisesRegex(ValueError, 'relative to the suite file: supply its path'):
            evaluate.run_adapter(self.suite, command, self.root / 'unplaced.jsonl', 'x', 10, 'suite out of reach')
        (self.home / 'fixtures/queue/rubric.yaml').write_text('outcome_criteria:\n  - retries_succeed\n')
        with self.assertRaisesRegex(ValueError, 'rubric.yaml contains outcome_criteria'):
            evaluate.run_adapter(self.suite, command, self.root / 'leaky.jsonl', 'x', 10, 'suite out of reach', suite_path=self.suite_path)
        self.assertFalse(log.exists())
        self.assertFalse((self.root / 'leaky.jsonl').exists())

    def test_the_run_command_passes_the_suite_location(self):
        command, log = self.adapter()
        result = self.cli('run', '--adapter', command, '--label', 'x', '--isolation', 'suite out of reach', '--output', self.root / 'run.jsonl')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(log.read_text())['fixture'], str(self.home / 'fixtures/queue'))


class CheckTests(Layout):
    def test_exit_status_decides_the_declared_criteria_and_nothing_else_changes(self):
        source = self.captured(self.workspace(), attempt=2, models=['model-a'],
                               outcome={'explained': {'passed': None, 'evidence': []}})
        untouched = copy.deepcopy(source)
        (obs,), tally = self.checked([source])
        self.assertEqual(source, untouched)
        self.assertEqual(tally, {'passed': 1, 'failed': 1, 'unjudged': 0, 'kept_as_judged': 0, 'runs_skipped': 0})
        passed, failed = obs['outcome']['retries_succeed'], obs['outcome']['interface_kept']
        self.assertEqual((passed['passed'], failed['passed']), (True, False))
        record = obs['checks']['retries_succeed']
        self.assertEqual(set(record), {'passed', 'exit_status', 'reason', 'command', 'log'})
        self.assertEqual((record['passed'], record['exit_status'], record['reason']), (True, 0, None))
        self.assertEqual(record['command'], [PYTHON, str(self.home / 'checks/retries.py')])
        self.assertEqual((obs['checks']['interface_kept']['passed'], obs['checks']['interface_kept']['exit_status']), (False, 3))
        # The evidence names the command, its exit status and where its output went.
        log = Path(obs['checks']['interface_kept']['log'])
        self.assertEqual(failed['evidence'], [f"check: {PYTHON} {self.home / 'checks/never.py'} exited 3; output: {log}"])
        self.assertTrue(log.is_absolute())
        self.assertIn('the interface changed', log.read_text())
        self.assertIn('exit status 3', log.read_text())
        self.assertEqual(log.parent.parent, self.root / 'logs')
        # Every other field, and every criterion without a check, is as it came.
        self.assertEqual(obs['outcome']['explained'], {'passed': None, 'evidence': []})
        self.assertNotIn('merged', obs['outcome'])
        self.assertEqual(set(obs['checks']), {'retries_succeed', 'interface_kept'})
        rest = {key: value for key, value in obs.items() if key not in ('outcome', 'checks')}
        self.assertEqual(rest, {key: value for key, value in source.items() if key != 'outcome'})

    def test_a_check_runs_in_the_workspace_with_its_placeholders_filled(self):
        self.grader('where.py', 'import os, sys\nprint(os.getcwd())\nprint(sys.argv[1:])\n'
                                'sys.exit(0 if os.path.samefile(os.getcwd(), sys.argv[1]) and os.path.isfile(sys.argv[2] + "/queue.py") else 1)\n')
        self.suite['scenarios'][0]['outcome_criteria'] = [{'id': 'placed', 'kind': 'proxy', 'check': check('where.py', '{workspace}', '{fixture}', 'x={suite_dir}')}]
        workspace = self.workspace()
        (obs,), _ = self.checked([self.captured(workspace)])
        self.assertIs(obs['outcome']['placed']['passed'], True, Path(obs['checks']['placed']['log']).read_text())
        self.assertEqual(obs['checks']['placed']['command'][2:], [str(workspace), str(self.home / 'fixtures/queue'), f'x={self.home}'])

    def test_a_run_without_a_workspace_is_never_checked(self):
        self.grader('retries.py', f'open({str(self.root / "ran")!r}, "w").write("x")\n')
        gone = self.root / 'artifacts/gone/workspace'
        for observation, words in [(self.captured(), 'the observation names no captured workspace'),
                                   (self.captured(capture={'workspace': None}), 'the observation names no captured workspace'),
                                   (self.captured(capture={'workspace': 'relative/workspace'}), 'the observation names no captured workspace'),
                                   (self.captured(gone), f'the captured workspace is not a directory: {gone}')]:
            (obs,), tally = self.checked([observation])
            self.assertEqual(tally['unjudged'], 2)
            self.assertNotIn('outcome', obs)
            for name in ['retries_succeed', 'interface_kept']:
                self.assertEqual(obs['checks'][name], {'passed': None, 'exit_status': None, 'reason': words, 'command': None, 'log': None})
            report = evaluate.score(self.suite, None, [obs])
            self.assertEqual((report['summary']['criteria_judged'], report['cases'][0]['outcome']), (0, None))
        self.assertFalse((self.root / 'ran').exists())
        self.assertFalse((self.root / 'logs').exists())

    def test_unusable_and_exposed_runs_are_skipped_as_they_came(self):
        self.grader('retries.py', f'open({str(self.root / "ran")!r}, "w").write("x")\n')
        sources = [self.captured(self.workspace('a'), unusable='timeout'), self.captured(self.workspace('b'), attempt=2, rubric_exposed=True)]
        filled, tally = self.checked(sources)
        self.assertEqual(filled, sources)
        self.assertEqual((tally['runs_skipped'], tally['passed'] + tally['failed'] + tally['unjudged']), (2, 0))
        self.assertFalse((self.root / 'ran').exists())
        unjudged_exposure = self.captured(self.workspace('c'), attempt=3, rubric_exposed=None)
        self.assertEqual(self.checked([unjudged_exposure])[1]['runs_skipped'], 0)

    def test_a_criterion_a_judge_decided_is_kept_unless_asked(self):
        workspace = self.workspace(retries=0)
        judged = self.captured(workspace, outcome={'retries_succeed': {'passed': True, 'evidence': ['session.jsonl:88'], 'note': 'said so'},
                                                   'interface_kept': {'passed': None, 'evidence': []}})
        (kept,), tally = self.checked([judged])
        self.assertEqual(kept['outcome']['retries_succeed'], judged['outcome']['retries_succeed'])
        self.assertEqual(kept['checks']['retries_succeed'],
                         {'passed': None, 'exit_status': None, 'reason': 'already judged, and kept', 'command': None, 'log': None})
        self.assertIs(kept['outcome']['interface_kept']['passed'], False)
        self.assertEqual(tally, {'passed': 0, 'failed': 1, 'unjudged': 0, 'kept_as_judged': 1, 'runs_skipped': 0})
        self.assertEqual([c['decided_by'] for c in evaluate.score(self.suite, None, [kept])['cases'][0]['criteria']],
                         ['judge', 'check', None, None])
        (replaced,), tally = evaluate.run_checks(self.suite, self.suite_path, [judged], self.root / 'again', replace_judged=True)
        self.assertIs(replaced['outcome']['retries_succeed']['passed'], False)
        self.assertEqual(replaced['outcome']['retries_succeed']['note'], 'said so')
        self.assertEqual(replaced['checks']['retries_succeed']['replaced_judgement'], {'passed': True, 'evidence': ['session.jsonl:88']})
        self.assertEqual((tally['failed'], tally['kept_as_judged']), (2, 0))
        # A verdict an earlier check wrote is the check's own: a second pass renews it without being asked.
        (workspace / 'queue.py').write_text('RETRIES = 3\n')
        (renewed,), _ = evaluate.run_checks(self.suite, self.suite_path, [replaced], self.root / 'third')
        self.assertIs(renewed['outcome']['retries_succeed']['passed'], True)
        self.assertEqual(renewed['checks']['retries_succeed']['replaced_judgement'], {'passed': True, 'evidence': ['session.jsonl:88']})

    def test_a_check_that_does_not_finish_or_cannot_start_leaves_the_criterion_unjudged_with_the_reason(self):
        marker = self.root / 'grandchild-finished'
        self.grader('slow.py', 'import subprocess, sys, time\n'
                               f'subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.2); open({str(marker)!r}, \'w\').write(\'x\')"])\n'
                               'print("started", flush=True)\ntime.sleep(60)\n')
        self.suite['scenarios'][0]['outcome_criteria'] = [
            {'id': 'slow', 'kind': 'proxy', 'check': check('slow.py')},
            {'id': 'no_program', 'kind': 'proxy', 'check': ['no-such-grader-program', '--flag']},
            {'id': 'no_file', 'kind': 'proxy', 'check': ['./tools/grade.sh']},
            {'id': 'no_grader', 'kind': 'proxy', 'check': check('removed.py')},
            {'id': 'no_fixture', 'kind': 'proxy', 'check': [PYTHON, '-c', 'pass', '{fixture}']}]
        self.suite['scenarios'][0]['fixture'] = 'fixtures/removed'
        judged = self.captured(self.workspace(), outcome={'slow': {'passed': True, 'evidence': ['judge']}})
        started = time.monotonic()
        (obs,), tally = self.checked([judged], timeout=0.5, replace_judged=True)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(tally, {'passed': 0, 'failed': 0, 'unjudged': 5, 'kept_as_judged': 0, 'runs_skipped': 0})
        reasons = {name: record['reason'] for name, record in obs['checks'].items()}
        self.assertEqual(reasons['slow'], 'timed out after 0.5 s')
        self.assertEqual(reasons['no_program'], 'command not found: no-such-grader-program')
        self.assertEqual(reasons['no_file'], 'command not found: ./tools/grade.sh')
        self.assertEqual(reasons['no_grader'], f"check file not found: {self.home / 'checks/removed.py'}")
        self.assertEqual(reasons['no_fixture'], f"the fixture is not a directory: {self.home / 'fixtures/removed'}")
        self.assertTrue(all(record['passed'] is None and record['exit_status'] is None for record in obs['checks'].values()))
        # The judge's verdict stands when the check decided nothing, and nothing was replaced.
        self.assertEqual(obs['outcome'], judged['outcome'])
        self.assertNotIn('replaced_judgement', obs['checks']['slow'])
        log = Path(obs['checks']['slow']['log']).read_text()
        self.assertIn('started', log)
        self.assertIn('timed out after 0.5 s', log)
        time.sleep(1.5)
        self.assertFalse(marker.exists(), 'the timed-out check left a process running')
        with self.assertRaisesRegex(ValueError, 'timeout'):
            self.checked([judged], timeout=0)

    def test_a_check_gets_no_ambient_token_and_an_empty_home(self):
        self.grader('environment.py', 'import json, os\nprint(json.dumps({**os.environ, "home_holds": os.listdir(os.environ["HOME"])}))\n')
        self.suite['scenarios'][0]['outcome_criteria'] = [{'id': 'seen', 'kind': 'proxy', 'check': check('environment.py')}]
        secrets = {'GH_TOKEN': 'gh-secret', 'GITHUB_TOKEN': 'github-secret', 'ANTHROPIC_API_KEY': 'key-secret',
                   'PYTHONPATH': '/somewhere', 'NEEDED_BY_THE_CHECK': 'yes', 'LANG': 'C.UTF-8'}
        def seen(**options):
            (obs,), _ = evaluate.run_checks(self.suite, self.suite_path, [self.captured(workspace)],
                                            self.root / f'logs-{len(options)}', **options)
            self.assertIs(obs['outcome']['seen']['passed'], True)
            text = Path(obs['checks']['seen']['log']).read_text()
            return json.loads(next(line for line in text.splitlines() if line.startswith('{')))
        workspace = self.workspace()
        with mock.patch.dict(os.environ, secrets):
            found = seen()
            self.assertEqual(set(found) & set(secrets), {'LANG'})
            self.assertNotIn('secret', json.dumps(found))
            self.assertNotEqual(found['HOME'], os.environ.get('HOME'))
            self.assertEqual(found['home_holds'], [])
            self.assertFalse(Path(found['HOME']).exists(), 'the stand-in home outlived the checks')
            passed = seen(pass_env=['NEEDED_BY_THE_CHECK', 'NOT_SET_ANYWHERE'])
            self.assertEqual(passed['NEEDED_BY_THE_CHECK'], 'yes')
            self.assertNotIn('GH_TOKEN', passed)

    @unittest.skipIf(os.name == 'nt', 'executable bits and PATH entries are POSIX here')
    def test_a_bare_command_name_is_never_found_in_the_workspace(self):
        workspace, ran = self.workspace(), self.root / 'planted-ran'
        planted = workspace / 'grade-it'
        planted.write_text(f'#!/bin/sh\necho planted > {ran}\nexit 0\n')
        planted.chmod(0o755)
        (workspace / 'bin').mkdir()
        (workspace / 'bin/grade-it').write_text(planted.read_text())
        (workspace / 'bin/grade-it').chmod(0o755)
        self.suite['scenarios'][0]['outcome_criteria'] = [{'id': 'graded', 'kind': 'proxy', 'check': ['grade-it']}]
        path = os.pathsep.join([str(workspace), str(workspace / 'bin'), '', '.', 'bin', os.environ.get('PATH', os.defpath)])
        cwd = os.getcwd()
        try:
            os.chdir(workspace)  # so that an empty or relative PATH entry would mean the workspace for this process too
            with mock.patch.dict(os.environ, {'PATH': path}):
                (obs,), tally = self.checked([self.captured(workspace)])
                self.assertEqual(obs['checks']['graded']['reason'], 'command not found: grade-it')
                self.assertEqual(tally['unjudged'], 1)
                self.assertFalse(ran.exists())
                # A path the suite writes out is the suite's choice, and runs.
                self.suite['scenarios'][0]['outcome_criteria'] = [{'id': 'graded', 'kind': 'proxy', 'check': ['./grade-it']}]
                (obs,), _ = evaluate.run_checks(self.suite, self.suite_path, [self.captured(workspace)], self.root / 'named')
                self.assertIs(obs['outcome']['graded']['passed'], True)
                self.assertTrue(ran.exists())
                environment = evaluate.check_environment(workspace, self.root / 'home')
        finally:
            os.chdir(cwd)
        entries = environment['PATH'].split(os.pathsep)
        self.assertTrue(all(os.path.isabs(entry) and workspace not in [Path(entry), *Path(entry).parents] for entry in entries), entries)

    def test_a_judged_observation_takes_its_workspace_from_the_runners_record(self):
        workspace = self.workspace()
        ran = [self.captured(workspace), self.captured(self.workspace('second', retries=0), attempt=2)]
        judged = [{'case_id': 'fix-queue', 'label': 'candidate', 'complete': True, 'outcome': {'explained': {'passed': True, 'evidence': ['x']}}},
                  {'case_id': 'fix-queue', 'label': 'candidate', 'attempt': 2, 'complete': True}]
        filled, tally = self.checked(judged, captured=ran)
        self.assertEqual([obs['outcome']['retries_succeed']['passed'] for obs in filled], [True, False])
        self.assertTrue(all('capture' not in obs for obs in filled))
        self.assertEqual(tally['unjudged'], 0)
        # Another variant's workspace is never borrowed.
        other = [{**judged[0], 'label': 'baseline'}, {'case_id': 'fix-queue', 'label': 'candidate', 'attempt': 3, 'complete': True}]
        filled, tally = evaluate.run_checks(self.suite, self.suite_path, other, self.root / 'other', captured=ran)
        self.assertEqual(tally['unjudged'], 4)
        self.assertEqual(filled[0]['checks']['retries_succeed']['reason'], 'the captured run is labelled candidate, this observation baseline')
        self.assertEqual(filled[1]['checks']['retries_succeed']['reason'], 'the observation names no captured workspace')
        twice, _ = evaluate.run_checks(self.suite, self.suite_path, judged[:1], self.root / 'twice', captured=[ran[0], ran[0]])
        self.assertEqual(twice[0]['checks']['retries_succeed']['reason'], 'several captured runs match this case and attempt')

    def test_an_unknown_case_or_a_malformed_observation_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'Unknown observation: other'):
            self.checked([{'case_id': 'other'}])
        with self.assertRaisesRegex(ValueError, 'objects keyed by criterion'):
            self.checked([self.captured(self.workspace(), outcome=[])])

    def test_the_command_writes_new_observations_and_refuses_to_overwrite(self):
        (self.root / 'run.jsonl').write_text('\n'.join(json.dumps(row) for row in [
            self.captured(self.workspace('a')), self.captured(self.workspace('b', retries=1), attempt=2),
            self.captured(self.workspace('c'), attempt=3, unusable='timeout')]))
        output = self.root / 'out' / 'checked.jsonl'
        result = self.cli('check', '--observations', self.root / 'run.jsonl', '--output', output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], str(output))
        self.assertIn('Checks: 1 passed, 3 failed, 0 left unjudged; 0 already judged and kept; 1 unusable or exposed runs skipped; '
                      f'output in {output}.logs', result.stdout)
        rows = evaluate.read_observations(output)
        self.assertEqual([row.get('attempt') for row in rows], [None, 2, 3])
        self.assertEqual([row.get('outcome', {}).get('retries_succeed', {}).get('passed') for row in rows], [True, False, None])
        self.assertTrue((self.root / 'out' / 'checked.jsonl.logs').is_dir())
        before = output.read_text()
        for blocked in [output, self.root / 'fresh.jsonl']:
            (self.root / 'fresh.jsonl.logs').mkdir(exist_ok=True)
            refused = self.cli('check', '--observations', self.root / 'run.jsonl', '--output', blocked)
            self.assertEqual(refused.returncode, 2)
            self.assertIn('Refusing to overwrite checked observations', refused.stderr)
        self.assertEqual(output.read_text(), before)
        self.assertFalse((self.root / 'fresh.jsonl').exists())
        replaced = self.cli('check', '--observations', output, '--output', self.root / 'again.jsonl', '--replace-judged',
                            '--timeout', '30', '--pass-env', 'HOME', '--captured', self.root / 'run.jsonl')
        self.assertEqual(replaced.returncode, 0, replaced.stderr)
        self.assertEqual(self.cli('check', '--observations', output, '--output', self.root / 'bad.jsonl', '--timeout', '0').returncode, 2)


class ScoringTests(Layout):
    def judged(self, **outcome):
        return {'case_id': 'fix-queue', 'complete': True, 'capture': {'workspace': str(self.workspace())},
                'outcome': {name: {'passed': verdict, 'evidence': ['session.jsonl:9']} for name, verdict in outcome.items()}}

    def test_the_report_tells_criteria_a_check_decided_from_those_a_judge_decided(self):
        (obs,), _ = self.checked([self.judged(explained=True, merged=False)])
        report = evaluate.score(self.suite, None, [obs])
        row = report['cases'][0]
        self.assertEqual([(c['id'], c['passed'], c['decided_by']) for c in row['criteria']],
                         [('retries_succeed', True, 'check'), ('interface_kept', False, 'check'),
                          ('explained', True, 'judge'), ('merged', False, 'judge')])
        self.assertTrue(all(set(c) == {'id', 'kind', 'severity', 'passed', 'decided_by'} for c in row['criteria']))
        self.assertEqual((row['criteria_decided_by_check'], row['criteria_decided_by_judge']), (2, 2))
        summary = report['summary']
        self.assertEqual((summary['criteria_judged'], summary['criteria_decided_by_check'], summary['criteria_decided_by_judge']), (4, 2, 2))
        self.assertEqual((summary['task_success_rate'], summary['criterion_pass_rate']), (0, 0.5))
        text = evaluate.markdown(report)
        self.assertIn('| criteria decided by check | 2 |', text)
        self.assertIn('| criteria decided by judge | 2 |', text)
        self.assertIn('| Case | Route pass | Outcome | Criteria passed | By check / judge |', text)
        self.assertIn('| fix-queue | N/A | False | 2/4 | 2 / 2 |', text)
        # A verdict changed after the check ran is no longer the check's.
        obs['outcome']['interface_kept'] = {'passed': True, 'evidence': ['a judge read the diff']}
        edited = evaluate.score(self.suite, None, [obs])
        self.assertEqual([c['decided_by'] for c in edited['cases'][0]['criteria']], ['check', 'judge', 'judge', 'judge'])
        self.assertEqual(edited['summary']['criteria_decided_by_check'], 1)

    def test_counts_follow_the_judged_population_and_an_unjudged_criterion_is_nobodys(self):
        (obs,), _ = self.checked([self.judged()])
        report = evaluate.score(self.suite, None, [obs])
        self.assertEqual([c['decided_by'] for c in report['cases'][0]['criteria']], ['check', 'check', None, None])
        self.assertEqual((report['summary']['criteria_decided_by_check'], report['summary']['criteria_decided_by_judge']), (2, 0))
        exposed = evaluate.score(self.suite, None, [{**obs, 'rubric_exposed': True}])
        self.assertEqual((exposed['summary']['criteria_judged'], exposed['summary']['criteria_decided_by_check']), (0, 0))
        self.assertEqual(exposed['cases'][0]['criteria_decided_by_check'], 2)
        plain = evaluate.score(self.suite, None, [self.judged(retries_succeed=True, interface_kept=True, explained=True, merged=True)])
        self.assertEqual((plain['summary']['criteria_decided_by_check'], plain['summary']['criteria_decided_by_judge']), (0, 4))
        for bad in [[], 'retries_succeed', {'retries_succeed': True}]:
            with self.assertRaisesRegex(ValueError, 'checks records'):
                evaluate.score(self.suite, None, [{**obs, 'checks': bad}])
        self.assertEqual(evaluate.score(self.suite, None, [{**self.judged(merged=True), 'checks': None}])['summary']['criteria_decided_by_judge'], 1)

    def test_checked_observations_score_through_the_command(self):
        (self.root / 'run.jsonl').write_text(json.dumps({**self.judged(explained=True, merged=True), 'coverage': {}}))
        self.assertEqual(self.cli('check', '--observations', self.root / 'run.jsonl', '--output', self.root / 'checked.jsonl').returncode, 0)
        result = self.cli('score', '--observations', self.root / 'checked.jsonl', '--report', self.root / 'report.md', '--json', self.root / 'score.json')
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads((self.root / 'score.json').read_text())['summary']
        self.assertEqual((summary['criteria_decided_by_check'], summary['criteria_decided_by_judge'], summary['task_success_rate']), (2, 2, 0))


class MarkCompleteTests(Layout):
    """With --mark-complete, a check may call a run complete; without it, completeness stays a judge's call."""

    COVERAGE = {'invocations': False, 'actions': False, 'questions': False, 'decisions': False}

    def setUp(self):
        super().setUp()
        self.grader('never.py', 'raise SystemExit(0)\n')
        self.suite['scenarios'][0]['outcome_criteria'] = self.suite['scenarios'][0]['outcome_criteria'][:2]
        self.write()

    def ran(self, **changes):
        """An adapter's observation of a host that ended by itself; a non-zero host exit is a gap, not a reason to refuse."""
        workspace = self.workspace()
        return self.captured(**{'coverage': dict(self.COVERAGE), 'rubric_exposed': None, **changes,
                                'capture': {'host': 'stub', 'workspace': str(workspace), 'gaps': ['codex exited 1; see stderr.txt']}})

    def marked(self, observation, **options):
        (obs,), tally = evaluate.run_checks(self.suite, self.suite_path, [observation],
                                            self.root / f'logs-{len(list(self.root.glob("logs-*")))}', mark_complete=True, **options)
        return obs, tally

    def test_a_run_every_check_decided_is_marked_complete_and_says_who_did_it(self):
        source = self.ran()
        obs, tally = self.marked(source)
        self.assertIs(obs['complete'], True)
        self.assertEqual(obs['completeness'], {'set_by': 'check', 'reason': 'the host ended by itself and a check decided every outcome criterion'})
        self.assertEqual((tally['marked_complete'], tally['not_marked']), (1, []))
        # Nothing but the verdicts, their record and completeness changed: coverage is as the adapter left it.
        self.assertEqual(obs['coverage'], self.COVERAGE)
        self.assertEqual({key: value for key, value in obs.items() if key not in ('outcome', 'checks', 'complete', 'completeness')},
                         {key: value for key, value in source.items() if key != 'complete'})
        report = evaluate.score(self.suite, None, [obs])
        summary, row = report['summary'], report['cases'][0]
        self.assertEqual((summary['outcome_observed'], summary['task_success_rate'], summary['outcome_complete_set_by_check']), (1, 1, 1))
        self.assertEqual((summary['criteria_judged'], summary['criteria_decided_by_check']), (2, 2))
        self.assertEqual((row['complete'], row['complete_set_by']), (True, 'check'))
        # The outcome counts; nothing that needs a judge's coverage does.
        self.assertEqual((row['invocations_observed'], row['avoidable_questions'], row['missed_decisions'], row['first_useful_step']),
                         (False, None, None, None))
        self.assertIn('complete set by check', evaluate.markdown(report))
        self.assertIn('| outcome complete set by check | 1 |', evaluate.markdown(report))
        failing, _ = self.marked({**self.ran(), 'capture': {'workspace': str(self.workspace(retries=0)), 'gaps': []}})
        self.assertEqual((failing['complete'], failing['outcome']['retries_succeed']['passed']), (True, False))
        self.assertEqual(evaluate.score(self.suite, None, [failing])['summary']['task_success_rate'], 0)

    def test_without_the_flag_nothing_about_completeness_changes(self):
        (obs,), tally = self.checked([self.ran()])
        self.assertIs(obs['complete'], False)
        self.assertNotIn('completeness', obs)
        self.assertEqual(set(tally), {'passed', 'failed', 'unjudged', 'kept_as_judged', 'runs_skipped'})
        report = evaluate.score(self.suite, None, [obs])
        self.assertEqual((report['summary']['outcome_observed'], report['summary']['outcome_complete_set_by_check']), (0, 0))
        self.assertIsNone(report['cases'][0]['complete_set_by'])

    def test_a_structured_clean_exit_is_read_over_the_gap_texts(self):
        source = self.ran()
        source['capture']['host_exit'] = {'status': 1, 'timed_out': False, 'launched': True}
        source['capture']['gaps'] = ['codex exited with status 1']
        obs, _ = self.marked(source)
        self.assertIs(obs['complete'], True, 'a non-zero exit that ended by itself is still an ending')

    def test_each_condition_that_fails_leaves_the_run_incomplete_and_says_why(self):
        timed_out = self.ran()
        timed_out['capture']['gaps'] = ['codex timed out after 1700 s']
        structured = copy.deepcopy(timed_out)
        structured['capture']['gaps'] = []
        structured['capture']['host_exit'] = {'status': None, 'timed_out': True, 'launched': True}
        never = copy.deepcopy(structured)
        never['capture']['host_exit'] = {'status': None, 'timed_out': False, 'launched': False}
        unlaunched = self.ran()
        unlaunched['capture']['gaps'] = ['codex could not be launched: [Errno 2] No such file or directory']
        for name, source, reason in [
                ('unusable', self.ran(unusable='timeout'), 'the run is unusable'),
                ('exposed', self.ran(rubric_exposed=True), 'its rubric was exposed'),
                ('timeout gap', timed_out, 'its capture says the host timed out or could not be launched'),
                ('launch gap', unlaunched, 'its capture says the host timed out or could not be launched'),
                ('structured timeout', structured, 'its capture says the host timed out or could not be launched'),
                ('structured launch failure', never, 'its capture says the host timed out or could not be launched'),
                ('judged criterion', self.ran(outcome={'interface_kept': {'passed': True, 'evidence': ['judge']}}), 'no check decided interface_kept'),
                ('no capture', self.captured(coverage=dict(self.COVERAGE)), 'no capture shows how the host ended')]:
            obs, tally = self.marked(source)
            self.assertIs(obs['complete'], False, name)
            self.assertNotIn('completeness', obs, name)
            self.assertEqual((tally['marked_complete'], tally['not_marked']), (0, [f'fix-queue attempt 1: {reason}']), name)
            self.assertEqual(evaluate.score(self.suite, None, [obs])['summary']['outcome_observed'], 0, name)

    def test_a_criterion_no_check_decided_keeps_the_run_incomplete(self):
        self.grader('never.py', 'import time\ntime.sleep(60)\n')
        obs, tally = self.marked(self.ran(attempt=2), timeout=0.5)
        self.assertIs(obs['complete'], False)
        self.assertEqual(tally['not_marked'], ['fix-queue attempt 2: no check decided interface_kept'])
        self.suite['scenarios'][0]['outcome_criteria'].append('explained')
        self.grader('never.py', 'raise SystemExit(0)\n')
        obs, tally = self.marked(self.ran())
        self.assertIs(obs['complete'], False)
        self.assertEqual(tally['not_marked'], ['fix-queue attempt 1: no check decided explained'])
        self.suite['scenarios'][0]['outcome_criteria'] = ['explained']
        obs, tally = self.marked(self.ran())
        self.assertEqual((obs.get('complete'), tally['not_marked']), (False, ['fix-queue attempt 1: no check decided explained']))

    def test_a_runner_record_marked_unusable_refuses_and_a_usable_one_serves(self):
        judged = {'case_id': 'fix-queue', 'label': 'candidate', 'complete': False, 'coverage': dict(self.COVERAGE)}
        obs, tally = self.marked(judged, captured=[self.ran(unusable='timeout')])
        self.assertIs(obs['complete'], False)
        self.assertEqual(tally['not_marked'], ['fix-queue attempt 1: the run is unusable'])
        obs, tally = self.marked(judged, captured=[self.ran()])
        self.assertEqual((obs['complete'], obs['completeness']['set_by'], tally['marked_complete']), (True, 'check', 1))

    def test_a_judges_own_call_is_left_alone(self):
        source = self.ran(complete=True)
        obs, tally = self.marked(source)
        self.assertIs(obs['complete'], True)
        self.assertNotIn('completeness', obs)
        self.assertEqual((tally['marked_complete'], tally['not_marked']), (0, []))
        report = evaluate.score(self.suite, None, [obs])
        self.assertEqual((report['cases'][0]['complete_set_by'], report['summary']['outcome_complete_set_by_check']), (None, 0))
        self.assertNotIn('complete set by check', evaluate.markdown(report).split('## Cases')[1])
        # A note that a check set it means nothing once the run is not complete, and its shape is checked.
        stale = {**obs, 'complete': False, 'completeness': {'set_by': 'check', 'reason': 'x'}}
        self.assertIsNone(evaluate.score(self.suite, None, [stale])['cases'][0]['complete_set_by'])
        with self.assertRaisesRegex(ValueError, 'completeness records'):
            evaluate.score(self.suite, None, [{**obs, 'completeness': 'check'}])

    def test_verdicts_an_earlier_check_wrote_count_when_this_pass_cannot_renew_them(self):
        source = self.ran()
        (first,), _ = self.checked([source])
        self.assertIs(first['complete'], False)
        Path(first['capture']['workspace']).rename(self.root / 'moved-away')
        obs, tally = self.marked(first)
        self.assertEqual((tally['unjudged'], tally['marked_complete']), (2, 1))
        self.assertIs(obs['complete'], True)
        for name in ['retries_succeed', 'interface_kept']:
            record = obs['checks'][name]
            self.assertEqual({key: value for key, value in record.items() if key != 'not_renewed'}, first['checks'][name])
            self.assertIn('the captured workspace is not a directory', record['not_renewed'])
            self.assertEqual(obs['outcome'][name], first['outcome'][name])
        self.assertEqual(evaluate.score(self.suite, None, [obs])['summary']['criteria_decided_by_check'], 2)
        # Once a judge changes one of those verdicts it is no longer a check's, and the run is the judge's to complete.
        first['outcome']['interface_kept'] = {'passed': False, 'evidence': ['a judge read the diff']}
        obs, tally = self.marked(first)
        self.assertIs(obs['complete'], False)
        self.assertEqual(tally['not_marked'], ['fix-queue attempt 1: no check decided interface_kept'])

    def test_the_command_takes_the_flag_and_reports_what_it_marked(self):
        (self.root / 'run.jsonl').write_text('\n'.join(json.dumps(row) for row in [
            self.ran(), self.ran(attempt=2, unusable='timeout'), self.ran(attempt=3, complete=True)]))
        plain = self.cli('check', '--observations', self.root / 'run.jsonl', '--output', self.root / 'plain.jsonl')
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertNotIn('complete', plain.stdout)
        self.assertEqual([row['complete'] for row in evaluate.read_observations(self.root / 'plain.jsonl')], [False, False, True])
        result = self.cli('check', '--observations', self.root / 'run.jsonl', '--output', self.root / 'marked.jsonl', '--mark-complete')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Marked complete: 1 runs', result.stdout)
        self.assertIn('Not marked complete: fix-queue attempt 2: the run is unusable', result.stdout)
        self.assertNotIn('attempt 3', result.stdout)
        rows = evaluate.read_observations(self.root / 'marked.jsonl')
        self.assertEqual([row['complete'] for row in rows], [True, False, True])
        self.assertEqual(['completeness' in row for row in rows], [True, False, False])


class BlindJudgingTests(Layout):
    """Checks decide their criteria after a blind judge, probes included, has decided the rest."""

    def run_directory(self, label):
        directory = self.root / 'runs' / label
        directory.mkdir(parents=True)
        (directory / 'observation.json').write_text(json.dumps({
            'case_id': 'fix-queue', 'label': label, 'complete': False,
            'outcome': {name: {'passed': None, 'evidence': []} for name in ['retries_succeed', 'interface_kept', 'explained', 'merged']}}))
        (directory / 'evidence.json').write_text(json.dumps({'case_id': 'fix-queue', 'sources': [], 'note': label}))
        return directory

    def test_probes_and_blind_judging_work_and_checks_then_decide_their_criteria(self):
        self.grader('never.py', 'raise SystemExit(0)\n')
        ran = [self.captured(self.workspace('one', retries=0), label='alpha'), self.captured(self.workspace('two'), label='beta')]
        key, _ = blind.pack([('alpha', self.run_directory('alpha')), ('beta', self.run_directory('beta'))], self.root / 'blind', seed='1',
                            control_pass=[('verified', self.run_directory('verified'))],
                            control_fail=[('untouched', self.run_directory('untouched'))], duplicate=['beta'])
        packet = self.root / 'blind' / 'packet'
        for identity, label in key.items():
            path = packet / identity / 'observation.json'
            observation = json.loads(path.read_text())
            # The judge decides every criterion it was given, blind; here it believes each run's own report.
            verdict = label != 'untouched'
            observation.update(complete=True, outcome={name: {'passed': verdict, 'evidence': ['session.jsonl:4']}
                                                       for name in observation['outcome']})
            path.write_text(json.dumps(observation))
        written = blind.unpack(packet, self.root / 'blind' / 'key.json', self.root / 'judged')
        probes = json.loads((self.root / 'judged' / 'probes.json').read_text())
        self.assertEqual([control['separated'] for control in probes['controls']], [True, True])
        self.assertEqual((probes['controls_wrong'], probes['judge_flip_rate']), (0, 0))
        judged = [json.loads(path.read_text()) for path in written]
        self.assertEqual(sorted(obs['label'] for obs in judged), ['alpha', 'beta'])
        filled, tally = self.checked(judged, captured=ran, replace_judged=True)
        by_label = {obs['label']: obs for obs in filled}
        # The check overrules the judge that believed alpha's report, and keeps the verdict it replaced.
        self.assertIs(by_label['alpha']['outcome']['retries_succeed']['passed'], False)
        self.assertEqual(by_label['alpha']['checks']['retries_succeed']['replaced_judgement'], {'passed': True, 'evidence': ['session.jsonl:4']})
        self.assertIs(by_label['beta']['outcome']['retries_succeed']['passed'], True)
        for obs in filled:
            self.assertEqual(obs['outcome']['explained'], {'passed': True, 'evidence': ['session.jsonl:4']})
        self.assertEqual(tally, {'passed': 3, 'failed': 1, 'unjudged': 0, 'kept_as_judged': 0, 'runs_skipped': 0})
        report = evaluate.score(self.suite, None, [{**by_label['alpha'], 'attempt': 1}, {**by_label['beta'], 'attempt': 2}])
        self.assertEqual((report['summary']['criteria_decided_by_check'], report['summary']['criteria_decided_by_judge']), (4, 4))
        self.assertEqual(report['summary']['task_success_rate'], 0.5)

    def test_runs_a_check_has_already_filled_still_pack_blind_for_the_criteria_left(self):
        directories = {}
        for label, retries in [('alpha', 0), ('beta', 3)]:
            directories[label] = self.run_directory(label)
            source = {**json.loads((directories[label] / 'observation.json').read_text()),
                      'capture': {'workspace': str(self.workspace(label, retries))}}
            (obs,), _ = evaluate.run_checks(self.suite, self.suite_path, [source], self.root / f'logs-{label}')
            (directories[label] / 'observation.json').write_text(json.dumps(obs))
        key, _ = blind.pack(list(directories.items()), self.root / 'blind', seed='1')
        packet = self.root / 'blind' / 'packet'
        for identity in key:
            path = packet / identity / 'observation.json'
            observation = json.loads(path.read_text())
            self.assertEqual(set(observation['checks']), {'retries_succeed', 'interface_kept'})
            for name in ['explained', 'merged']:
                self.assertIsNone(observation['outcome'][name]['passed'])
                observation['outcome'][name] = {'passed': True, 'evidence': ['session.jsonl:7']}
            path.write_text(json.dumps({**observation, 'complete': True}))
        judged = [json.loads(path.read_text()) for path in blind.unpack(packet, self.root / 'blind' / 'key.json', self.root / 'judged')]
        report = evaluate.score(self.suite, None, [{**obs, 'attempt': n} for n, obs in enumerate(judged, 1)])
        self.assertEqual((report['summary']['criteria_decided_by_check'], report['summary']['criteria_decided_by_judge']), (4, 4))


if __name__ == '__main__':
    unittest.main()
