"""A noise floor from a second run of the baseline, a pre-registered decision rule that compare evaluates, and the ledger."""
import copy
import datetime
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCORER = ROOT / 'skills/engineering/agent-eval/scripts/evaluate.py'
spec = importlib.util.spec_from_file_location('decision_evaluate', SCORER)
evaluate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluate)

NAMES = [f'case-{n}' for n in range(10)]
SUITE = {'schema_version': 1, 'scenarios': [{'id': name, 'prompt': f'Do {name}.', 'outcome_criteria': ['done']} for name in NAMES]}
PRINT = 'a' * 64
RULE = {'skill': 'verify-fix', 'surface': 'body', 'held_out': 'all'}
LESSON = {'cue': 'A fix is verified only on a branch', 'lesson': 'Check it where the user saw the defect', 'evidence': ['review.md:41']}
PROPOSAL = {'schema_version': 1, 'decision': 'change', 'reason': 'Recurs in 3 of 7', 'lessons': [LESSON], 'decision_rule': RULE}


def observations(outcomes, wall=None, tokens=None, **times):
    """One run per case, or several where an outcome is a list; costs per case, repeated on each of its runs."""
    rows = []
    for index, (name, outcome) in enumerate(zip(NAMES, outcomes)):
        for attempt, passed in enumerate(outcome if isinstance(outcome, list) else [outcome], 1):
            cost = {**({'wall_minutes': wall[index]} if wall else {}), **({'tokens': tokens[index]} if tokens else {})}
            rows.append({'case_id': name, 'attempt': attempt, 'complete': passed is not None,
                         'outcome': {'done': {'passed': passed, 'evidence': ['check.log']}}, 'cost': cost, **times})
    return rows


def arm(outcomes, wall=None, tokens=None, fingerprint=PRINT, **times):
    report = evaluate.score(SUITE, None, observations(outcomes, wall, tokens, **times))
    if fingerprint:
        report['suite_sha256'] = fingerprint
    return report


HALF = [True] * 5 + [False] * 5
ALL = [True] * 10
FLAT = [10] * 10
JITTER = [10.5, 9.5] * 5  # A/A wall minutes: differences of +-0.5, floor about 0.377


def decide(rule=None, baseline=None, candidate=None, noise=None, **changes):
    return evaluate.decide({**RULE, **(rule or {}), **changes}, baseline, candidate, noise)


