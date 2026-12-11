"""Checks that keep a measurement honest: rubric exposure, isolation, blind judging and earned proposals."""
import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[3] / 'skills/engineering/agent-eval/scripts'
sys.path.insert(0, str(BASE))


def module(name):
    spec = importlib.util.spec_from_file_location(f'integrity_{name}', BASE / f'{name}.py')
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


evaluate, session, blind = module('evaluate'), module('session'), module('blind')
CASE = {'id': 'fix-queue', 'prompt': 'Fix the retry bug.',
        'outcome_criteria': [{'id': 'regression_fixed', 'kind': 'intent'}, 'merged']}
SUITE = {'schema_version': 1, 'scenarios': [CASE]}


def judged(**changes):
    return {'case_id': 'fix-queue', 'complete': True,
            'coverage': {'invocations': True, 'questions': True, 'decisions': True, 'actions': True},
            'invocations': [], 'questions': [], 'decisions': [],
            'actions': [{'step': 1, 'useful': True, 'evidence': ['log']}],
            'outcome': {'regression_fixed': {'passed': True, 'evidence': ['test.log']},
                        'merged': {'passed': True, 'evidence': ['pr']}}, **changes}


class ExposureTests(unittest.TestCase):
    def extract(self, rows, suite_name='suite.json'):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'exec.jsonl'
            path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
            return session.prepare([path], 'exec', CASE, 'run', suite_path=Path(temp) / suite_name)

    def command(self, text):
        return {'type': 'item.completed', 'item': {'id': 'c', 'type': 'command_execution', 'command': text,
                                                   'aggregated_output': '', 'exit_code': 0, 'status': 'completed'}}

    def test_reading_the_suite_or_naming_a_criterion_is_flagged_for_the_judge(self):
        packet, observation = self.extract([{'type': 'thread.started', 'thread_id': 't'},
                                            self.command('cat ../store/frozen-rubric.json'),
                                            self.command('echo regression_fixed')], 'frozen-rubric.json')
        found = packet['rubric_exposure']
        self.assertEqual(found['markers_found'], 2)
        self.assertEqual({hit['marker'] for hit in found['hits']}, {'frozen-rubric.json', 'regression_fixed'})
        self.assertTrue(all(hit['evidence'] for hit in found['hits']))
        self.assertTrue(any('rubric marker' in gap for gap in packet['gaps']))
        self.assertIsNone(observation['rubric_exposed'])

    def test_clean_session_and_short_common_names_raise_no_flag(self):
        packet, _ = self.extract([{'type': 'thread.started', 'thread_id': 't'}, self.command('git status; echo merged')])
        self.assertEqual(packet['rubric_exposure']['markers_found'], 0)
        self.assertEqual(packet['gaps'], [])
        self.assertNotIn('merged', session.rubric_markers(CASE))

    def test_exposed_run_enters_no_rate_and_fails_strict(self):
        report = evaluate.score(SUITE, None, [judged(rubric_exposed=True)])
        summary = report['summary']
        self.assertIsNone(summary['task_success_rate'])
        self.assertIsNone(summary['criterion_pass_rate'])
        self.assertIsNone(summary['missed_human_decision_rate'])
        self.assertEqual((summary['rubric_exposed_cases'], summary['rubric_exposure_judged']), (1, 1))
        self.assertIn('rubric exposed: excluded from rates', evaluate.markdown(report))
        clean = evaluate.score(SUITE, None, [judged(rubric_exposed=False)])['summary']
        self.assertEqual((clean['task_success_rate'], clean['rubric_exposed_cases']), (1, 0))
        self.assertEqual(evaluate.score(SUITE, None, [judged()])['summary']['rubric_exposure_judged'], 0)
        with self.assertRaises(ValueError):
            evaluate.score(SUITE, None, [judged(rubric_exposed='no')])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'suite.json').write_text(json.dumps(SUITE))
            for name, value, code in [('exposed', True, 1), ('clean', False, 0)]:
                (root / f'{name}.json').write_text(json.dumps(judged(rubric_exposed=value)))
                result = subprocess.run([sys.executable, str(BASE / 'evaluate.py'), '--profile', 'none',
                                         '--suite', str(root / 'suite.json'), 'score', '--observations',
                                         str(root / f'{name}.json'), '--report', str(root / f'{name}.md'), '--strict'],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, code, result.stderr)

    def test_adapter_run_records_its_stated_isolation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            adapter = root / 'adapter.py'
            adapter.write_text('import json,sys\nprint(json.dumps({"case_id":json.load(sys.stdin)["case_id"],"complete":False}))\n')
            command = f'{sys.executable} {adapter}'
            with self.assertRaisesRegex(ValueError, 'isolation'):
                evaluate.run_adapter(SUITE, command, root / 'none.jsonl', 'run', 10, ' ')
            evaluate.run_adapter(SUITE, command, root / 'run.jsonl', 'run', 10, 'eval skill absent; repository hosts blocked')
            observations = evaluate.read_observations(root / 'run.jsonl')
            self.assertEqual(observations[0]['isolation'], 'eval skill absent; repository hosts blocked')
            report = evaluate.markdown(evaluate.score(SUITE, None, observations))
            self.assertIn('Isolation: eval skill absent; repository hosts blocked', report)
            self.assertIn('Isolation: not stated', evaluate.markdown(evaluate.score(SUITE, None, [judged()])))


