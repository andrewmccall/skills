"""How far a score can be trusted: repeats, unusable runs, intervals, suite fingerprints and what a comparison moved."""
import copy
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCORER = ROOT / 'skills/engineering/agent-eval/scripts/evaluate.py'
SUITES = ROOT / 'evals/engineering/suites'
spec = importlib.util.spec_from_file_location('trust_evaluate', SCORER)
evaluate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluate)

CRITERIA = {'fix-queue': ['retries_succeed', 'merged'], 'add-export': ['export_opens', 'merged'], 'tidy-docs': ['links_resolve']}
SUITE = {'schema_version': 1, 'scenarios': [
    {'id': 'fix-queue', 'prompt': 'Fix the retry bug.', 'outcome_criteria': [{'id': 'retries_succeed', 'kind': 'intent'}, 'merged']},
    {'id': 'add-export', 'prompt': 'Add a CSV export.',
     'outcome_criteria': [{'id': 'export_opens', 'kind': 'intent'}, {'id': 'merged', 'kind': 'proxy'}]},
    {'id': 'tidy-docs', 'prompt': 'Fix the broken links.', 'outcome_criteria': ['links_resolve']}]}
NEW_ROW_KEYS = ('attempt', 'unusable', 'models')
NEW_SUMMARY_KEYS = ('observed_runs', 'unusable_runs', 'task_success_ci95_low', 'task_success_ci95_high')


def run(case_id, passed=True, **changes):
    """A fully judged run; `passed` is one verdict for every criterion or a verdict per criterion."""
    verdicts = passed if isinstance(passed, dict) else dict.fromkeys(CRITERIA[case_id], passed)
    return {'case_id': case_id, 'complete': True,
            'coverage': {'invocations': True, 'questions': True, 'decisions': True, 'actions': True},
            'invocations': [], 'questions': [], 'decisions': [],
            'actions': [{'step': 1, 'useful': True, 'evidence': ['log']}],
            'outcome': {name: {'passed': verdict, 'evidence': ['check.log']} for name, verdict in verdicts.items()}, **changes}


def score(observations, suite=SUITE):
    return evaluate.score(suite, None, observations)


def cli(*args, cwd=None):
    return subprocess.run([sys.executable, str(SCORER), '--profile', 'none', *map(str, args)], capture_output=True, text=True, cwd=cwd)


def old(report):
    """The same report as a scorer from before these fields would have written it."""
    report = copy.deepcopy(report)
    for key in ('suite_sha256', 'profile'):
        report.pop(key, None)
    for key in NEW_SUMMARY_KEYS:
        del report['summary'][key]
    for row in report['cases']:
        for key in NEW_ROW_KEYS:
            del row[key]
    return report