class NoiseFloorTests(unittest.TestCase):
    def test_the_floor_is_the_absolute_mean_aa_difference_plus_its_half_width(self):
        before = arm(ALL[:8] + [True, True], [10] * 8 + [10, 10])
        again = arm(ALL, [11, 9, 10, 12, 8, 10, 11, 9, 10, 10])
        floor = evaluate.noise_floor(before, again)
        wall = floor['terms']['wall_minutes']
        # Differences 1, -1, 0, 2, -2, 0, 1, -1, 0, 0: mean 0, sd 1.2472 over 10 cases, t(9) = 2.262.
        self.assertEqual((wall['paired_cases'], wall['runs'], wall['mean_difference']), (10, 20, 0))
        self.assertAlmostEqual(wall['half_width'], 2.262 * (12 / 9) ** 0.5 / 10 ** 0.5, places=4)
        self.assertAlmostEqual(wall['floor'], wall['half_width'])
        self.assertTrue(wall['usable'])
        self.assertIn('over 10 paired cases and 20 runs', wall['reading'])
        shifted = evaluate.noise_floor(before, arm(ALL, [11] * 10))['terms']['wall_minutes']
        # Every case one minute slower: no spread, so the floor is the mean gap itself.
        self.assertEqual((shifted['mean_difference'], shifted['half_width'], shifted['floor']), (1, 0, 1))

    def test_when_no_outcome_moved_the_floor_allows_for_one_case_that_could_have(self):
        floor = evaluate.noise_floor(arm(HALF), arm(HALF))['terms']['task_outcome']
        # As if one of ten cases had moved by a whole pass: mean 0.1, sd 0.3162, t(9) = 2.262.
        self.assertEqual(floor['mean_difference'], 0)
        self.assertAlmostEqual(floor['floor'], 0.1 + 2.262 * 0.1 ** 0.5 / 10 ** 0.5, places=4)
        self.assertIn('as if one case had moved', floor['allowance'])
        moved = evaluate.noise_floor(arm(HALF), arm([False] + HALF[1:]))['terms']['task_outcome']
        self.assertIsNone(moved['allowance'])
        self.assertAlmostEqual(moved['floor'], floor['floor'], places=6)

    def test_time_and_tokens_floors_rest_on_cases_whose_aa_outcome_is_level(self):
        before = arm(ALL, FLAT, [1000] * 10)
        again = arm([False] + ALL[1:], [1] + FLAT[1:], [1000] * 10)
        floor = evaluate.noise_floor(before, again)['terms']
        self.assertEqual((floor['task_outcome']['paired_cases'], floor['wall_minutes']['paired_cases']), (10, 9))
        self.assertEqual((floor['wall_minutes']['floor'], floor['tokens']['floor']), (0, 0))

    def test_a_floor_on_too_few_paired_cases_is_reported_and_not_applied(self):
        before, again = arm(ALL[:5] + [None] * 5, FLAT), arm(ALL, JITTER)
        floor = evaluate.noise_floor(before, again)
        self.assertEqual(floor['minimum_paired_cases'], evaluate.FLOOR_MIN_CASES)
        for term in evaluate.GATES:
            self.assertFalse(floor['terms'][term]['usable'], term)
            self.assertIsNone(floor['terms'][term]['floor'], term)
            self.assertIn('Too thin to use', floor['terms'][term]['reading'])
        self.assertTrue(evaluate.noise_floor(before, again, minimum=5)['terms']['wall_minutes']['usable'])
        text = evaluate.compare(before, arm(ALL, [8] * 10), again)
        self.assertIn('| wall minutes | -2 | N/A | 5 | 10 | floor too thin |', text)

    def test_compare_shows_each_floor_beside_the_candidate_difference(self):
        before, again, after = arm(HALF, FLAT), arm(HALF, JITTER), arm(ALL, [9] * 10)
        text = evaluate.compare(before, after, again)
        self.assertIn('## Noise floor', text)
        self.assertIn('The noise floor follows in its own section.', text)
        self.assertNotIn('No adoption threshold or noise floor is applied.', text)
        self.assertIn('| task outcome | +0.500 | 0.326 | 10 | 20 | higher |', text)
        self.assertIn('| wall minutes | -1 | 0.377 | 10 | 20 | lower |', text)
        self.assertIn('| tokens | N/A | N/A | 0 | 0 | floor too thin |', text)
        self.assertLess(text.index('## Paired differences'), text.index('## Noise floor'))
        within = evaluate.compare(before, arm(HALF, [9.8] * 10), again)
        self.assertIn('| wall minutes | -0.200 | 0.377 | 10 | 20 | within |', within)
        self.assertNotIn('## Noise floor', evaluate.compare(before, after))

    def test_a_noise_baseline_from_another_suite_or_case_set_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'different suites'):
            evaluate.noise_floor(arm(HALF), arm(HALF, fingerprint='b' * 64))
        with self.assertRaisesRegex(ValueError, 'same observed case set'):
            evaluate.noise_floor(arm(HALF), evaluate.restrict(arm(HALF), NAMES[:5]))


