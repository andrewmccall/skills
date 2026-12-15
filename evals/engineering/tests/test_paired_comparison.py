"""What a comparison says per case: paired differences in task outcome, wall minutes and tokens, read in that order."""
import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCORER = ROOT / 'skills/engineering/agent-eval/scripts/evaluate.py'
spec = importlib.util.spec_from_file_location('paired_evaluate', SCORER)
evaluate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluate)

NAMES = ['case-a', 'case-b', 'case-c', 'case-d', 'case-e', 'case-f']
SUITE = {'schema_version': 1, 'scenarios': [{'id': name, 'prompt': f'Do {name}.', 'outcome_criteria': ['done']} for name in NAMES]}
SUMMARY_KEYS = {'paired_cases', 'mean_difference', 'median_difference', 'down', 'up', 'level'}


def run(case_id, passed=True, **changes):
    return {'case_id': case_id, 'complete': True, 'outcome': {'done': {'passed': passed, 'evidence': ['check.log']}}, **changes}


def score(observations):
    return evaluate.score(SUITE, None, observations)


def sides(baseline, candidate, field='wall_minutes', names=NAMES):
    """Two reports whose cases record `field` as given, one value per case, every outcome passing."""
    return (score([run(name, cost={field: value}) for name, value in zip(names, baseline)]),
            score([run(name, cost={field: value}) for name, value in zip(names, candidate)]))