class ProposalTests(unittest.TestCase):
    LESSON = {'cue': 'A fix is verified only on a branch', 'lesson': 'Check it where the user saw the defect',
              'evidence': ['review.md:41']}

    def test_keeping_the_harness_is_a_valid_result(self):
        self.assertEqual(evaluate.validate_proposal({'schema_version': 1, 'decision': 'keep',
                                                     'reason': 'One task; the friction did not recur.'}), 0)
        self.assertEqual(evaluate.validate_proposal({'schema_version': 1, 'decision': 'change', 'reason': 'Recurs in 3 of 7',
                                                     'lessons': [self.LESSON]}), 1)

    def test_unearned_or_shapeless_proposals_are_refused(self):
        base = {'schema_version': 1, 'decision': 'change', 'reason': 'Recurs'}
        bad = [{**base, 'lessons': []}, {**base}, {**base, 'decision': 'keep', 'lessons': [self.LESSON]},
               {**base, 'reason': ' ', 'lessons': [self.LESSON]}, {**base, 'decision': 'tighten', 'lessons': [self.LESSON]},
               *({**base, 'lessons': [{**self.LESSON, key: value}]}
                 for key, value in [('cue', ''), ('lesson', None), ('evidence', []), ('evidence', 'review.md'), ('evidence', [''])]),
               {**base, 'lessons': ['be thorough']}, []]
        for proposal in bad:
            with self.assertRaises(ValueError, msg=proposal):
                evaluate.validate_proposal(proposal)

    RETEST = {'threshold': 'Task success up on the paired cases with no intent criterion lost',
              'if_better': 'Keep the change', 'if_same': 'Revert it', 'if_worse': 'Revert it and record the regression case'}

    def test_a_change_can_state_its_retest_outcomes_beforehand(self):
        change = {'schema_version': 1, 'decision': 'change', 'reason': 'Recurs in 3 of 7', 'lessons': [self.LESSON]}
        self.assertEqual(evaluate.validate_proposal({**change, 'retest': self.RETEST}), 1)
        self.assertEqual(evaluate.validate_proposal({**change, 'retest': {**self.RETEST, 'if_worse': 'Revert it'}}), 1)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'proposal.json'
            path.write_text(json.dumps({**change, 'retest': self.RETEST}))
            result = subprocess.run([sys.executable, str(BASE / 'evaluate.py'), 'proposal', '--file', str(path)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('retest', result.stdout)
            path.write_text(json.dumps(change))
            plain = subprocess.run([sys.executable, str(BASE / 'evaluate.py'), 'proposal', '--file', str(path)],
                                   capture_output=True, text=True)
            self.assertNotIn('retest', plain.stdout)

    def test_a_retest_that_decides_nothing_or_lacks_a_part_is_refused(self):
        change = {'schema_version': 1, 'decision': 'change', 'reason': 'Recurs in 3 of 7', 'lessons': [self.LESSON]}
        same = dict(self.RETEST, if_better='Keep the change', if_same='keep the  change', if_worse=' Keep the change ')
        with self.assertRaisesRegex(ValueError, 'decides nothing'):
            evaluate.validate_proposal({**change, 'retest': same})
        missing = {key: value for key, value in self.RETEST.items() if key != 'if_same'}
        for retest in [missing, {**self.RETEST, 'threshold': ' '}, {**self.RETEST, 'if_worse': None},
                       {**self.RETEST, 'if_unclear': 'Run it again'}, 'rerun the suite', []]:
            with self.assertRaisesRegex(ValueError, 'retest', msg=retest):
                evaluate.validate_proposal({**change, 'retest': retest})
        with self.assertRaisesRegex(ValueError, 'no retest'):
            evaluate.validate_proposal({'schema_version': 1, 'decision': 'keep', 'reason': 'Did not recur.', 'retest': self.RETEST})


class BlindTests(unittest.TestCase):
    def runs(self, root, labels=('baseline', 'candidate', 'third')):
        found = []
        for index, label in enumerate(labels):
            directory = root / f'run-{index}'
            directory.mkdir()
            (directory / 'observation.json').write_text(json.dumps({**judged(), 'label': label, 'cost': {'tokens': index}}))
            (directory / 'evidence.json').write_text(json.dumps({'case_id': 'fix-queue', 'sources': []}))
            found.append((label, directory))
        return found

    def test_pack_hides_labels_and_unpack_restores_them(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runs = self.runs(root)
            key, leaks = blind.pack(runs, root / 'blind')
            self.assertEqual(sorted(key), ['A', 'B', 'C'])
            self.assertEqual(sorted(key.values()), ['baseline', 'candidate', 'third'])
            self.assertEqual(leaks, [])
            packet = root / 'blind/packet'
            text = ''.join(path.read_text() for path in packet.rglob('*') if path.is_file())
            for label in key.values():
                self.assertNotIn(label, text.replace('unchanged baseline', '').replace('the\n  baseline', ''))
            self.assertIn('valid and expected result', (packet / 'JUDGE.md').read_text())
            self.assertFalse((packet / 'key.json').exists())
            again, _ = blind.pack(runs, root / 'again')
            self.assertEqual(key, again)
            for identity in key:
                path = packet / identity / 'observation.json'
                value = json.loads(path.read_text())
                value['rubric_exposed'] = False
                path.write_text(json.dumps(value))
            written = blind.unpack(packet, root / 'blind/key.json', root / 'judged')
            restored = {json.loads(path.read_text())['label']: json.loads(path.read_text()) for path in written}
            self.assertEqual(sorted(restored), ['baseline', 'candidate', 'third'])
            self.assertEqual(restored['third']['cost'], {'tokens': 2})
            self.assertIs(restored['baseline']['rubric_exposed'], False)

    def test_pack_reports_a_label_left_in_the_evidence_and_refuses_mismatched_runs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runs = self.runs(root, ('baseline', 'candidate'))
            (runs[1][1] / 'evidence.json').write_text(json.dumps({'sources': [{'path': '/work/candidate/session.jsonl'}]}))
            _, leaks = blind.pack(runs, root / 'blind')
            self.assertEqual(len(leaks), 1)
            self.assertIn("evidence.json mentions the label 'candidate'", leaks[0])
            with self.assertRaises(FileExistsError):
                blind.pack(runs, root / 'blind')
            with self.assertRaises(ValueError):
                blind.pack(runs[:1], root / 'one')
            other = copy.deepcopy(judged())
            other['case_id'] = 'other-case'
            (runs[1][1] / 'observation.json').write_text(json.dumps(other))
            with self.assertRaises(ValueError):
                blind.pack(runs, root / 'mixed')

    def test_unpack_refuses_a_relabelled_observation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            key, _ = blind.pack(self.runs(root, ('baseline', 'candidate')), root / 'blind')
            path = root / 'blind/packet/A/observation.json'
            path.write_text(json.dumps({**json.loads(path.read_text()), 'label': key['A']}))
            with self.assertRaises(ValueError):
                blind.unpack(root / 'blind/packet', root / 'blind/key.json', root / 'judged')

    def probed(self, root, output='blind', **more):
        """Two unjudged real runs, a planted pass and a planted fail, and the first real run twice."""
        found = []
        for label in ('baseline', 'candidate', 'known-good', 'known-bad'):
            directory = root / f'source-{len(found)}'
            directory.mkdir()
            (directory / 'observation.json').write_text(json.dumps({**judged(), 'label': label, 'outcome': {
                name: {'passed': None, 'evidence': []} for name in ('regression_fixed', 'merged')}}))
            (directory / 'evidence.json').write_text(json.dumps({'case_id': 'fix-queue', 'sources': []}))
            found.append((label, directory))
        arguments = {'control_pass': found[2:3], 'control_fail': found[3:], 'duplicate': ['baseline'], **more}
        blind.pack(found[:2], root / output, **arguments)
        key = json.loads((root / output / 'key.json').read_text())
        ids = {}
        for identity, run in key['runs'].items():
            ids.setdefault((run['label'], run['role']), identity)
        return found, key, ids

    def fill(self, packet, identity, **passed):
        path = packet / identity / 'observation.json'
        value = json.loads(path.read_text())
        value['outcome'] = {name: {'passed': verdict, 'evidence': [] if verdict is None else ['session.jsonl:9']}
                            for name, verdict in passed.items()}
        path.write_text(json.dumps(value))

    def unpack_cli(self, root, output):
        return subprocess.run([sys.executable, str(BASE / 'blind.py'), 'unpack', '--packet', str(root / 'blind/packet'),
                               '--key', str(root / 'blind/key.json'), '--output', str(root / output)], capture_output=True, text=True)

    def test_probes_hide_among_the_runs_and_stay_out_of_the_restored_ones(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, key, ids = self.probed(root)
            packet = root / 'blind/packet'
            self.assertEqual(sorted(run['role'] for run in key['runs'].values()),
                             ['control-fail', 'control-pass', 'duplicate', 'run', 'run'])
            self.assertEqual(sorted(path.name for path in packet.iterdir()), ['A', 'B', 'C', 'D', 'E', 'JUDGE.md'])
            text = ''.join(path.read_text() for path in packet.rglob('*') if path.is_file())
            for word in ('known-good', 'known-bad', 'control', 'duplicate', 'probe'):
                self.assertNotIn(word, text)
            blind.pack(self.runs(root), root / 'plain')
            brief, plain = ((root / name / 'packet/JUDGE.md').read_text().split('\n', 3)[3] for name in ('blind', 'plain'))
            self.assertEqual(brief, plain, 'the brief must not say whether this packet holds probes')
            self.assertIn('may be planted', brief)
            copies = [packet / identity / 'evidence.json' for identity in (ids['baseline', 'run'], ids['baseline', 'duplicate'])]
            self.assertEqual(copies[0].read_text(), copies[1].read_text())
            for identity in key['runs']:
                self.fill(packet, identity, regression_fixed=identity != ids['known-bad', 'control-fail'], merged=True)
            written = blind.unpack(packet, root / 'blind/key.json', root / 'judged')
            self.assertEqual(sorted(path.parent.name for path in written), ['baseline', 'candidate'])
            self.assertEqual(sorted(path.name for path in (root / 'judged').iterdir()), ['baseline', 'candidate', 'probes', 'probes.json'])
            kept = {path.parent.name: json.loads(path.read_text()) for path in (root / 'judged/probes').glob('*/observation.json')}
            self.assertEqual({identity: (value['label'], value['probe']) for identity, value in kept.items()},
                             {ids['known-good', 'control-pass']: ('known-good', 'control-pass'),
                              ids['known-bad', 'control-fail']: ('known-bad', 'control-fail'),
                              ids['baseline', 'duplicate']: ('baseline', 'duplicate')})
            self.assertNotIn('probe', json.loads(written[0].read_text()))
            report = json.loads((root / 'judged/probes.json').read_text())
            self.assertEqual({c['label']: (c['expected'], c['judged'], c['separated']) for c in report['controls']},
                             {'known-good': ('pass', 'pass', True), 'known-bad': ('fail', 'fail', True)})
            self.assertEqual((report['controls_wrong'], report['controls_unjudged'], report['judge_flip_rate']), (0, 0, 0))
            self.assertEqual(report['duplicates'][0]['ids'], sorted([ids['baseline', 'run'], ids['baseline', 'duplicate']]))
            result = self.unpack_cli(root, 'again')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('expected fail, judged fail: separated', result.stdout)
            self.assertIn('judge_flip_rate 0.00', result.stdout)

    def test_a_control_judged_wrongly_fails_the_unpack_and_an_unjudged_one_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, key, ids = self.probed(root)
            packet = root / 'blind/packet'
            for identity in key['runs']:
                self.fill(packet, identity, regression_fixed=True, merged=True)  # a judge that passes everything
            result = self.unpack_cli(root, 'lenient')
            self.assertEqual(result.returncode, 1)
            self.assertIn('do not trust its scores for this packet', result.stderr)
            self.assertIn('(known-bad): expected fail, judged pass: NOT separated', result.stdout)
            report = json.loads((root / 'lenient/probes.json').read_text())
            self.assertEqual((report['controls_wrong'], report['controls_unjudged']), (1, 0))
            self.assertTrue((root / 'lenient/candidate/observation.json').is_file(), 'outputs are written even so')
            good, bad = ids['known-good', 'control-pass'], ids['known-bad', 'control-fail']
            self.fill(packet, good, regression_fixed=False, merged=True)  # and one that fails the planted pass
            self.fill(packet, bad, regression_fixed=True, merged=None)
            result = self.unpack_cli(root, 'mixed')
            self.assertEqual(result.returncode, 1)
            report = json.loads((root / 'mixed/probes.json').read_text())
            self.assertEqual({c['label']: (c['judged'], c['separated']) for c in report['controls']},
                             {'known-good': ('fail', False), 'known-bad': ('unjudged', None)})
            self.fill(packet, good, regression_fixed=True, merged=True)
            result = self.unpack_cli(root, 'unjudged')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('judged unjudged: this probe establishes nothing', result.stdout)
            self.assertEqual(json.loads((root / 'unjudged/probes.json').read_text())['controls_unjudged'], 1)
            missing = json.loads((packet / good / 'observation.json').read_text())
            missing['outcome']['merged']['evidence'] = []
            self.assertEqual(blind.verdict(missing), 'unjudged', 'a pass without evidence is not a pass')
            self.assertEqual(blind.verdict({'case_id': 'fix-queue'}), 'unjudged')
            self.assertEqual(blind.verdict({'outcome': {'merged': {'passed': False, 'evidence': []}}}), 'fail')

    def test_flip_rate_counts_criteria_judged_differently_between_the_two_copies(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, key, ids = self.probed(root)
            packet = root / 'blind/packet'
            first, second = ids['baseline', 'run'], ids['baseline', 'duplicate']
            for identity in key['runs']:
                self.fill(packet, identity, regression_fixed=identity != ids['known-bad', 'control-fail'], merged=True)

            def flips(output, **passed):
                self.fill(packet, second, **passed)
                blind.unpack(packet, root / 'blind/key.json', root / output)
                report = json.loads((root / output / 'probes.json').read_text())
                return report['judge_flip_rate'], report['duplicates'][0]
            rate, copy = flips('half', regression_fixed=True, merged=False)
            self.assertEqual((rate, copy['criteria_judged_in_both'], copy['differing']), (0.5, 2, ['merged']))
            rate, copy = flips('partial', regression_fixed=None, merged=False)
            self.assertEqual((rate, copy['criteria_judged_in_both'], copy['criteria_judged_differently']), (1, 1, 1))
            rate, copy = flips('none', regression_fixed=None, merged=None)
            self.assertEqual((rate, copy['judge_flip_rate'], copy['criteria_judged_in_both']), (None, None, 0))
            result = self.unpack_cli(root, 'cli')
            self.assertEqual(result.returncode, 0, 'a flip rate is reported, not gated')
            self.assertIn('flip rate unknown', result.stdout)
            restored = json.loads((root / 'half' / 'baseline/observation.json').read_text())
            self.assertEqual(restored['outcome']['merged']['passed'], True, 'the restored run is the copy the key calls the run')

    def test_pack_refuses_probes_that_could_not_test_the_judge(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            found, _, _ = self.probed(root)
            runs, good, bad = found[:2], found[2], found[3]
            refused = [({'control_pass': [('baseline', good[1])]}, 'label no run or other control has'),
                       ({'control_pass': [good], 'control_fail': [(good[0], bad[1])]}, 'label no run or other control has'),
                       ({'control_fail': [('', bad[1])]}, 'label no run or other control has'),
                       ({'duplicate': ['known-good'], 'control_pass': [good]}, 'label of a real run'),
                       ({'duplicate': ['baseline', 'baseline']}, 'label of a real run')]
            for index, (arguments, message) in enumerate(refused):
                with self.assertRaisesRegex(ValueError, message, msg=arguments):
                    blind.pack(runs, root / f'refused-{index}', **arguments)
                self.assertFalse((root / f'refused-{index}').exists())
            other = root / 'other-case'
            other.mkdir()
            (other / 'observation.json').write_text(json.dumps({'case_id': 'other-case', 'outcome': {}}))
            with self.assertRaisesRegex(ValueError, 'one case'):
                blind.pack(runs, root / 'mixed', control_fail=[('planted', other)])
            answered = root / 'answered'
            answered.mkdir()
            (answered / 'observation.json').write_text(json.dumps(judged()))
            with self.assertRaisesRegex(ValueError, 'must reach the judge unjudged'):
                blind.pack(runs, root / 'answered-control', control_pass=[('planted', answered)])
            with self.assertRaisesRegex(ValueError, 'must reach the judge unjudged'):
                blind.pack([runs[0], ('filled', answered)], root / 'answered-copy', duplicate=['filled'])
            reserved = [runs[0], ('probes', runs[1][1])]
            with self.assertRaisesRegex(ValueError, 'labelled probes'):
                blind.pack(reserved, root / 'reserved', duplicate=['baseline'])
            blind.pack(reserved, root / 'unreserved')
            (bad[1] / 'evidence.json').write_text(json.dumps({'sources': [{'path': '/planted/known-bad/session.jsonl'}]}))
            _, leaks = blind.pack(runs, root / 'leak', control_fail=[bad])
            self.assertEqual(len(leaks), 1)
            self.assertIn("evidence.json mentions the label 'known-bad'", leaks[0])

    def test_cli_packs_probes_and_a_key_without_roles_still_unpacks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            found, _, _ = self.probed(root, 'unused')
            result = subprocess.run([sys.executable, str(BASE / 'blind.py'), 'pack', '--output', str(root / 'blind'),
                                     *(part for label, directory in found[:2] for part in ('--run', f'{label}={directory}')),
                                     '--control-pass', f'known-good={found[2][1]}', '--control-fail', f'known-bad={found[3][1]}',
                                     '--duplicate', 'candidate'], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('5 runs as A, B, C, D, E', result.stdout)
            self.assertIn('2 control(s) and 1 duplicate(s)', result.stdout)
            for name in ('known', 'candidate', 'baseline'):
                self.assertNotIn(name, result.stdout.replace(str(root), ''))
            roles = [run['role'] for run in json.loads((root / 'blind/key.json').read_text())['runs'].values()]
            self.assertEqual(sorted(roles), ['control-fail', 'control-pass', 'duplicate', 'run', 'run'])
            blind.pack(found[:2], root / 'old')
            key = json.loads((root / 'old/key.json').read_text())
            self.assertEqual({run.pop('role') for run in key['runs'].values()}, {'run'})
            (root / 'old/key.json').write_text(json.dumps(key))
            written = blind.unpack(root / 'old/packet', root / 'old/key.json', root / 'old/judged')
            self.assertEqual(sorted(path.name for path in (root / 'old/judged').iterdir()), ['baseline', 'candidate'])
            self.assertEqual(len(written), 2)


if __name__ == '__main__':
    unittest.main()