class AttemptTests(unittest.TestCase):
    def test_each_attempt_is_a_row_and_rates_count_runs(self):
        report = score([run('fix-queue'), run('fix-queue', False, attempt=2), run('fix-queue', attempt=3), run('add-export')])
        summary = report['summary']
        self.assertEqual([(r['id'], r['attempt']) for r in report['cases']],
                         [('fix-queue', 1), ('fix-queue', 2), ('fix-queue', 3), ('add-export', 1)])
        self.assertEqual((summary['observed_cases'], summary['observed_runs'], summary['outcome_observed']), (2, 4, 4))
        self.assertEqual(summary['task_success_rate'], 0.75)
        self.assertEqual(summary['missing_observations'], ['tidy-docs'])
        text = evaluate.markdown(report)
        self.assertIn('| fix-queue #2 |', text)
        self.assertIn('| add-export |', text)

    def test_the_same_attempt_twice_or_a_malformed_attempt_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            score([run('fix-queue', attempt=2), run('fix-queue', attempt=2)])
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            score([run('fix-queue'), run('fix-queue', attempt=1)])
        for bad in [0, -1, True, '2', 1.5]:
            with self.assertRaisesRegex(ValueError, 'attempt', msg=bad):
                score([run('fix-queue', attempt=bad)])
        self.assertEqual(score([run('fix-queue', attempt=None, models=None)])['cases'][0]['attempt'], 1)

    def test_without_repeats_the_numbers_are_those_of_one_run_per_case(self):
        suite = evaluate.load(SUITES / 'scenarios.json')
        routes = evaluate.load(ROOT / 'skills/engineering/auto-drew/eval/catalogue.json')
        observations = evaluate.read_observations(SUITES / 'contract.jsonl')
        plain = evaluate.score(suite, routes, observations)
        numbered = evaluate.score(suite, routes, [{**o, 'attempt': 1} for o in observations])
        self.assertEqual(plain, numbered)
        self.assertEqual((plain['summary']['observed_cases'], plain['summary']['observed_runs']), (71, 71))
        self.assertTrue(all(r['attempt'] == 1 for r in plain['cases']))
        self.assertNotIn(' #1 |', evaluate.markdown(plain))

    def test_repeats_of_one_case_do_not_complete_the_inventory(self):
        summary = score([run('fix-queue'), run('fix-queue', attempt=2), run('add-export')])['summary']
        self.assertEqual(summary['missing_observations'], ['tidy-docs'])
        self.assertFalse(summary['invocation_inventory_complete'])
        self.assertEqual((summary['expected_cases'], summary['observed_cases'], summary['observed_runs']), (3, 2, 3))


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.suite = {'schema_version': 1, 'scenarios': SUITE['scenarios'][:1]}

    def adapter(self, body):
        path = self.root / 'adapter.py'
        path.write_text('import json, sys, pathlib, time\nrequest = json.load(sys.stdin)\n' + body)
        return f'{sys.executable} {path}'

    def test_runner_repeats_each_case_and_names_the_attempt_only_when_repeating(self):
        log = self.root / 'requests.jsonl'
        command = self.adapter(f'open({str(log)!r}, "a").write(json.dumps(request) + "\\n")\n'
                               'print(json.dumps({"case_id": request["case_id"], "complete": False, "attempt": 9}))\n')
        evaluate.run_adapter(self.suite, command, self.root / 'three.jsonl', 'candidate', 10, 'suite out of reach', attempts=3)
        observations = evaluate.read_observations(self.root / 'three.jsonl')
        self.assertEqual([o['attempt'] for o in observations], [1, 2, 3])
        requests = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual([r['attempt'] for r in requests], [1, 2, 3])
        self.assertEqual(score(observations, self.suite)['summary']['observed_runs'], 3)
        log.unlink()
        evaluate.run_adapter(self.suite, command, self.root / 'one.jsonl', 'candidate', 10, 'suite out of reach')
        self.assertEqual(set(json.loads(log.read_text())), {'schema_version', 'case_id', 'prompt', 'context'})
        self.assertEqual([o['attempt'] for o in evaluate.read_observations(self.root / 'one.jsonl')], [1])
        for bad in [0, 1.5, True]:
            with self.assertRaisesRegex(ValueError, 'attempts', msg=bad):
                evaluate.run_adapter(self.suite, command, self.root / f'bad-{bad}.jsonl', 'x', 10, 'suite out of reach', attempts=bad)

    def test_attempts_flag_reaches_the_runner(self):
        (self.root / 'suite.json').write_text(json.dumps(self.suite))
        command = self.adapter('print(json.dumps({"case_id": request["case_id"], "complete": False}))\n')
        result = cli('--suite', self.root / 'suite.json', 'run', '--adapter', command, '--label', 'x',
                     '--isolation', 'suite out of reach', '--attempts', '2', '--output', self.root / 'run.jsonl')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([o['attempt'] for o in evaluate.read_observations(self.root / 'run.jsonl')], [1, 2])
        refused = cli('--suite', self.root / 'suite.json', 'run', '--adapter', command, '--label', 'x',
                      '--isolation', 'suite out of reach', '--attempts', '0', '--output', self.root / 'none.jsonl')
        self.assertEqual(refused.returncode, 2)

    def test_runner_marks_its_own_failures_unusable_with_a_reason(self):
        for name, body, timeout, reason in [('crash', 'raise RuntimeError("adapter failure")\n', 10, 'adapter_error'),
                                            ('slow', 'time.sleep(30)\n', 0.5, 'timeout'),
                                            ('garbled', 'print("not an observation")\n', 10, 'adapter_output')]:
            output = self.root / f'{name}.jsonl'
            evaluate.run_adapter(self.suite, self.adapter(body), output, name, timeout, 'suite out of reach')
            observation = evaluate.read_observations(output)[0]
            self.assertEqual(observation['unusable'], reason)
            self.assertIs(observation['complete'], False)
            report = score([observation], self.suite)
            self.assertEqual(report['summary']['unusable_runs'], 1)
            self.assertIn(f'unusable ({reason}): excluded from rates', evaluate.markdown(report))