class PairingTests(unittest.TestCase):
    def test_a_case_is_one_pair_of_means_over_each_sides_usable_runs(self):
        before = score([run('case-a', cost={'wall_minutes': 10, 'tokens': 1000}),
                        run('case-a', False, attempt=2, cost={'wall_minutes': 20, 'tokens': 3000}),
                        run('case-a', attempt=3, cost={'wall_minutes': 30}),
                        run('case-a', attempt=4, unusable='timeout', cost={'wall_minutes': 500, 'tokens': 9}),
                        run('case-a', attempt=5, rubric_exposed=True, cost={'wall_minutes': 500}),
                        {**run('case-a', attempt=6, cost={'wall_minutes': 500}), 'complete': False},
                        {'case_id': 'case-a', 'attempt': 7, 'complete': True, 'cost': {'wall_minutes': 500}}])
        after = score([run('case-a', cost={'wall_minutes': 12, 'tokens': 1500}), run('case-a', attempt=2, cost={'wall_minutes': 14})])
        data = evaluate.comparison(before, after)
        self.assertEqual(data['cases'], [{
            'id': 'case-a',
            'task_outcome': {'baseline': {'passes': 2, 'runs': 3, 'rate': 2 / 3}, 'candidate': {'passes': 2, 'runs': 2, 'rate': 1.0},
                             'difference': 1 - 2 / 3},
            'wall_minutes': {'baseline': {'mean': 20, 'runs': 3}, 'candidate': {'mean': 13, 'runs': 2}, 'difference': -7},
            'tokens': {'baseline': {'mean': 2000, 'runs': 2}, 'candidate': {'mean': 1500, 'runs': 1}, 'difference': -500}}])
        self.assertEqual(data['cases_compared'], 1)
        # One case is one pair however many runs it has: seven runs against two never become several differences.
        self.assertEqual(data['terms']['wall_minutes']['all_paired_cases']['paired_cases'], 1)
        text = evaluate.compare(before, after)
        self.assertIn('| case-a | 2/3 | 2/2 | +0.333 | 20 | 13 | -7 | 2000 | 1500 | -500 |', text)

    def test_time_and_tokens_get_mean_median_counts_and_a_t_interval(self):
        before, after = sides([10, 10, 10, 10, 10], [8, 9, 7, 8, 8], names=NAMES[:5])
        found = evaluate.comparison(before, after)['terms']['wall_minutes']['where_outcomes_level']
        self.assertEqual((found['paired_cases'], found['mean_difference'], found['median_difference']), (5, -2, -2))
        self.assertEqual((found['down'], found['up'], found['level']), (5, 0, 0))
        # sd 0.7071 over 5 cases, t(4) = 2.776: half-width 0.8778.
        self.assertAlmostEqual(found['interval95'][0], -2.8778, places=3)
        self.assertAlmostEqual(found['interval95'][1], -1.1222, places=3)
        self.assertIs(found['shown'], True)
        self.assertIn('Shown lower', found['reading'])
        self.assertIn('excludes zero', found['reading'])
        text = evaluate.compare(before, after)
        self.assertIn('| wall minutes | outcome level | 5 | -2 | -2.878 to -1.122 | -2 | 5 | 0 | 0 |', text)
        self.assertIn('Student t interval', text)
        before, after = sides([1000] * 5, [1500, 900, 1000, 1200, 1400], field='tokens', names=NAMES[:5])
        tokens = evaluate.comparison(before, after)['terms']['tokens']['all_paired_cases']
        self.assertEqual((tokens['mean_difference'], tokens['median_difference']), (200, 200))
        self.assertEqual((tokens['down'], tokens['up'], tokens['level']), (1, 3, 1))

    def test_a_difference_whose_interval_spans_zero_is_reported_as_not_shown_in_words(self):
        before, after = sides([10, 10, 10, 10, 10], [8, 11, 7, 12, 9], names=NAMES[:5])
        found = evaluate.comparison(before, after)['terms']['wall_minutes']['where_outcomes_level']
        self.assertAlmostEqual(found['mean_difference'], -0.6)
        self.assertLess(found['interval95'][0], 0)
        self.assertGreater(found['interval95'][1], 0)
        self.assertAlmostEqual(found['interval95'][1] - found['interval95'][0], 2 * 2.776 * 4.3 ** 0.5 / 5 ** 0.5, places=3)
        self.assertIs(found['shown'], False)
        text = evaluate.compare(before, after)
        self.assertIn('- Wall minutes, where outcomes are level: Not shown: the 95% interval, -3.174 to +1.974, spans zero.', text)
        self.assertIn('not evidence that there is none', text)

    def test_small_or_flat_samples_show_nothing(self):
        for baseline, candidate, words in [([10], [4], 'one paired case gives no interval'),
                                           ([10, 20], [7, 17], 'leaves no spread'),
                                           ([10, 20, 30], [10, 20, 30], 'No difference: all 3 paired cases were level'),
                                           ([], [], 'no case to pair')]:
            before, after = sides(baseline, candidate, names=NAMES[:len(baseline)]) if baseline else [score([run('case-a')])] * 2
            found = evaluate.comparison(before, after)['terms']['wall_minutes']['where_outcomes_level']
            self.assertIs(found['shown'], False, words)
            self.assertIsNone(found['interval95'], words)
            self.assertIn(words, found['reading'])

    def test_a_case_missing_the_field_on_either_side_is_excluded_and_counted(self):
        before = score([run('case-a', cost={'wall_minutes': 10, 'tokens': 100}), run('case-b', cost={'wall_minutes': 10}),
                        run('case-c', cost={'wall_minutes': 10, 'tokens': 100}), run('case-d')])
        after = score([run('case-a', cost={'wall_minutes': 9, 'tokens': 90}), run('case-b', cost={'wall_minutes': 8, 'tokens': 80}),
                       run('case-c', cost={'wall_minutes': 7}), run('case-d', cost={'tokens': 70})])
        terms = evaluate.comparison(before, after)['terms']
        self.assertEqual((terms['wall_minutes']['excluded_cases'], terms['wall_minutes']['all_paired_cases']['paired_cases']), (1, 3))
        self.assertEqual((terms['tokens']['excluded_cases'], terms['tokens']['all_paired_cases']['paired_cases']), (3, 1))
        text = evaluate.compare(before, after)
        self.assertIn('3 excluded: a side has no usable run that recorded it.', text)
        self.assertIn('| case-b | 1/1 | 1/1 | 0 | 10 | 8 | -2 | N/A | 80 | N/A |', text)

    def test_time_and_tokens_are_read_only_where_the_outcome_is_level(self):
        # case-c fails fast under the candidate: quicker, and not a saving.
        before = score([run(name, cost={'wall_minutes': 10}) for name in NAMES[:4]])
        after = score([run('case-a', cost={'wall_minutes': 11}), run('case-b', cost={'wall_minutes': 12}),
                       run('case-c', False, cost={'wall_minutes': 1}), run('case-d', cost={'wall_minutes': 10})])
        term = evaluate.comparison(before, after)['terms']['wall_minutes']
        self.assertEqual(term['outcome_differs_cases'], 1)
        self.assertEqual((term['where_outcomes_level']['paired_cases'], term['where_outcomes_level']['mean_difference']), (3, 1))
        self.assertEqual((term['all_paired_cases']['paired_cases'], term['all_paired_cases']['mean_difference']), (4, -1.5))
        text = evaluate.compare(before, after)
        self.assertIn('Outcomes decide. Time and tokens are read only where outcomes are level', text)
        self.assertIn('1 set aside: their outcome differs.', text)
        self.assertIn('| wall minutes | all paired | 4 | -1.500 |', text)
        self.assertIn('No adoption threshold or noise floor is applied.', text)

    def test_task_outcome_is_paired_per_case_and_read_by_an_exact_sign_test(self):
        def outcomes(improved, regressed=0, level=0):
            names = NAMES[:improved + regressed + level]
            verdicts = [(False, True)] * improved + [(True, False)] * regressed + [(True, True)] * level
            return (score([run(name, old) for name, (old, _) in zip(names, verdicts)]),
                    score([run(name, new) for name, (_, new) in zip(names, verdicts)]))
        five = evaluate.comparison(*outcomes(5))['terms']['task_outcome']
        self.assertEqual((five['up'], five['down'], five['level'], five['mean_difference'], five['sign_test_p']), (5, 0, 0, 1, 0.0625))
        self.assertIs(five['shown'], False)
        self.assertIn('Not shown: 5 improved and 0 regressed of 5 paired cases; the exact sign test gives p = 0.062, so chance alone', five['reading'])
        six = evaluate.comparison(*outcomes(6))['terms']['task_outcome']
        self.assertEqual((six['sign_test_p'], six['shown']), (0.03125, True))
        self.assertIn('Shown higher', six['reading'])
        mixed = evaluate.comparison(*outcomes(2, 1, 3))['terms']['task_outcome']
        self.assertEqual((mixed['up'], mixed['down'], mixed['level'], mixed['paired_cases']), (2, 1, 3, 6))
        self.assertAlmostEqual(mixed['mean_difference'], 1 / 6)
        self.assertIs(mixed['shown'], False)
        flat = evaluate.comparison(*outcomes(0, 0, 3))['terms']['task_outcome']
        self.assertEqual((flat['sign_test_p'], flat['shown']), (1.0, False))
        self.assertIn('No difference: none of 3 paired cases moved', flat['reading'])
        unjudged = score([{'case_id': 'case-a', 'complete': True}, run('case-b')])
        missing = evaluate.comparison(unjudged, score([run('case-a'), run('case-b')]))['terms']['task_outcome']
        self.assertEqual((missing['excluded_cases'], missing['paired_cases']), (1, 1))
        self.assertIn('1 excluded: no usable outcome on one side or both.', evaluate.compare(unjudged, score([run('case-a'), run('case-b')])))

    def test_the_multipliers_match_reference_values(self):
        for df, value in [(1, 12.706), (4, 2.776), (30, 2.042), (31, 2.0395), (40, 2.0211), (60, 2.0003), (120, 1.9799), (10000, 1.9602)]:
            self.assertAlmostEqual(evaluate.t975(df), value, places=3, msg=df)
        for up, down, p in [(5, 0, 0.0625), (0, 6, 0.03125), (3, 1, 0.625), (8, 1, 0.0390625), (2, 2, 1.0), (0, 0, 1.0)]:
            self.assertAlmostEqual(evaluate.sign_test(up, down), p, msg=(up, down))

    def test_the_paired_section_sits_among_the_outcomes_and_lists_only_cases_with_something_to_show(self):
        before = score([run('case-a', False), run('case-b', cost={'tokens': 100}), run('case-c')])
        after = score([run('case-a'), run('case-b', cost={'tokens': 90}), run('case-c')])
        text = evaluate.compare(before, after)
        moved, paired, flat, routes = (text.index(heading) for heading in [
            '## Cases that moved', '## Paired differences', '## Criteria that did not discriminate', '## Route use and ceremony (diagnostic)'])
        self.assertLess(moved, paired)
        self.assertLess(paired, flat)
        self.assertLess(flat, routes)
        section = text[paired:flat]
        self.assertIn('| case-a | 0/1 | 1/1 | +1 |', section)
        self.assertIn('| case-b | 1/1 | 1/1 | 0 | N/A | N/A | N/A | 100 | 90 | -10 |', section)
        self.assertNotIn('| case-c |', section)
        self.assertIn('1 more with the same outcome on both sides and no recorded time or tokens are not listed.', section)
        self.assertLess(section.index('| task outcome |'), section.index('| wall minutes |'))
        self.assertLess(section.index('| wall minutes |'), section.index('| tokens |'))
        nothing = evaluate.compare(score([run('case-c')]), score([run('case-c')]))
        self.assertIn('No case has an outcome difference or a recorded time or token figure to list.', nothing)


