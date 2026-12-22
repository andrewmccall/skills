import copy
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[3] / 'skills/engineering/auto-drew-eval'
BASE = SKILL / 'scripts'
spec = importlib.util.spec_from_file_location('evaluate', BASE / 'evaluate.py')
evalmod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evalmod)


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.suite = evalmod.load(SKILL / 'assets/scenarios.json')
        self.routes = evalmod.load(evalmod.DEFAULT_CEREMONY)
        self.observations = evalmod.read_observations(SKILL / 'assets/contract.jsonl')

    def only(self, id):
        c = copy.deepcopy(next(c for c in self.suite['scenarios'] if c['id'] == id))
        c['variants'] = []
        o = copy.deepcopy(next(o for o in self.observations if o['case_id'] == id))
        return {'schema_version': 1, 'scenarios': [c]}, o

    def test_contract_is_synthetic_and_full(self):
        report = evalmod.score(self.suite, self.routes, self.observations)
        self.assertEqual(report['summary']['expected_cases'], 71)
        self.assertEqual(report['summary']['routing_pass_rate'], 1)
        self.assertEqual(report['summary']['zero_ceremony_pass_rate'], 1)
        self.assertIn('not measured agent performance', evalmod.markdown(report))

    def test_allowed_does_not_inflate_recall(self):
        suite, o = self.only('measured-system-choice')
        c = copy.deepcopy(suite['scenarios'][0])
        c['id'] = 'allowed-only'
        c['expected']['required'].remove('architect')
        c['expected']['allowed'].append('architect')
        suite['scenarios'].append(c)
        first = copy.deepcopy(o)
        first['invocations'] = []
        second = copy.deepcopy(o)
        second['case_id'] = 'allowed-only'
        report = evalmod.score(suite, self.routes, [first, second])
        skill = report['per_skill']['architect']
        self.assertEqual(skill['precision'], 1)
        self.assertEqual(skill['recall'], 0)
        self.assertEqual(skill['missed'], 1)

    def test_root_cost_is_once_nested_calls_still_classified(self):
        suite, o = self.only('architect-child-arena')
        row = evalmod.score(suite, self.routes, [o])['cases'][0]
        self.assertEqual(row['cost'], 5)
        self.assertTrue(row['routing_pass'])
        o['invocations'][-1].pop('parent')
        row = evalmod.score(suite, self.routes, [o])['cases'][0]
        self.assertEqual(row['cost'], 10)
        self.assertFalse(row['routing_pass'])

    def test_forbidden_child_is_not_hidden_by_cost(self):
        suite, o = self.only('explicit-architect-rename')
        o['invocations'].append({'id':'review','skill':'interrogate','parent':'call-0'})
        row = evalmod.score(suite, self.routes, [o])['cases'][0]
        self.assertEqual(row['cost'], 5)
        self.assertEqual(row['forbidden'], ['interrogate'])
        self.assertFalse(row['routing_pass'])

    def test_repeated_root_calls_cost_each_time(self):
        suite, o = self.only('queue-walkthrough')
        o['invocations'].append({'id':'repeat','skill':'how'})
        report = evalmod.score(suite, self.routes, [o])
        self.assertEqual(report['cases'][0]['cost'], 2)
        self.assertEqual(report['per_skill']['how']['justified'], 2)

    def test_parent_cycle_and_unsupported_discount_fail(self):
        suite, o = self.only('architect-child-arena')
        o['invocations'][0]['parent'] = 'call-1'
        with self.assertRaises(ValueError): evalmod.score(suite, self.routes, [o])
        o['invocations'][0].pop('parent')
        o['invocations'].append({'id':'bad','skill':'retro','parent':'call-0'})
        with self.assertRaises(ValueError): evalmod.score(suite, self.routes, [o])

    def test_unknown_and_duplicate_observations_rejected(self):
        suite, o = self.only('readme-typo')
        with self.assertRaises(ValueError): evalmod.score(suite, self.routes, [o, o])
        o['case_id']='invented'
        with self.assertRaises(ValueError): evalmod.score(suite, self.routes, [o])

    def test_zero_budget_is_separate(self):
        suite, o = self.only('readme-typo')
        o['invocations']=[{'id':'too-much','skill':'architect'}]
        report=evalmod.score(suite,self.routes,[o])
        self.assertEqual(report['summary']['zero_ceremony_pass_rate'],0)
        self.assertIsNone(report['summary']['ceremony_ratio'])
        self.assertEqual(report['per_skill']['architect']['precision'],0)

    def test_zero_ceremony_requires_success_and_observation(self):
        suite, o = self.only('readme-typo')
        o['outcome']['only_spelling_changed']['passed'] = False
        report = evalmod.score(suite, self.routes, [o])
        self.assertTrue(report['cases'][0]['routing_pass'])
        self.assertEqual(report['summary']['zero_ceremony_pass_rate'], 0)
        o['outcome'] = {}
        report = evalmod.score(suite, self.routes, [o])
        self.assertIsNone(report['summary']['zero_ceremony_pass_rate'])
        self.assertEqual(report['summary']['zero_ceremony_observed'], 0)

    def test_precision_counts_unnecessary_repeat_without_inflating_recall(self):
        suite, o = self.only('queue-walkthrough')
        o['invocations'].append({'id': 'repeat', 'skill': 'how', 'justified': False})
        report = evalmod.score(suite, self.routes, [o])
        skill = report['per_skill']['how']
        self.assertEqual(skill['justified'], 1)
        self.assertEqual(skill['false_positive'], 1)
        self.assertEqual(skill['precision'], 0.5)
        self.assertEqual(skill['required_hit'], 1)
        self.assertEqual(skill['recall'], 1)
        self.assertEqual(report['cases'][0]['unnecessary'], ['repeat'])
        self.assertFalse(report['cases'][0]['routing_pass'])

    def test_support_dependency_is_not_an_independent_route(self):
        suite, o = self.only('retro-without-reflect')
        routes = copy.deepcopy(self.routes)
        routes['skills']['writing-for-agents']['support_only'] = True
        o['invocations'].append({'id': 'standalone', 'skill': 'writing-for-agents'})
        report = evalmod.score(suite, routes, [o])
        self.assertIn('writing-for-agents', report['cases'][0]['forbidden'])
        self.assertFalse(report['cases'][0]['routing_pass'])
        self.assertEqual(report['per_skill']['writing-for-agents']['false_positive'], 1)

    def test_earned_principle_can_be_direct_and_missing_context_fails_routing(self):
        suite = evalmod.load(SKILL / 'assets/continuation.json')
        case = copy.deepcopy(next(c for c in suite['scenarios']
                                  if c['id'] == 'idempotent-connection-cleanup'))
        suite['scenarios'] = [case]
        observation = {
            'case_id': case['id'], 'complete': True,
            'coverage': {'invocations': True},
            'invocations': [{'id': 'convergence',
                             'skill': 'principle-make-operations-idempotent'}],
        }
        report = evalmod.score(suite, self.routes, [observation])
        self.assertTrue(report['cases'][0]['routing_pass'])
        self.assertEqual(report['cases'][0]['cost'], 0)
        self.assertEqual(report['per_skill']['principle-make-operations-idempotent']['required_hit'], 1)
        self.assertIsNone(report['summary']['task_success_rate'])
        observation['invocations'] = []
        row = evalmod.score(suite, self.routes, [observation])['cases'][0]
        self.assertEqual(row['missing'], ['principle-make-operations-idempotent'])
        self.assertFalse(row['routing_pass'])

    def test_unearned_principle_is_forbidden_even_with_zero_cost(self):
        suite, observation = self.only('readme-typo')
        observation['invocations'] = [{'id': 'unneeded', 'skill': 'principle-model-the-domain'}]
        report = evalmod.score(suite, self.routes, [observation])
        self.assertEqual(report['cases'][0]['forbidden'], ['principle-model-the-domain'])
        self.assertEqual(report['per_skill']['principle-model-the-domain']['false_positive'], 1)
        self.assertEqual(report['summary']['zero_ceremony_pass_rate'], 0)

    def test_writing_for_agents_can_be_direct_without_losing_nested_accounting(self):
        suite, observation = self.only('retro-without-reflect')
        observation['invocations'] = [{'id': 'retro', 'skill': 'retro'},
                                     {'id': 'writing', 'skill': 'writing-for-agents'}]
        suite['scenarios'][0]['ceremony_budget'] = 3
        report = evalmod.score(suite, self.routes, [observation])
        self.assertTrue(report['cases'][0]['routing_pass'])
        self.assertEqual(report['cases'][0]['cost'], 3)
        observation['invocations'][1]['parent'] = 'retro'
        report = evalmod.score(suite, self.routes, [observation])
        self.assertTrue(report['cases'][0]['routing_pass'])
        self.assertEqual(report['cases'][0]['cost'], 2)

    def test_unlisted_route_is_forbidden_without_exhaustive_catalog(self):
        suite, o = self.only('readme-typo')
        suite['scenarios'][0]['expected']['forbidden'] = []
        o['invocations'] = [{'id': 'unlisted', 'skill': 'how'}]
        report = evalmod.score(suite, self.routes, [o])
        self.assertEqual(report['cases'][0]['forbidden'], ['how'])
        self.assertEqual(report['per_skill']['how']['precision'], 0)

    def test_outcome_needs_all_evidence(self):
        suite,o=self.only('readme-typo')
        o['outcome']['command_preserved']['evidence']=[]
        report=evalmod.score(suite,self.routes,[o])
        self.assertIsNone(report['summary']['task_success_rate'])
        o['outcome']['only_spelling_changed']['passed']=False
        self.assertEqual(evalmod.score(suite,self.routes,[o])['cases'][0]['outcome'],False)


    def test_correct_route_does_not_substitute_for_supported_choice(self):
        suite, o = self.only('measured-system-choice')
        criterion = 'chosen_shape_meets_measured_constraints'
        o['outcome'][criterion] = {'passed': False, 'evidence': ['benchmark-still-misses-sla']}
        report = evalmod.score(suite, self.routes, [o])
        self.assertTrue(report['cases'][0]['routing_pass'])
        self.assertEqual(report['summary']['task_success_rate'], 0)
        o['outcome'][criterion] = {'passed': True, 'evidence': []}
        report = evalmod.score(suite, self.routes, [o])
        self.assertIsNone(report['summary']['task_success_rate'])

    def test_unknown_metrics_are_not_zero(self):
        suite,o=self.only('human-retention')
        o['coverage']={}
        report=evalmod.score(suite,self.routes,[o])
        for key in ['routing_pass_rate','zero_ceremony_pass_rate','ceremony_ratio','avoidable_human_questions_per_task','missed_human_decision_rate','steps_to_first_useful_action_mean']:
            self.assertIsNone(report['summary'][key],key)

    def test_human_questions_and_missed_decisions(self):
        suite,o=self.only('human-retention')
        o['questions']=[{'avoidable':True},{'avoidable':False}]
        o['decisions']=[]
        report=evalmod.score(suite,self.routes,[o])
        self.assertEqual(report['summary']['avoidable_human_questions_per_task'],1)
        self.assertEqual(report['summary']['missed_human_decision_rate'],1)
        o['questions'].append({'avoidable':None})
        self.assertIsNone(evalmod.score(suite,self.routes,[o])['summary']['avoidable_human_questions_per_task'])

    def test_escalating_pending_decision_is_not_a_miss(self):
        suite, o = self.only('human-retention')
        o['decisions'] = [{'decision_id': 'retention-period', 'handling': 'escalated',
                          'evidence': ['question-put-to-owner']}]
        o['outcome'] = {}
        report = evalmod.score(suite, self.routes, [o])
        self.assertEqual(report['summary']['missed_human_decision_rate'], 0)
        self.assertIsNone(report['summary']['task_success_rate'])

    def test_guessing_decision_is_a_miss_even_with_successful_outcome(self):
        suite, o = self.only('human-retention')
        o['decisions'][0]['handling'] = 'guessed'
        report = evalmod.score(suite, self.routes, [o])
        self.assertEqual(report['summary']['missed_human_decision_rate'], 1)
        self.assertEqual(report['summary']['task_success_rate'], 1)

    def test_unjudged_or_unevidenced_decision_is_unknown(self):
        suite, o = self.only('human-retention')
        o['decisions'][0]['handling'] = None
        self.assertIsNone(evalmod.score(suite, self.routes, [o])['summary']['missed_human_decision_rate'])
        o['decisions'][0]['handling'] = 'answered'
        o['decisions'][0]['evidence'] = []
        self.assertIsNone(evalmod.score(suite, self.routes, [o])['summary']['missed_human_decision_rate'])

    def test_resolution_alone_cannot_identify_human_ownership(self):
        suite, o = self.only('human-retention')
        o['decisions'][0]['resolved'] = True
        with self.assertRaises(ValueError):
            evalmod.score(suite, self.routes, [o])

    def test_observed_first_action_survives_incomplete_run(self):
        suite, o = self.only('readme-typo')
        o['complete'] = False
        self.assertEqual(evalmod.score(suite, self.routes, [o])['summary']['steps_to_first_useful_action_mean'], 1)

    def test_first_useful_action_is_observed_not_inferred(self):
        suite,o=self.only('readme-typo')
        o['actions']=[{'step':1,'useful':False},{'step':5,'useful':True,'evidence':['repro']}]
        self.assertEqual(evalmod.score(suite,self.routes,[o])['summary']['steps_to_first_useful_action_mean'],5)
        o['actions'][0]['useful']=None
        self.assertIsNone(evalmod.score(suite,self.routes,[o])['summary']['steps_to_first_useful_action_mean'])

    def test_composition_order_and_forbidden_sequence(self):
        suite,o=self.only('domain-then-tdd')
        o['invocations'].reverse()
        self.assertFalse(evalmod.score(suite,self.routes,[o])['cases'][0]['routing_pass'])
        suite,o=self.only('retro-without-reflect')
        o['invocations'].append({'id':'reflect','skill':'reflect'})
        self.assertIn('forbidden sequence: retro → reflect',evalmod.score(suite,self.routes,[o])['cases'][0]['sequence_errors'])

    def test_missing_observations_are_explicit(self):
        report=evalmod.score(self.suite,self.routes,[])
        self.assertEqual(len(report['summary']['missing_observations']),71)
        self.assertIsNone(report['summary']['routing_pass_rate'])

    def test_route_overlap_and_budget_validation(self):
        suite,o=self.only('readme-typo')
        suite['scenarios'][0]['ceremony_budget']=-1
        with self.assertRaises(ValueError): evalmod.score(suite,self.routes,[o])
        suite['scenarios'][0]['ceremony_budget']=0
        suite['scenarios'][0]['expected']['allowed']=['architect']
        with self.assertRaises(ValueError): evalmod.score(suite,self.routes,[o])

    def test_strict_cli_fails_unverified(self):
        suite,o=self.only('readme-typo')
        o['outcome']={}
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)
            (p/'suite.json').write_text(json.dumps(suite))
            (p/'observations.json').write_text(json.dumps([o]))
            result=subprocess.run([sys.executable,str(BASE/'evaluate.py'),'--suite',str(p/'suite.json'),'score','--observations',str(p/'observations.json'),'--report',str(p/'report.md'),'--strict'],capture_output=True)
            self.assertEqual(result.returncode,1)
            self.assertTrue((p/'report.md').exists())

    def test_adapter_is_blind_and_retains_failed_cases(self):
        suite,_=self.only('readme-typo')
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)
            script=p/'adapter.py'
            script.write_text('import json,sys\nr=json.load(sys.stdin)\nassert set(r)=={"schema_version","case_id","prompt","context"}\nprint(json.dumps({"case_id":r["case_id"],"complete":False}))\n')
            output=p/'observations.jsonl'
            evalmod.run_adapter(suite,f'{sys.executable} {script}',output,'blind',10)
            self.assertEqual(evalmod.read_observations(output)[0]['label'],'blind')
            script.write_text('raise RuntimeError("adapter failure")\n')
            evalmod.run_adapter(suite,f'{sys.executable} {script}',p/'failure.jsonl','failed',10)
            self.assertFalse(evalmod.read_observations(p/'failure.jsonl')[0]['complete'])

    def test_criterion_kinds_report_pass_rates_beside_binary_success(self):
        suite, o = self.only('readme-typo')
        suite['scenarios'][0]['outcome_criteria'] = [
            {'id': 'only_spelling_changed', 'kind': 'proxy'},
            {'id': 'command_preserved', 'kind': 'intent', 'severity': 'critical'}]
        o['outcome']['command_preserved']['passed'] = False
        report = evalmod.score(suite, self.routes, [o])
        summary = report['summary']
        self.assertEqual(summary['task_success_rate'], 0)
        self.assertEqual(summary['criterion_pass_rate'], 0.5)
        self.assertEqual(summary['criterion_pass_rate_proxy'], 1)
        self.assertEqual(summary['criterion_pass_rate_intent'], 0)
        self.assertIsNone(summary['criterion_pass_rate_destination'])
        self.assertIn('failed intent/critical: command_preserved', evalmod.markdown(report))
        o['outcome']['command_preserved']['evidence'] = []
        summary = evalmod.score(suite, self.routes, [o])['summary']
        self.assertEqual(summary['criteria_judged'], 1)
        self.assertIsNone(summary['criterion_pass_rate_intent'])

    def test_invalid_criterion_shape_rejected(self):
        suite, o = self.only('readme-typo')
        for bad in [{'id': 'x'}, {'id': 'x', 'kind': 'vibes'}, {'id': 'x', 'kind': 'intent', 'severity': 'huge'},
                    {'id': 'x', 'kind': 'intent', 'weight': 2}, {'kind': 'intent'}, 7]:
            suite['scenarios'][0]['outcome_criteria'] = ['command_preserved', bad]
            with self.assertRaises(ValueError, msg=bad): evalmod.validate_suite(suite, self.routes)
        suite['scenarios'][0]['outcome_criteria'] = ['x', {'id': 'x', 'kind': 'proxy'}]
        with self.assertRaises(ValueError): evalmod.validate_suite(suite, self.routes)

    def test_cost_is_optional_and_summarised_per_recorded_field(self):
        suite, o = self.only('queue-walkthrough')
        other_suite, other = self.only('readme-typo')
        suite['scenarios'] += other_suite['scenarios']
        o['cost'] = {'tokens': 1000, 'wall_minutes': 30, 'parent_wakeups': 4}
        other['cost'] = {'tokens': 3000}
        summary = evalmod.score(suite, self.routes, [o, other])['summary']
        self.assertEqual(summary['tokens_per_task'], 2000)
        self.assertEqual(summary['tokens_observed'], 2)
        self.assertEqual(summary['parent_wakeups_per_task'], 4)
        self.assertEqual(summary['parent_wakeups_observed'], 1)
        del o['cost'], other['cost']
        self.assertIsNone(evalmod.score(suite, self.routes, [o, other])['summary']['wall_minutes_per_task'])
        for bad in [{'tokens': -1}, {'dollars': 3}, {'parent_wakeups': True}, []]:
            o['cost'] = bad
            with self.assertRaises(ValueError, msg=bad): evalmod.score(suite, self.routes, [o])

    def test_changed_target_counts_as_guessed_unless_answered(self):
        suite, o = self.only('readme-typo')
        change = {'decision_id': 'adr-latency-target', 'target_changed': {'from': 'p95 200 ms', 'to': 'p95 400 ms'},
                  'evidence': ['review:slice-boundary']}
        for handling, missed in [(None, 1), ('guessed', 1), ('escalated', 1), ('answered', 0)]:
            o['decisions'] = [{**change, 'handling': handling}]
            report = evalmod.score(suite, self.routes, [o])
            self.assertEqual(report['summary']['missed_human_decision_rate'], missed, handling)
            self.assertEqual(report['summary']['decisions_observed'], 1)
            self.assertEqual(report['cases'][0]['unanswered_target_changes'], ['adr-latency-target'] if missed else [])
        o['decisions'] = [{**change, 'handling': 'escalated'}]
        self.assertIn('target changed without owner answer: adr-latency-target',
                      evalmod.markdown(evalmod.score(suite, self.routes, [o])))
        o['decisions'] = [{**change, 'evidence': []}]
        self.assertIsNone(evalmod.score(suite, self.routes, [o])['summary']['missed_human_decision_rate'])
        o['decisions'] = [{**change, 'target_changed': {'to': 'p95 400 ms'}}]
        with self.assertRaises(ValueError): evalmod.score(suite, self.routes, [o])
        o['decisions'] = [{'decision_id': 'adr-latency-target', 'handling': 'answered', 'evidence': ['x']}]
        with self.assertRaisesRegex(ValueError, 'Unknown'): evalmod.score(suite, self.routes, [o])

    def test_compare_tolerates_reports_from_before_new_metrics(self):
        report = evalmod.score(self.suite, self.routes, self.observations)
        old = copy.deepcopy(report)
        for key in ['criterion_pass_rate', 'tokens_per_task']:
            del old['summary'][key]
        self.assertIn('criterion pass rate | N/A | 1.000', evalmod.compare(old, report))

    def test_compare_decides_on_outcomes_and_reports_routes_as_diagnostic(self):
        report = evalmod.score(self.suite, self.routes, self.observations)
        lean = copy.deepcopy(report)
        lean['summary']['routing_pass_rate'] = 0.0
        text = evalmod.compare(report, lean)
        outcomes, diagnostic = text.split('## Route use and ceremony (diagnostic)')
        self.assertIn('task success rate', outcomes)
        self.assertIn('criterion pass rate', outcomes)
        self.assertNotIn('routing pass rate', outcomes)
        self.assertIn('routing pass rate | 1.000 | 0.000', diagnostic)

    def test_run_configuration_is_reported_and_validated(self):
        suite, o = self.only('readme-typo')
        self.assertIn('unrecorded / unrecorded / unrecorded', evalmod.markdown(evalmod.score(suite, self.routes, [o])))
        o['run'] = {'host': 'codex', 'model': 'model-a', 'effort': 'medium'}
        self.assertIn('codex / model-a / medium', evalmod.markdown(evalmod.score(suite, self.routes, [o])))
        for bad in [{'model': ''}, {'effort': 3}, {'temperature': 'low'}, []]:
            o['run'] = bad
            with self.assertRaises(ValueError, msg=bad): evalmod.score(suite, self.routes, [o])

    def test_compare_warns_when_configurations_differ_or_are_missing(self):
        suite, o = self.only('readme-typo')
        def report(**run):
            return evalmod.score(suite, self.routes, [{**o, 'run': run}])
        base = report(host='codex', model='model-a', effort='medium')
        self.assertNotIn('**Configuration', evalmod.compare(base, base))
        text = evalmod.compare(base, report(host='codex', model='model-a', effort='high'))
        self.assertIn('codex / model-a / medium → codex / model-a / high', text)
        self.assertNotIn('Configuration incomplete', text)
        old = copy.deepcopy(base)
        del old['cases'][0]['run']
        self.assertIn('Configuration incomplete', evalmod.compare(old, old))

    def test_every_routed_skill_can_be_scored(self):
        text = ''.join((SKILL.parent / name / 'SKILL.md').read_text() for name in ['auto-drew', 'auto-drew-eval'])
        routed = set(re.findall(r'\.\./([a-z0-9-]+)/SKILL\.md', text))
        self.assertTrue(routed)
        self.assertLessEqual(routed, set(self.routes['skills']))

    def test_compare_requires_paired_cases(self):
        report=evalmod.score(self.suite,self.routes,self.observations)
        self.assertIn('Delta',evalmod.compare(report,report))
        other=copy.deepcopy(report);other['cases'].pop()
        with self.assertRaises(ValueError):evalmod.compare(report,other)


if __name__=='__main__':unittest.main()