class UnusableTests(unittest.TestCase):
    def test_an_unusable_run_stays_in_the_report_and_enters_no_rate(self):
        broken = run('fix-queue', False, unusable='infra_error', questions=[{'avoidable': True}], cost={'wall_minutes': 30})
        report = score([broken])
        summary = report['summary']
        for key in ['task_success_rate', 'criterion_pass_rate', 'criterion_pass_rate_intent',
                    'avoidable_human_questions_per_task', 'missed_human_decision_rate']:
            self.assertIsNone(summary[key], key)
        self.assertEqual((summary['unusable_runs'], summary['outcome_observed'], summary['criteria_judged']), (1, 0, 0))
        self.assertEqual((summary['observed_runs'], summary['missing_observations']), (1, ['add-export', 'tidy-docs']))
        self.assertEqual(report['cases'][0]['unusable'], 'infra_error')
        self.assertEqual((summary['wall_minutes_per_task'], summary['steps_to_first_useful_action_mean']), (30, 1))
        self.assertIn('unusable (infra_error): excluded from rates', evaluate.markdown(report))
        mixed = score([broken, run('fix-queue', attempt=2), run('add-export', unusable=None)])['summary']
        self.assertEqual((mixed['task_success_rate'], mixed['outcome_observed'], mixed['unusable_runs']), (1, 2, 1))
        self.assertEqual(mixed['avoidable_human_questions_per_task'], 0)

    def test_the_reason_is_a_non_empty_string(self):
        for bad in ['', '  ', True, 3, ['timeout']]:
            with self.assertRaisesRegex(ValueError, 'unusable', msg=bad):
                score([run('fix-queue', unusable=bad)])

    def test_strict_fails_on_an_unusable_run_even_when_its_criteria_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'suite.json').write_text(json.dumps({'schema_version': 1, 'scenarios': SUITE['scenarios'][:1]}))
            for name, changes, code in [('usable', {}, 0), ('unusable', {'unusable': 'judge_error'}, 1)]:
                (root / f'{name}.json').write_text(json.dumps(run('fix-queue', **changes)))
                result = cli('--suite', root / 'suite.json', 'score', '--observations', root / f'{name}.json',
                             '--report', root / f'{name}.md', '--strict')
                self.assertEqual(result.returncode, code, result.stderr)


class IntervalTests(unittest.TestCase):
    def test_wilson_interval_matches_reference_values(self):
        for passes, total, low, high in [(8, 10, 0.4902, 0.9433), (1, 1, 0.2065, 1.0), (0, 4, 0.0, 0.4899), (50, 100, 0.4038, 0.5962)]:
            found = evaluate.wilson(passes, total)
            self.assertAlmostEqual(found[0], low, places=4, msg=(passes, total))
            self.assertAlmostEqual(found[1], high, places=4, msg=(passes, total))
        self.assertEqual(evaluate.wilson(0, 4)[0], 0)
        self.assertEqual(evaluate.wilson(4, 4)[1], 1)
        self.assertEqual(evaluate.wilson(0, 0), (None, None))

    def test_task_success_carries_its_interval_and_no_outcome_is_not_an_interval(self):
        observations = [run('fix-queue', attempt=n + 1, passed=n < 8) for n in range(10)]
        summary = score(observations)['summary']
        self.assertEqual(summary['task_success_rate'], 0.8)
        self.assertAlmostEqual(summary['task_success_ci95_low'], 0.4902, places=4)
        self.assertAlmostEqual(summary['task_success_ci95_high'], 0.9433, places=4)
        unjudged = score([{'case_id': 'fix-queue', 'complete': True}])
        self.assertIsNone(unjudged['summary']['task_success_ci95_low'])
        self.assertIsNone(unjudged['summary']['task_success_ci95_high'])
        self.assertIn('| task success ci95 low | N/A |', evaluate.markdown(unjudged))


class FingerprintTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'observations.json').write_text(json.dumps([run(name) for name in CRITERIA]))

    def scored(self, name, suite):
        path = self.root / f'{name}-suite.json'
        path.write_text(json.dumps(suite))
        result = cli('--suite', path, 'score', '--observations', self.root / 'observations.json',
                     '--report', self.root / f'{name}.md', '--json', self.root / f'{name}.json')
        self.assertEqual(result.returncode, 0, result.stderr)
        return path, json.loads((self.root / f'{name}.json').read_text())

    def compare(self, baseline, candidate):
        return cli('compare', '--baseline', self.root / baseline, '--candidate', self.root / candidate,
                   '--report', self.root / 'comparison.md')

    def test_score_records_the_suite_it_was_scored_against(self):
        path, report = self.scored('first', SUITE)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(report['suite_sha256'], digest)
        self.assertIn(f'Suite: sha256 {digest[:12]}', (self.root / 'first.md').read_text())
        self.assertIn('Suite: not fingerprinted', evaluate.markdown(score([run('fix-queue')])))

    def test_compare_refuses_reports_scored_against_different_suites(self):
        self.scored('first', SUITE)
        relaxed = copy.deepcopy(SUITE)
        relaxed['scenarios'][0]['prompt'] += ' Keep the interface.'
        self.scored('second', relaxed)
        refused = self.compare('first.json', 'second.json')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('different suites', refused.stderr)
        self.assertIn('rescore', refused.stderr)
        self.assertFalse((self.root / 'comparison.md').exists())
        same = self.compare('first.json', 'first.json')
        self.assertEqual(same.returncode, 0, same.stderr)
        self.assertIn('same fingerprint', (self.root / 'comparison.md').read_text())

    def test_a_report_without_a_fingerprint_is_compared_and_the_gap_is_stated(self):
        _, first = self.scored('first', SUITE)
        relaxed = copy.deepcopy(SUITE)
        relaxed['scenarios'][0]['prompt'] += ' Keep the interface.'
        _, second = self.scored('second', relaxed)
        del second['suite_sha256']
        self.assertIn('candidate recorded no suite fingerprint', evaluate.compare(first, second))
        self.assertIn('baseline recorded no suite fingerprint', evaluate.compare(second, first))
        del first['suite_sha256']
        self.assertIn('neither report recorded a suite fingerprint', evaluate.compare(first, second))
        with self.assertRaisesRegex(ValueError, 'different suites'):
            evaluate.compare({**first, 'suite_sha256': 'a' * 64}, {**second, 'suite_sha256': 'b' * 64})