class ComparisonJsonTests(unittest.TestCase):
    def test_the_json_shape_is_stable_and_carries_no_decision(self):
        before, after = sides([10, 10, 10], [9, 8, 10], names=NAMES[:3])
        data = evaluate.comparison(before, after)
        self.assertEqual(set(data), {'schema_version', 'suite_sha256', 'order', 'confidence', 'cases_compared',
                                     'task_success_rate', 'terms', 'cases'})
        self.assertEqual((data['schema_version'], data['order'], data['confidence']), (1, ['task_outcome', 'wall_minutes', 'tokens'], 0.95))
        self.assertEqual(data['task_success_rate'], {'baseline': 1, 'candidate': 1})
        self.assertEqual(set(data['terms']), set(data['order']))
        self.assertEqual(set(data['terms']['task_outcome']), SUMMARY_KEYS | {'excluded_cases', 'sign_test_p', 'shown', 'reading'})
        for field in ['wall_minutes', 'tokens']:
            term = data['terms'][field]
            self.assertEqual(set(term), {'excluded_cases', 'outcome_differs_cases', 'where_outcomes_level', 'all_paired_cases'})
            for population in ['where_outcomes_level', 'all_paired_cases']:
                self.assertEqual(set(term[population]), SUMMARY_KEYS | {'interval95', 'shown', 'reading'})
        for case in data['cases']:
            self.assertEqual(set(case), {'id', 'task_outcome', 'wall_minutes', 'tokens'})
            self.assertEqual(set(case['task_outcome']), {'baseline', 'candidate', 'difference'})
            self.assertEqual(set(case['task_outcome']['baseline']), {'passes', 'runs', 'rate'})
            self.assertEqual(set(case['tokens']['candidate']), {'mean', 'runs'})
        self.assertEqual(json.loads(json.dumps(data)), data)

    def test_compare_writes_the_json_beside_the_report(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'suite.json').write_text(json.dumps(SUITE))
            for name, values in [('baseline', [10, 10, 10]), ('candidate', [9, 8, 10])]:
                (root / f'{name}.jsonl').write_text('\n'.join(
                    json.dumps(run(case, cost={'wall_minutes': value})) for case, value in zip(NAMES, values)))
                scored = subprocess.run([sys.executable, str(SCORER), '--profile', 'none', '--suite', str(root / 'suite.json'), 'score',
                                         '--observations', str(root / f'{name}.jsonl'), '--report', str(root / f'{name}.md'),
                                         '--json', str(root / f'{name}.json')], capture_output=True, text=True)
                self.assertEqual(scored.returncode, 0, scored.stderr)
            command = [sys.executable, str(SCORER), 'compare', '--baseline', str(root / 'baseline.json'),
                       '--candidate', str(root / 'candidate.json'), '--report', str(root / 'comparison.md')]
            plain = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(plain.returncode, 0, plain.stderr)
            self.assertFalse((root / 'out').exists())
            written = subprocess.run([*command, '--json', str(root / 'out' / 'comparison.json')], capture_output=True, text=True)
            self.assertEqual(written.returncode, 0, written.stderr)
            data = json.loads((root / 'out' / 'comparison.json').read_text())
            self.assertEqual(data, evaluate.comparison(json.loads((root / 'baseline.json').read_text()),
                                                       json.loads((root / 'candidate.json').read_text())))
            self.assertEqual(len(data['suite_sha256']), 64)
            self.assertEqual(data['terms']['wall_minutes']['all_paired_cases']['mean_difference'], -1)
            self.assertIn('## Paired differences', (root / 'comparison.md').read_text())

    def test_reports_from_before_these_fields_still_compare(self):
        def old(report):
            report = copy.deepcopy(report)
            report.pop('suite_sha256', None)
            for key in ['criteria_decided_by_check', 'criteria_decided_by_judge', 'tokens_per_task', 'wall_minutes_per_task']:
                del report['summary'][key]
            for row in report['cases']:
                for key in ['run_cost', 'criteria_decided_by_check', 'criteria_decided_by_judge', 'attempt', 'unusable', 'models']:
                    del row[key]
                for item in row['criteria']:
                    del item['decided_by']
            return report
        before = score([run('case-a', False, cost={'wall_minutes': 10}), run('case-b', cost={'wall_minutes': 10})])
        after = score([run('case-a', cost={'wall_minutes': 9}), run('case-b', cost={'wall_minutes': 8})])
        for first, second in [(old(before), after), (before, old(after)), (old(before), old(after))]:
            data = evaluate.comparison(first, second)
            self.assertEqual((data['terms']['task_outcome']['up'], data['terms']['task_outcome']['paired_cases']), (1, 2))
            self.assertEqual(data['terms']['wall_minutes']['excluded_cases'], 2)
            self.assertIsNone(data['suite_sha256'])
            text = evaluate.compare(first, second)
            self.assertIn('| case-a | 0/1 | 1/1 | +1 |', text)
        self.assertIn('| criteria decided by check | N/A | 0 | N/A |', evaluate.compare(old(before), after))
        with self.assertRaisesRegex(ValueError, 'same observed case set'):
            evaluate.comparison(before, score([run('case-a')]))
        with self.assertRaisesRegex(ValueError, 'different suites'):
            evaluate.comparison({**before, 'suite_sha256': 'a' * 64}, {**after, 'suite_sha256': 'b' * 64})


if __name__ == '__main__':
    unittest.main()
