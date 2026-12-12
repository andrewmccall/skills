import importlib.util
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[3] / 'skills/engineering/agent-eval'
SUITES = Path(__file__).resolve().parents[1] / 'suites'
CATALOGUE = Path(__file__).resolve().parents[3] / 'skills/engineering/auto-drew/eval/catalogue.json'
spec = importlib.util.spec_from_file_location('trigger_evaluate', SKILL / 'scripts/evaluate.py')
evaluator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluator)
routes = evaluator.load(CATALOGUE)


def case(name):
    return {'id': name, 'category': 'boundary', 'prompt': 'Explain the subsystem.',
            'expected': {'required': ['how'], 'allowed': [], 'forbidden': []},
            'ceremony_budget': 3, 'outcome_criteria': ['explained'], 'human_decisions': []}


def observation(name, complete=True, coverage=False, calls=None):
    return {'case_id': name, 'complete': complete, 'coverage': {'invocations': coverage},
            'invocations': calls if calls is not None else [{'id': 'how', 'skill': 'how'}],
            'outcome': {'explained': {'passed': True, 'evidence': ['explanation.md']}}}


class TriggerCountTests(unittest.TestCase):
    def score(self, observations):
        return evaluator.score({'schema_version': 1, 'scenarios': [case(o['case_id']) for o in observations]}, routes, observations)

    def test_known_use_survives_incomplete_coverage(self):
        report = self.score([observation('partial')])
        self.assertEqual(report['per_skill']['how']['observed_invocations'], 1)
        self.assertEqual(report['per_skill']['how']['assessed_invocations'], 0)
        self.assertIsNone(report['per_skill']['how']['justified'])
        self.assertIsNone(report['per_skill']['how']['missed'])
        self.assertIsNone(report['summary']['routing_pass_rate'])
        self.assertIn('| how | 1+ | 0 | N/A | N/A | N/A | N/A | N/A | N/A |', evaluator.markdown(report))

    def test_interrupted_attempt_still_counts(self):
        report = self.score([observation('interrupted', complete=False, coverage=True)])
        self.assertEqual(report['per_skill']['how']['observed_invocations'], 1)
        self.assertEqual(report['per_skill']['how']['assessed_invocations'], 0)
        self.assertFalse(report['summary']['invocation_inventory_complete'])
        self.assertIsNone(report['per_skill']['how']['precision'])

    def test_known_calls_and_assessed_population_stay_separate(self):
        complete = observation('complete', coverage=True, calls=[{'id': 'first', 'skill': 'how'}, {'id': 'repeat', 'skill': 'how'}])
        report = self.score([complete, observation('partial')])
        self.assertEqual(report['per_skill']['how']['observed_invocations'], 3)
        self.assertEqual(report['per_skill']['how']['assessed_invocations'], 2)
        self.assertEqual(report['per_skill']['how']['justified'], 2)
        self.assertEqual(report['per_skill']['how']['required_hit'], 1)
        self.assertEqual(report['per_skill']['how']['precision'], 1)
        self.assertEqual(report['per_skill']['how']['recall'], 1)
        self.assertIn('| how | 3+ | 2 | 2 | 0 | 1 | 0 | 1.000 | 1.000 |', evaluator.markdown(report))

    def test_empty_partial_inventory_is_not_proof_of_absence(self):
        report = self.score([observation('partial', calls=[])])
        self.assertFalse(report['per_skill']['how']['inventory_complete'])
        self.assertIsNone(report['per_skill']['how']['missed'])
        self.assertIn('| how | 0+ | 0 | N/A | N/A | N/A | N/A | N/A | N/A |', evaluator.markdown(report))

    def test_complete_inventory_records_a_real_missed_trigger(self):
        report = self.score([observation('complete', coverage=True, calls=[])])
        self.assertTrue(report['per_skill']['how']['inventory_complete'])
        self.assertEqual(report['per_skill']['how']['missed'], 1)
        self.assertEqual(report['per_skill']['how']['recall'], 0)

    def test_nested_applications_are_counted_individually(self):
        suite = {'schema_version': 1, 'scenarios': [case('nested')]}
        suite['scenarios'][0]['expected'] = {'required': [], 'allowed': ['architect', 'arena', 'how'], 'forbidden': []}
        obs = observation('nested', calls=[{'id': 'architecture', 'skill': 'architect'}, {'id': 'comparison', 'skill': 'arena', 'parent': 'architecture'}, {'id': 'grounding', 'skill': 'how', 'parent': 'architecture'}])
        report = evaluator.score(suite, routes, [obs])
        for skill in ['architect', 'arena', 'how']:
            self.assertEqual(report['per_skill'][skill]['observed_invocations'], 1)
            self.assertIsNone(report['per_skill'][skill]['precision'])
        self.assertEqual(report['summary']['observed_invocations'], 3)
        self.assertEqual(report['summary']['assessed_invocations'], 0)
        self.assertEqual(report['summary']['distinct_skills_observed'], 3)

    def test_missing_case_keeps_inventory_incomplete(self):
        suite = {'schema_version': 1, 'scenarios': [case('complete'), case('missing')]}
        report = evaluator.score(suite, routes, [observation('complete', coverage=True)])
        self.assertEqual(report['summary']['missing_observations'], ['missing'])
        self.assertFalse(report['summary']['invocation_inventory_complete'])
        self.assertEqual(report['summary']['assessed_invocations'], 1)
        self.assertIn('| how | 1+ | 1 | 1 | 0 | 1 | 0 | 1.000 | 1.000 |', evaluator.markdown(report))

    def test_no_observations_leave_classifications_unknown(self):
        report = evaluator.score({'schema_version': 1, 'scenarios': [case('missing')]}, routes, [])
        self.assertEqual(report['summary']['observed_invocations'], 0)
        self.assertEqual(report['summary']['distinct_skills_observed'], 0)
        self.assertFalse(report['summary']['invocation_inventory_complete'])
        self.assertIn('| how | 0+ | 0 | N/A | N/A | N/A | N/A | N/A | N/A |', evaluator.markdown(report))

    def test_unusable_run_keeps_its_observed_calls_and_assesses_none(self):
        report = self.score([{**observation('broken', coverage=True), 'unusable': 'infra_error'}])
        self.assertEqual(report['per_skill']['how']['observed_invocations'], 1)
        self.assertEqual(report['per_skill']['how']['assessed_invocations'], 0)
        self.assertIsNone(report['per_skill']['how']['required_hit'])
        self.assertIsNone(report['cases'][0]['routing_pass'])
        self.assertEqual((report['summary']['routing_observed'], report['summary']['unusable_runs']), (0, 1))
        self.assertIsNone(report['summary']['routing_pass_rate'])
        self.assertIsNone(report['summary']['task_success_rate'])

    def test_repeated_attempts_each_count_towards_precision_and_recall(self):
        first, second = observation('repeat', coverage=True), {**observation('repeat', coverage=True, calls=[]), 'attempt': 2}
        report = evaluator.score({'schema_version': 1, 'scenarios': [case('repeat')]}, routes, [first, second])
        how = report['per_skill']['how']
        self.assertEqual((how['observed_invocations'], how['assessed_invocations']), (1, 1))
        self.assertEqual((how['required_hit'], how['missed'], how['recall']), (1, 1, 0.5))
        self.assertEqual((report['summary']['routing_observed'], report['summary']['routing_pass_rate']), (2, 0.5))
        self.assertTrue(report['summary']['invocation_inventory_complete'])

    def test_failed_routing_still_has_complete_inventory(self):
        obs = observation('forbidden', coverage=True, calls=[{'id': 'wrong', 'skill': 'grilling'}])
        report = self.score([obs])
        self.assertTrue(report['summary']['invocation_inventory_complete'])
        self.assertEqual(report['summary']['observed_invocations'], 1)
        self.assertEqual(report['summary']['assessed_invocations'], 1)
        self.assertEqual(report['summary']['routing_pass_rate'], 0)
        self.assertIn('| grilling | 1 | 1 | 0 | 1 | 0 | 0 | 0.000 | N/A |', evaluator.markdown(report))


    def test_case_without_routes_counts_uncatalogued_calls_and_assesses_none(self):
        free = {'id': 'free', 'prompt': 'Explain the subsystem.', 'outcome_criteria': ['explained']}
        routed = case('routed')
        calls = [{'id': 'own', 'skill': 'project-deploy-helper'}, {'id': 'how', 'skill': 'how'}]
        suite = {'schema_version': 1, 'scenarios': [free, routed]}
        report = evaluator.score(suite, routes, [observation('free', coverage=True, calls=calls), observation('routed', coverage=True)])
        self.assertEqual(report['per_skill']['project-deploy-helper']['observed_invocations'], 1)
        self.assertEqual(report['per_skill']['how']['observed_invocations'], 2)
        self.assertEqual(report['per_skill']['how']['assessed_invocations'], 1)
        self.assertEqual(report['summary']['routing_observed'], 1)
        self.assertEqual(report['summary']['routing_pass_rate'], 1)
        self.assertTrue(report['summary']['invocation_inventory_complete'])
        self.assertEqual(report['summary']['task_success_rate'], 1)
        with self.assertRaisesRegex(ValueError, 'Unknown skill'):
            evaluator.score(suite, routes, [observation('routed', coverage=True, calls=calls)])
        for broken in [{**free, 'ceremony_budget': 1}, {**free, 'composition': {}}, {**free, 'category': 'vibes'}]:
            with self.assertRaises(ValueError, msg=broken):
                evaluator.validate_suite({'schema_version': 1, 'scenarios': [broken]}, routes)
        with self.assertRaisesRegex(ValueError, 'supply a capability catalogue'):
            evaluator.validate_suite({'schema_version': 1, 'scenarios': [routed]})


if __name__ == '__main__':
    unittest.main(verbosity=2)