class ComparisonTests(unittest.TestCase):
    def test_cases_whose_outcome_moved_are_listed_and_counted(self):
        before = score([run('fix-queue', False), run('add-export'), run('tidy-docs')])
        after = score([run('fix-queue'), run('add-export', False), run('tidy-docs')])
        text = evaluate.compare(before, after)
        self.assertIn('| fix-queue | 0/1 | 1/1 | improved |', text)
        self.assertIn('| add-export | 1/1 | 0/1 | regressed |', text)
        self.assertNotIn('| tidy-docs |', text)
        self.assertIn('1 improved, 1 regressed, 0 observed on one side only, 1 unchanged', text)
        outcomes, moved, routes = (text.index(heading) for heading in
                                   ['## Outcomes', '## Cases that moved', '## Route use and ceremony (diagnostic)'])
        self.assertLess(outcomes, moved)
        self.assertLess(moved, routes)
        self.assertIn('No case moved', evaluate.compare(before, before))

    def test_repeats_show_passes_over_usable_runs_per_side(self):
        before = score([run('fix-queue', n == 0, attempt=n + 1) for n in range(3)])
        after = score([run('fix-queue', attempt=1), run('fix-queue', attempt=2), run('fix-queue', attempt=3, unusable='timeout')])
        text = evaluate.compare(before, after)
        self.assertIn('| fix-queue | 1/3 | 2/2 | improved |', text)
        unjudged = score([{'case_id': 'fix-queue', 'complete': True}])
        text = evaluate.compare(before, unjudged)
        self.assertIn('| fix-queue | 1/3 | 0/0 | observed on one side only |', text)
        self.assertIn('0 improved, 0 regressed, 1 observed on one side only, 0 unchanged', text)
        self.assertIn('1 unchanged (1 with no usable outcome on either side)', evaluate.compare(unjudged, unjudged))

    def test_a_baseline_at_the_ceiling_or_floor_has_no_headroom(self):
        perfect, failed = score([run('fix-queue'), run('add-export')]), score([run('fix-queue', False), run('add-export', False)])
        mixed = score([run('fix-queue'), run('add-export', False)])
        ceiling = evaluate.compare(perfect, mixed)
        self.assertIn('No headroom', ceiling)
        self.assertIn('cannot show an improvement', ceiling)
        floor = evaluate.compare(failed, mixed)
        self.assertIn('No headroom', floor)
        self.assertIn('cannot show a regression', floor)
        self.assertNotIn('No headroom', evaluate.compare(mixed, perfect))
        unjudged = score([{'case_id': 'fix-queue', 'complete': True}, {'case_id': 'add-export', 'complete': True}])
        self.assertNotIn('No headroom', evaluate.compare(unjudged, perfect))

    def test_criteria_that_passed_everywhere_are_named_as_not_discriminating(self):
        before = score([run('fix-queue', {'retries_succeed': False, 'merged': True}),
                        run('add-export', {'export_opens': True, 'merged': None}), run('tidy-docs')])
        after = score([run('fix-queue'), run('add-export'), run('tidy-docs')])
        text = evaluate.compare(before, after)
        note = text[text.index('did not discriminate'):text.index('## Route use')]
        self.assertIn('3 of 4 criteria judged on both sides', text)
        self.assertIn('fix-queue: merged', note)
        self.assertIn('add-export: export_opens', note)
        self.assertIn('tidy-docs: links_resolve', note)
        self.assertNotIn('retries_succeed', note)
        self.assertNotIn('add-export: export_opens, merged', note)
        failed = score([run('fix-queue', False), run('add-export', False), run('tidy-docs', False)])
        self.assertIn('No criterion passed in every judged run on both sides', evaluate.compare(failed, failed))

    def test_differences_in_profile_isolation_and_models_are_warned_about(self):
        def report(profile, isolation, models):
            changes = {'isolation': isolation, **({'models': models} if models is not None else {})}
            return {**score([run('fix-queue', **changes)]), 'profile': profile}
        before = report('bundle', 'suite out of reach', ['model-a'])
        same = evaluate.compare(before, copy.deepcopy(before))
        self.assertNotIn('Warning', same)
        self.assertIn('## Comparability', same)
        text = evaluate.compare(before, report('other', 'network open', ['model-b', 'model-a']))
        self.assertIn('Warning: profiles differ: baseline bundle, candidate other', text)
        self.assertIn('Warning: isolation statements differ: baseline suite out of reach; candidate network open', text)
        self.assertIn('Warning: models differ: baseline model-a; candidate model-a, model-b', text)
        one_sided = evaluate.compare(before, report('bundle', 'suite out of reach', None))
        self.assertIn('Warning: the candidate recorded no models', one_sided)
        unrecorded = evaluate.compare(report('bundle', None, None), report('bundle', None, []))
        self.assertIn('neither side recorded its models', unrecorded)
        self.assertIn('Isolation: not stated on either side', unrecorded)
        self.assertNotIn('Warning', unrecorded)
        self.assertLess(text.index('## Comparability'), text.index('## Outcomes'))

    def test_models_are_validated_and_carried_on_rows(self):
        report = score([run('fix-queue', models=['model-a', 'model-b'])])
        self.assertEqual(report['cases'][0]['models'], ['model-a', 'model-b'])
        self.assertIn('Models: model-a, model-b', evaluate.markdown(report))
        self.assertEqual(score([run('fix-queue')])['cases'][0]['models'], [])
        self.assertIn('Models: not recorded', evaluate.markdown(score([run('fix-queue')])))
        for bad in ['model-a', [''], [3], {'name': 'model-a'}]:
            with self.assertRaisesRegex(ValueError, 'models', msg=bad):
                score([run('fix-queue', models=bad)])

    def test_reports_from_an_older_scorer_stay_comparable(self):
        before = score([run('fix-queue', False), run('add-export'), run('tidy-docs')])
        after = score([run('fix-queue'), run('add-export'), run('tidy-docs')])
        for first, second in [(old(before), after), (before, old(after)), (old(before), old(after))]:
            text = evaluate.compare(first, second)
            self.assertIn('| fix-queue | 0/1 | 1/1 | improved |', text)
            self.assertIn('| task success rate | 0.667 | 1.000 | 0.333 |', text)
            self.assertIn('Profile: baseline not recorded, candidate not recorded', text)
            self.assertNotIn('Warning', text)
        self.assertIn('| task success ci95 low | N/A |', evaluate.compare(old(before), after))
        with self.assertRaisesRegex(ValueError, 'same observed case set'):
            evaluate.compare(before, score([run('fix-queue')]))