class RuleShapeTests(unittest.TestCase):
    def test_a_change_may_carry_a_decision_rule_and_defaults_are_the_owners(self):
        self.assertEqual(evaluate.validate_proposal(PROPOSAL), 1)
        full = evaluate.validate_rule(RULE)
        self.assertEqual({key: full[key] for key in evaluate.RULE_DEFAULTS},
                         {'roles': 'change', 'min_paired_cases': 8, 'noise_baseline_required': True, 'headroom': 0.95,
                          'gates': ['task_outcome', 'wall_minutes', 'tokens']})
        for rule in [{**RULE, 'held_out': ['case-1', 'case-2']}, {**RULE, 'roles': 'external_skill', 'gates': ['task_outcome']},
                     {**RULE, 'gates': ['wall_minutes', 'tokens'], 'headroom': 1, 'min_paired_cases': 2}]:
            evaluate.validate_rule(rule)

    def test_a_malformed_rule_or_a_rule_on_keep_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'no decision rule'):
            evaluate.validate_proposal({'schema_version': 1, 'decision': 'keep', 'reason': 'Did not recur.', 'decision_rule': RULE})
        bad = [{**RULE, 'skill': ''}, {key: value for key, value in RULE.items() if key != 'surface'},
               {key: value for key, value in RULE.items() if key != 'held_out'}, {**RULE, 'held_out': []},
               {**RULE, 'held_out': ['case-1', 'case-1']}, {**RULE, 'held_out': 'some'}, {**RULE, 'roles': 'swap'},
               {**RULE, 'min_paired_cases': 1}, {**RULE, 'min_paired_cases': True}, {**RULE, 'min_paired_cases': 8.5},
               {**RULE, 'noise_baseline_required': 'yes'}, {**RULE, 'headroom': 0}, {**RULE, 'headroom': 1.5},
               {**RULE, 'gates': []}, {**RULE, 'gates': ['tokens', 'task_outcome']}, {**RULE, 'gates': ['tokens', 'tokens']},
               {**RULE, 'gates': ['latency']}, {**RULE, 'threshold': 'better'}, 'adopt if better']
        for rule in bad:
            with self.assertRaises(ValueError, msg=rule):
                evaluate.validate_proposal({**PROPOSAL, 'decision_rule': rule})

    def test_the_proposal_command_names_the_rule(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'proposal.json'
            path.write_text(json.dumps(PROPOSAL))
            result = subprocess.run([sys.executable, str(SCORER), 'proposal', '--file', str(path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('with a decision rule', result.stdout)


class GateTests(unittest.TestCase):
    def test_an_outcome_rise_beyond_its_floor_adopts(self):
        verdict = decide(baseline=arm(HALF), candidate=arm(ALL), noise=arm(HALF))
        self.assertEqual((verdict['verdict'], verdict['action'], verdict['gate']), ('adopt', 'adopt the candidate', 'task_outcome'))
        self.assertAlmostEqual(verdict['terms']['task_outcome']['difference'], 0.5)
        self.assertAlmostEqual(verdict['terms']['task_outcome']['floor'], 0.3262, places=4)
        self.assertEqual(verdict['undecidable'], [])
        self.assertEqual(verdict['regressed_cases'], [])

    def test_an_outcome_rise_inside_its_floor_does_not_adopt(self):
        # Three cases improve: time is read on the seven left level, so the rule's minimum comes down to reach them.
        verdict = decide({'min_paired_cases': 7, 'gates': ['task_outcome', 'wall_minutes']}, arm(HALF, FLAT),
                         arm(HALF[:5] + [True, True, True, False, False], FLAT), arm(HALF, JITTER))
        self.assertEqual(verdict['terms']['task_outcome']['beyond'], 'within')
        self.assertEqual(verdict['terms']['wall_minutes']['paired_cases'], 7)
        self.assertEqual((verdict['verdict'], verdict['gate']), ('keep', 'no gate'))

    def test_a_regressing_case_blocks_adoption_despite_a_mean_gain(self):
        # Six cases improve and one regresses: the mean rises by 0.5, far beyond the floor, and nothing offsets the loss.
        before = arm([True] * 3 + [False] * 6 + [True])
        after = arm([True] * 9 + [False])
        verdict = decide(baseline=before, candidate=after, noise=arm([True] * 3 + [False] * 6 + [True]))
        self.assertGreater(verdict['terms']['task_outcome']['difference'], verdict['terms']['task_outcome']['floor'])
        self.assertEqual((verdict['verdict'], verdict['gate'], verdict['regressed_cases']), ('keep', 'regression', ['case-9']))
        self.assertIn('nothing offsets', verdict['reason'])
        # A regression outside the held-out cases blocks too.
        held = decide({'held_out': NAMES[:9], 'min_paired_cases': 5}, before, after, arm([True] * 3 + [False] * 6 + [True]))
        self.assertEqual((held['verdict'], held['regressed_cases']), ('keep', ['case-9']))
        repeated = decide(baseline=arm([[True, True]] * 10), candidate=arm([[True, True]] * 9 + [[True, False]]),
                          noise=arm([[True, True]] * 10), gates=['wall_minutes'])
        self.assertEqual((repeated['verdict'], repeated['regressed_cases']), ('keep', ['case-9']))

    def test_with_outcome_level_a_wall_time_fall_beyond_its_floor_adopts(self):
        verdict = decide(baseline=arm(HALF, FLAT), candidate=arm(HALF, [9] * 10), noise=arm(HALF, JITTER))
        self.assertEqual((verdict['verdict'], verdict['gate']), ('adopt', 'wall_minutes'))
        self.assertEqual([g['result'] for g in verdict['gates']], ['not met', 'adopt'])
        self.assertEqual(verdict['terms']['wall_minutes']['difference'], -1)
        self.assertAlmostEqual(verdict['terms']['wall_minutes']['floor'], 2.262 * 0.25 ** 0.5 * (10 / 9) ** 0.5 / 10 ** 0.5, places=4)

    def test_with_outcome_and_time_level_a_token_fall_beyond_its_floor_adopts(self):
        tokens = [1000] * 10
        verdict = decide(baseline=arm(HALF, FLAT, tokens), candidate=arm(HALF, [10.2] * 10, [800] * 10),
                         noise=arm(HALF, JITTER, [1010, 990] * 5))
        self.assertEqual((verdict['verdict'], verdict['gate']), ('adopt', 'tokens'))
        self.assertEqual([g['result'] for g in verdict['gates']], ['not met', 'not met', 'adopt'])
        self.assertEqual(verdict['terms']['wall_minutes']['beyond'], 'within')

    def test_slower_beyond_the_floor_keeps_whatever_tokens_save(self):
        verdict = decide(baseline=arm(HALF, FLAT, [1000] * 10), candidate=arm(HALF, [12] * 10, [100] * 10),
                         noise=arm(HALF, JITTER, [1010, 990] * 5))
        self.assertEqual((verdict['verdict'], verdict['gate']), ('keep', 'wall_minutes'))
        self.assertEqual(verdict['terms']['tokens']['beyond'], 'lower')
        self.assertEqual(len(verdict['gates']), 2)
        self.assertIn('no later term can offset it', verdict['gates'][-1]['why'])

    def test_nothing_beyond_any_floor_keeps(self):
        verdict = decide(baseline=arm(HALF, FLAT, [1000] * 10), candidate=arm(HALF, [10.1] * 10, [995] * 10),
                         noise=arm(HALF, JITTER, [1010, 990] * 5))
        self.assertEqual((verdict['verdict'], verdict['action'], verdict['gate']), ('keep', 'keep the current version', 'no gate'))

    def test_headroom_skips_the_outcome_gate_and_goes_to_time_and_tokens(self):
        before, after, again = arm(HALF, FLAT, [1000] * 10), arm(ALL, FLAT, [1000] * 10), arm(HALF, JITTER, [1010, 990] * 5)
        self.assertEqual(decide({'headroom': 0.6}, before, after, again)['verdict'], 'adopt')
        # Five cases improve, so time and tokens are read on the five left level.
        stopped = decide({'headroom': 0.5, 'min_paired_cases': 5}, before, after, again)
        self.assertTrue(stopped['headroom']['reached'])
        self.assertEqual(stopped['headroom']['incumbent_task_success'], 0.5)
        self.assertEqual([g['result'] for g in stopped['gates']], ['skipped', 'not met', 'not met'])
        self.assertIn('headroom', stopped['gates'][0]['why'])
        self.assertEqual((stopped['verdict'], stopped['gate']), ('keep', 'no gate'))
        # At the default level, an incumbent passing every run goes straight to the time gate.
        faster = decide(baseline=arm(ALL, FLAT), candidate=arm(ALL, [9] * 10), noise=arm(ALL, JITTER))
        self.assertEqual([g['result'] for g in faster['gates']], ['skipped', 'adopt'])
        self.assertEqual((faster['verdict'], faster['gate']), ('adopt', 'wall_minutes'))

    def test_for_an_external_skill_the_same_rule_reads_keep_or_remove_the_skill(self):
        rule = {'roles': 'external_skill', 'skill': 'third-party-review', 'surface': 'presence'}
        lift = decide(rule, arm(HALF), arm(ALL), arm(HALF))
        self.assertEqual((lift['verdict'], lift['action'], lift['gate']), ('adopt', 'keep the skill', 'task_outcome'))
        self.assertEqual(lift['roles'], {'name': 'external_skill', 'incumbent': 'the harness without the skill',
                                         'candidate': 'the harness with the skill'})
        flat = decide(rule, arm(HALF, FLAT), arm(HALF, [10.1] * 10), arm(HALF, JITTER), gates=['task_outcome', 'wall_minutes'])
        self.assertEqual((flat['verdict'], flat['action']), ('keep', 'remove the skill'))
        harm = decide(rule, arm(ALL), arm(ALL[:9] + [False]), arm(ALL))
        self.assertEqual((harm['verdict'], harm['action'], harm['gate']), ('keep', 'remove the skill', 'regression'))
        unknown = decide(rule, arm(HALF), arm(ALL))
        self.assertEqual((unknown['verdict'], unknown['action']), ('undecidable', 'no decision'))
        same = decide({'roles': 'change'}, arm(HALF), arm(ALL), arm(HALF))
        self.assertEqual({key: lift[key] for key in ('verdict', 'gate', 'terms', 'gates')},
                         {key: same[key] for key in ('verdict', 'gate', 'terms', 'gates')})

    def test_held_out_cases_alone_decide(self):
        before, after = arm(HALF), arm(ALL[:5] + [True, True, False, False, False])
        verdict = decide({'held_out': NAMES[5:], 'min_paired_cases': 5, 'gates': ['task_outcome']}, before, after, arm(HALF))
        self.assertEqual(verdict['cases']['decided_on'], NAMES[5:])
        self.assertAlmostEqual(verdict['terms']['task_outcome']['difference'], 0.4)
        self.assertEqual(verdict['terms']['task_outcome']['paired_cases'], 5)
        # Five held-out cases give a wider floor than ten: 0.4 is inside it.
        self.assertGreater(verdict['terms']['task_outcome']['floor'], 0.4)
        self.assertEqual(verdict['verdict'], 'keep')

    def test_without_a_required_floor_the_comparisons_own_test_decides(self):
        rule = {'noise_baseline_required': False, 'gates': ['task_outcome']}
        five = decide(rule, arm(HALF), arm(ALL))
        self.assertEqual(five['terms']['task_outcome']['basis'], "the comparison's own test")
        self.assertEqual((five['verdict'], five['terms']['task_outcome']['beyond']), ('keep', 'within'))
        six = decide(rule, arm([True] * 4 + [False] * 6), arm(ALL))
        self.assertEqual((six['verdict'], six['gate']), ('adopt', 'task_outcome'))


class UndecidableTests(unittest.TestCase):
    def assertUndecidable(self, verdict, words):
        self.assertEqual((verdict['verdict'], verdict['action']), ('undecidable', 'no decision'))
        self.assertTrue(any(words in problem for problem in verdict['undecidable']), verdict['undecidable'])
        self.assertIn(words, verdict['reason'])

    def test_what_keeps_the_rule_from_deciding_is_undecidable_never_adopt(self):
        # Every one of these would adopt on its numbers.
        lift = (arm(HALF), arm(ALL), arm(HALF))
        self.assertUndecidable(decide({}, *lift[:2]), 'requires a noise baseline')
        self.assertUndecidable(decide({'min_paired_cases': 11}, *lift), '10 paired cases, fewer than the 11')
        self.assertUndecidable(decide({}, arm(HALF, fingerprint=None), *lift[1:]), 'no suite fingerprint')
        self.assertUndecidable(decide({}, *lift[:2], arm(HALF, fingerprint=None)), 'no suite fingerprint')
        self.assertUndecidable(decide({'held_out': ['case-1', 'case-404']}, *lift), 'missing from the reports: case-404')
        self.assertUndecidable(decide({}, arm(HALF), arm(ALL[:9] + [None]), arm(HALF)), 'without a usable outcome on both sides: case-9')
        thin = decide({}, arm(HALF), arm(ALL), arm(HALF[:5] + [None] * 5))
        self.assertUndecidable(thin, 'its floor is too thin')

    def test_a_cost_gate_that_cannot_be_read_leaves_the_rule_undecided(self):
        verdict = decide(baseline=arm(HALF), candidate=arm(HALF), noise=arm(HALF))
        self.assertEqual((verdict['verdict'], verdict['gate']), ('undecidable', 'wall_minutes'))
        self.assertEqual(verdict['gates'][-1]['result'], 'not evaluable')
        self.assertUndecidable(verdict, 'wall minutes cannot be read: 0 paired cases')
        only = decide({'gates': ['task_outcome']}, arm(HALF), arm(HALF), arm(HALF))
        self.assertEqual((only['verdict'], only['gate']), ('keep', 'no gate'))

    def test_reports_scored_against_different_suites_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'different suites'):
            decide({}, arm(HALF), arm(ALL, fingerprint='b' * 64), arm(HALF))


class ScoreTimesTests(unittest.TestCase):
    def test_rows_carry_when_the_run_started_or_was_captured_and_its_host(self):
        report = evaluate.score(SUITE, None, [
            {'case_id': 'case-0', 'complete': True, 'started_at': '2026-12-15T10:00:00Z'},
            {'case_id': 'case-1', 'complete': True, 'capture': {'host': 'codex', 'host_version': '0.177.1',
                                                                 'started_at': '2026-12-15T11:00:00+01:00'}},
            {'case_id': 'case-2', 'complete': True, 'captured_at': '2026-12-15T12:00:00'},
            {'case_id': 'case-3', 'complete': True}])
        rows = {row['id']: row for row in report['cases']}
        self.assertEqual(rows['case-0']['started_at'], '2026-12-15T10:00:00+00:00')
        self.assertEqual((rows['case-1']['started_at'], rows['case-1']['host']),
                         ('2026-12-15T10:00:00+00:00', {'name': 'codex', 'version': '0.177.1'}))
        self.assertEqual((rows['case-2']['captured_at'], rows['case-2']['started_at']), ('2026-12-15T12:00:00+00:00', None))
        self.assertEqual((rows['case-3']['started_at'], rows['case-3']['captured_at'], rows['case-3']['host']), (None, None, None))
        with self.assertRaisesRegex(ValueError, 'started_at must be an ISO 8601 time'):
            evaluate.score(SUITE, None, [{'case_id': 'case-0', 'started_at': 'yesterday'}])

    def test_score_records_when_the_report_was_made(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'suite.json').write_text(json.dumps(SUITE))
            (root / 'runs.jsonl').write_text(json.dumps({'case_id': 'case-0', 'complete': True}) + '\n')
            before = datetime.datetime.now(datetime.timezone.utc)
            result = subprocess.run([sys.executable, str(SCORER), '--profile', 'none', '--suite', str(root / 'suite.json'), 'score',
                                     '--observations', str(root / 'runs.jsonl'), '--report', str(root / 'r.md'),
                                     '--json', str(root / 'r.json')], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            scored = evaluate.instant(json.loads((root / 'r.json').read_text())['scored_at'], 'scored_at')
            self.assertLessEqual(before, scored)


def at(text):
    return datetime.datetime.fromisoformat(text)


class PreregistrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ledger = self.root / 'store' / 'ledger.jsonl'
        self.proposal = self.root / 'proposal.json'
        self.proposal.write_text(json.dumps(PROPOSAL))

    def tearDown(self):
        self.temp.cleanup()

    def registered(self, when='2026-12-15T09:00:00+00:00'):
        entry = evaluate.register(self.proposal, self.ledger, at(when))
        return entry, evaluate.read_ledger(self.ledger)

    def test_a_proposal_registered_before_every_candidate_run_is_verified(self):
        entry, entries = self.registered()
        self.assertEqual(entry['proposal_sha256'], evaluate.hashlib.sha256(self.proposal.read_bytes()).hexdigest())
        self.assertEqual(entry['decision_rule'], evaluate.validate_rule(RULE))
        found = evaluate.preregistration(entries, entry['proposal_sha256'], arm(ALL, started_at='2026-12-15T10:00:00Z'))
        self.assertEqual((found['status'], found['registered_at'], found['earliest_candidate_time']),
                         ('verified', '2026-12-15T09:00:00+00:00', '2026-12-15T10:00:00+00:00'))
        self.assertIn('start times on 10 of 10 candidate runs', found['basis'])

    def test_a_proposal_registered_after_a_candidate_run_is_refused(self):
        entry, entries = self.registered('2026-12-15T11:00:00+00:00')
        candidate = arm(ALL, started_at='2026-12-15T12:00:00Z')
        candidate['cases'][3]['started_at'] = '2026-12-15T10:59:59+00:00'
        with self.assertRaisesRegex(ValueError, 'not before the candidate ran'):
            evaluate.preregistration(entries, entry['proposal_sha256'], candidate)
        candidate['cases'][3]['started_at'] = '2026-12-15T11:00:00+00:00'
        with self.assertRaisesRegex(ValueError, 'not before the candidate ran'):
            evaluate.preregistration(entries, entry['proposal_sha256'], candidate)
        scored = {**arm(ALL), 'scored_at': '2026-12-15T10:00:00+00:00'}
        with self.assertRaisesRegex(ValueError, 'not before the candidate ran'):
            evaluate.preregistration(entries, entry['proposal_sha256'], scored)

    def test_weaker_times_are_named_and_no_time_is_unverified(self):
        entry, entries = self.registered()
        digest = entry['proposal_sha256']
        captured = evaluate.preregistration(entries, digest, arm(ALL, captured_at='2026-12-15T10:00:00Z'))
        self.assertEqual(captured['status'], 'partly verified')
        self.assertIn('capture times, which follow the run, on 10', captured['basis'])
        scored = evaluate.preregistration(entries, digest, {**arm(ALL), 'scored_at': '2026-12-15T10:00:00+00:00'})
        self.assertEqual(scored['status'], 'partly verified')
        self.assertIn("the candidate report's scoring time, which follows every run, for 10", scored['basis'])
        nothing = evaluate.preregistration(entries, digest, arm(ALL))
        self.assertEqual((nothing['status'], nothing['earliest_candidate_time']), ('unverified', None))
        self.assertIn('no time for 10', nothing['basis'])

    def test_an_unregistered_or_edited_proposal_is_refused(self):
        entry, entries = self.registered()
        with self.assertRaisesRegex(ValueError, 'not registered'):
            evaluate.preregistration(entries, 'f' * 64, arm(ALL))
        self.proposal.write_text(json.dumps({**PROPOSAL, 'decision_rule': {**RULE, 'headroom': 0.5}}))
        with self.assertRaisesRegex(ValueError, 'not registered'):
            evaluate.preregistration(entries, evaluate.hashlib.sha256(self.proposal.read_bytes()).hexdigest(), arm(ALL))

    def test_registration_needs_a_rule_and_happens_once(self):
        self.registered()
        with self.assertRaisesRegex(ValueError, 'already registered'):
            self.registered('2026-12-16T09:00:00+00:00')
        plain = self.root / 'plain.json'
        plain.write_text(json.dumps({key: value for key, value in PROPOSAL.items() if key != 'decision_rule'}))
        with self.assertRaisesRegex(ValueError, 'Only a proposal with a decision_rule'):
            evaluate.register(plain, self.ledger)
        self.assertEqual(len(evaluate.read_ledger(self.ledger)), 1)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ledger = Path(self.temp.name) / 'ledger.jsonl'

    def tearDown(self):
        self.temp.cleanup()

    def test_a_malformed_ledger_is_refused_for_reading_and_appending(self):
        good = json.dumps({'schema_version': 1, 'type': 'registration', 'recorded_at': '2026-12-15T09:00:00+00:00',
                           'proposal_sha256': 'a' * 64, 'skill': 's', 'surface': 'body', 'decision_rule': {}})
        verdict = {'schema_version': 1, 'type': 'verdict', 'recorded_at': '2026-12-15T10:00:00+00:00',
                   'proposal_sha256': 'a' * 64, 'skill': 's', 'surface': 'body', 'verdict': 'keep', 'gate': 'no gate'}
        for text, words in [(good, 'unterminated'), (good + '\n\n', 'not a JSON object'), ('{"schema_version": 1\n', 'not a JSON object'),
                            ('[]\n', 'not a registration or verdict'), (good.replace('registration', 'note') + '\n', 'not a registration'),
                            (good.replace('a' * 64, 'A' * 64) + '\n', 'not a registration'),
                            (good.replace('2026-12-15T09:00:00+00:00', 'soon') + '\n', 'ISO 8601'),
                            (json.dumps(verdict) + '\n' + good + '\n', 'registered nowhere above it')]:
            self.ledger.write_text(text)
            with self.assertRaisesRegex(ValueError, words, msg=text):
                evaluate.read_ledger(self.ledger)
            with self.assertRaisesRegex(ValueError, words, msg=text):
                evaluate.append_ledger(self.ledger, json.loads(good))
            self.assertEqual(self.ledger.read_text(), text)
        self.ledger.write_text(good + '\n' + json.dumps(verdict) + '\n')
        self.assertEqual([entry['type'] for entry in evaluate.read_ledger(self.ledger)], ['registration', 'verdict'])
        self.assertEqual(evaluate.read_ledger(Path(self.temp.name) / 'absent.jsonl'), [])

    def test_an_external_skill_trial_needs_no_lesson_but_a_change_does(self):
        trial = {'schema_version': 1, 'decision': 'change', 'reason': 'Screened: large always-on cost, rarely applied',
                 'decision_rule': {'roles': 'external_skill', 'skill': 'third-party-review', 'surface': 'presence', 'held_out': 'all'}}
        self.assertEqual(evaluate.validate_proposal(trial), 0)
        with self.assertRaisesRegex(ValueError, 'at least one'):
            evaluate.validate_proposal({**trial, 'decision_rule': {**trial['decision_rule'], 'roles': 'change'}})
        with self.assertRaisesRegex(ValueError, 'at least one'):
            evaluate.validate_proposal({k: v for k, v in trial.items() if k != 'decision_rule'})

    def test_the_listing_groups_experiments_by_skill_with_their_verdicts(self):
        entries = [{'type': 'registration', 'recorded_at': 'T1', 'proposal_sha256': 'a' * 64, 'skill': 'verify-fix', 'surface': 'body',
                    'roles': 'change'},
                   {'type': 'registration', 'recorded_at': 'T2', 'proposal_sha256': 'b' * 64, 'skill': 'third-party-review',
                    'surface': 'presence', 'roles': 'external_skill'},
                   {'type': 'verdict', 'recorded_at': 'T3', 'proposal_sha256': 'b' * 64, 'skill': 'third-party-review',
                    'surface': 'presence', 'verdict': 'keep', 'action': 'remove the skill', 'gate': 'no gate', 'skill_version': 'abc123'}]
        text = evaluate.ledger_listing(entries)
        self.assertIn('2 registered proposals, 1 verdicts.', text)
        self.assertLess(text.index('## third-party-review'), text.index('## verify-fix'))
        self.assertIn('- Proposal bbbbbbbbbbbb, presence (external skill), registered T2\n  - T3: keep (remove the skill), gate no gate, version abc123', text)
        self.assertIn('- Proposal aaaaaaaaaaaa, body (change), registered T1\n  - no verdict yet', text)


class CommandTests(unittest.TestCase):
    """The owner's sequence: register, run and score, compare with the proposal, read the ledger."""

    def cli(self, *args, check=True):
        result = subprocess.run([sys.executable, str(SCORER), *map(str, args)], capture_output=True, text=True, cwd=self.root)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def scored(self, name, outcomes, wall, **times):
        (self.root / f'{name}.jsonl').write_text('\n'.join(json.dumps(row) for row in observations(outcomes, wall, **times)) + '\n')
        self.cli('--profile', 'none', '--suite', self.root / 'suite.json', 'score', '--observations', self.root / f'{name}.jsonl',
                 '--report', self.root / f'{name}.md', '--json', self.root / f'{name}.json')
        return self.root / f'{name}.json'

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / 'suite.json').write_text(json.dumps(SUITE))
        self.proposal = self.root / 'proposal.json'
        self.proposal.write_text(json.dumps(PROPOSAL))
        self.ledger = self.root / 'ledger.jsonl'

    def tearDown(self):
        self.temp.cleanup()

    def test_register_compare_and_list(self):
        baseline, noise = self.scored('baseline', HALF, FLAT), self.scored('noise', HALF, JITTER)
        registered = self.cli('register', '--proposal', self.proposal, '--ledger', self.ledger)
        self.assertIn('Registered proposal', registered.stdout)
        later = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=5)).isoformat()
        candidate = self.scored('candidate', HALF, [9] * 10, started_at=later)
        result = self.cli('compare', '--baseline', baseline, '--candidate', candidate, '--noise-baseline', noise,
                          '--proposal', self.proposal, '--ledger', self.ledger, '--skill-version', 'abc123',
                          '--report', self.root / 'comparison.md', '--json', self.root / 'comparison.json')
        self.assertIn('Verdict: adopt (adopt the candidate), gate wall_minutes; pre-registration verified', result.stdout)
        data = json.loads((self.root / 'comparison.json').read_text())
        self.assertEqual(data['decision']['verdict'], 'adopt')
        self.assertEqual(data['decision']['preregistration']['status'], 'verified')
        self.assertEqual(data['noise_floor']['terms']['wall_minutes']['paired_cases'], 10)
        report = (self.root / 'comparison.md').read_text()
        self.assertIn('## Decision', report)
        self.assertIn('- **Verdict: adopt** (adopt the candidate), decided by wall minutes.', report)
        self.assertIn('not a published standard', report)
        entries = [json.loads(line) for line in self.ledger.read_text().splitlines()]
        self.assertEqual([entry['type'] for entry in entries], ['registration', 'verdict'])
        verdict = entries[1]
        self.assertEqual((verdict['skill_version'], verdict['verdict'], verdict['gate'], verdict['skill']),
                         ('abc123', 'adopt', 'wall_minutes', 'verify-fix'))
        self.assertEqual(verdict['proposal_sha256'], entries[0]['proposal_sha256'])
        self.assertEqual(verdict['reports']['candidate']['sha256'], evaluate.hashlib.sha256(candidate.read_bytes()).hexdigest())
        self.assertEqual(verdict['suite_sha256'], json.loads(baseline.read_text())['suite_sha256'])
        first = self.ledger.read_text()
        listing = self.cli('ledger', '--ledger', self.ledger)
        self.assertIn('## verify-fix', listing.stdout)
        self.assertIn(': adopt (adopt the candidate), gate wall_minutes, version abc123', listing.stdout)
        # A second verdict appends; the earlier lines stay as they were.
        self.cli('compare', '--baseline', baseline, '--candidate', candidate, '--proposal', self.proposal, '--ledger', self.ledger,
                 '--report', self.root / 'again.md')
        self.assertTrue(self.ledger.read_text().startswith(first))
        self.assertEqual(json.loads(self.ledger.read_text().splitlines()[2])['verdict'], 'undecidable')

    def test_compare_refuses_a_late_or_unregistered_proposal_and_writes_nothing(self):
        baseline, noise = self.scored('baseline', HALF, FLAT), self.scored('noise', HALF, JITTER)
        candidate = self.scored('candidate', HALF, [9] * 10, started_at='2026-01-01T00:00:00Z')
        command = ['compare', '--baseline', baseline, '--candidate', candidate, '--noise-baseline', noise,
                   '--proposal', self.proposal, '--ledger', self.ledger, '--report', self.root / 'comparison.md']
        unregistered = self.cli(*command, check=False)
        self.assertEqual(unregistered.returncode, 2)
        self.assertIn('not registered', unregistered.stderr)
        self.cli('register', '--proposal', self.proposal, '--ledger', self.ledger)
        late = self.cli(*command, check=False)
        self.assertEqual(late.returncode, 2)
        self.assertIn('not before the candidate ran', late.stderr)
        self.assertFalse((self.root / 'comparison.md').exists())
        self.assertEqual(len(self.ledger.read_text().splitlines()), 1)
        same = self.cli('compare', '--baseline', baseline, '--candidate', candidate, '--noise-baseline', baseline,
                        '--report', self.root / 'comparison.md', check=False)
        self.assertEqual(same.returncode, 2)
        self.assertIn('the baseline report itself', same.stderr)
        plain = self.root / 'plain.json'
        plain.write_text(json.dumps({key: value for key, value in PROPOSAL.items() if key != 'decision_rule'}))
        ruleless = self.cli('compare', '--baseline', baseline, '--candidate', candidate, '--proposal', plain, '--ledger', self.ledger,
                            '--report', self.root / 'comparison.md', check=False)
        self.assertIn('no decision_rule', ruleless.stderr)

    def test_the_ledger_defaults_to_the_profiles_store(self):
        store = self.root / 'store'
        (self.root / 'profile.json').write_text(json.dumps({'schema_version': 1, 'name': 'sample', 'store': str(store)}))
        self.cli('--profile', self.root / 'profile.json', 'register', '--proposal', self.proposal)
        self.assertEqual(len(evaluate.read_ledger(store / 'ledger.jsonl')), 1)
        listing = self.cli('--profile', self.root / 'profile.json', 'ledger')
        self.assertIn('1 registered proposals, 0 verdicts.', listing.stdout)


if __name__ == '__main__':
    unittest.main()