class RubricLintTests(unittest.TestCase):
    def test_lint_names_classified_cases_without_intent_and_counts_all_without(self):
        suite = copy.deepcopy(SUITE)
        suite['scenarios'].append({'id': 'ship-it', 'prompt': 'Release the build.',
                                   'outcome_criteria': [{'id': 'merged', 'kind': 'proxy'}, {'id': 'live', 'kind': 'destination'}, 'noted']})
        warnings, without = evaluate.lint_rubric(suite)
        self.assertEqual(len(warnings), 1)
        self.assertIn('ship-it', warnings[0])
        self.assertIn('intent', warnings[0])
        self.assertEqual(without, 2)
        self.assertEqual(evaluate.lint_rubric({'schema_version': 1, 'scenarios': SUITE['scenarios'][:2]}), ([], 0))

    def test_validate_warns_without_failing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'suite.json'
            suite = copy.deepcopy(SUITE)
            suite['scenarios'][1]['outcome_criteria'] = [{'id': 'merged', 'kind': 'proxy'}]
            path.write_text(json.dumps(suite))
            result = cli('--suite', path, 'validate')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(result.stderr.splitlines()), 1)
            self.assertIn('add-export', result.stderr)
            self.assertNotIn('tidy-docs', result.stderr)
            self.assertIn('Valid: 3 scenarios', result.stdout)
            self.assertIn('2 of 3 scenarios have no intent criterion', result.stdout)

    def test_frozen_suites_validate_without_a_line_per_unclassified_case(self):
        for name in ['scenarios.json', 'continuation.json']:
            suite = evaluate.load(SUITES / name)
            warnings, without = evaluate.lint_rubric(suite)
            result = subprocess.run([sys.executable, str(SCORER), '--suite', str(SUITES / name), 'validate'], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(result.stderr.splitlines()), len(warnings))
            self.assertLess(len(warnings), without)
            self.assertIn(f"{without} of {len(suite['scenarios'])} scenarios have no intent criterion", result.stdout)


if __name__ == '__main__':
    unittest.main()
