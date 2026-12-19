"""The trace-reading proposer: packets, stand-in proposing agents and collection. No live agent runs here."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[3] / 'skills/engineering/agent-eval/scripts'
sys.path.insert(0, str(BASE))
import adapter  # noqa: E402
import evaluate  # noqa: E402
import intake  # noqa: E402
import propose  # noqa: E402

PROMPTS = {
    'train-a': 'Tabulate the orchard harvest totals by variety and flag any crate that weighs less than its label says.',
    'train-b': 'Reconcile the plum ledger against the packing slips and report each mismatch with its slip number.',
    'held-c': "Summarise the cooperative's frost damage claims for the insurer and attach the photographs in date order.",
    'held-d': 'Merge the two picker rosters into one and remove the duplicate entries without losing their shift notes.',
}
CRITERIA = {
    'train-a': 'Every short crate is flagged with its measured weight printed beside the weight on its label.',
    'train-b': 'Each mismatch names the slip number and the ledger line that disagree with each other.',
    'held-c': 'The claim summary lists every damaged block with the photographs sorted from the oldest to the newest.',
    'held-d': 'The merged roster keeps one entry per picker and carries over every shift note from both rosters.',
}
SKILL_TEXT = ('---\nname: plum-ledger\ndescription: Keep the plum ledger. Use when tabulating or reconciling harvests.\n---\n'
              '# Plum ledger\n\nBegin with the ledger file.\n\nCount crates by variety.\n\nReport totals in a table.\n')
GENERIC = 'Before reporting totals, re-read the source file once and confirm each count against it.\n'


def words(text):
    return propose.words(text)


class Fixture:
    """A suite of two train and two held-out cases, a skill, adapter-like runs of all four and a scored report."""

    def __init__(self, root, split=True):
        self.root = root
        self.store = root / 'store'
        self.skill = root / 'skills' / 'plum-ledger'
        (self.skill / 'references').mkdir(parents=True)
        (self.skill / 'SKILL.md').write_text(SKILL_TEXT)
        (self.skill / 'references/extra.md').write_text('Extra detail.\n')
        scenarios = []
        for case, prompt in PROMPTS.items():
            scenario = {'id': case, 'prompt': prompt, 'status': 'active',
                        'outcome_criteria': [{'id': 'done', 'kind': 'intent', 'description': CRITERIA[case]}]}
            if split:
                scenario['split'] = 'train' if case.startswith('train') else 'held-out'
            scenarios.append(scenario)
        self.suite = root / 'suites/suite.json'
        self.suite.parent.mkdir(parents=True)
        self.suite.write_text(json.dumps({'schema_version': 1, 'scenarios': scenarios}, indent=2))
        self.runs = self.store / 'proj/runs/incumbent'
        observations = []
        for case, prompt in PROMPTS.items():
            run = self.runs / hashlib.sha256(case.encode()).hexdigest()[:12]
            run.mkdir(parents=True)
            observation = {'case_id': case, 'complete': False, 'coverage': {}, 'provenance': f'adapter:claude-code:{run}',
                           'cost': {'wall_minutes': 1.5, 'tokens': 900},
                           'capture': {'host': 'claude-code', 'workspace': str(run / 'workspace'), 'session': str(run / 'session.jsonl')}}
            (run / 'observation.json').write_text(json.dumps(observation))
            (run / 'session.jsonl').write_text(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': prompt}}) + '\n'
                                               + json.dumps({'type': 'assistant', 'message': {'content': 'Done, I think.'}}) + '\n')
            (run / 'stdout.txt').write_text('{}\n')
            (run / 'workspace').mkdir()
            (run / 'workspace/result.txt').write_text(prompt)
            (run / 'home').mkdir()
            (run / 'home/account.json').write_text('{"account": "private"}')
            observations.append({**observation, 'complete': True, 'label': 'incumbent',
                                 'outcome': {'done': {'passed': case != 'train-a', 'evidence': 'session.jsonl:2'}}})
        self.observations = self.store / 'proj/judged.jsonl'
        self.observations.write_text(''.join(json.dumps(o) + '\n' for o in observations))
        report = evaluate.score(json.loads(self.suite.read_text()), None, observations)
        report['suite_sha256'] = hashlib.sha256(self.suite.read_bytes()).hexdigest()
        self.report = self.store / 'proj/score.json'
        self.report.write_text(json.dumps(report))

    def pack(self, **options):
        options = {'reports': [self.report], 'runs': [self.runs], 'observations': [self.observations], 'project': self.root, **options}
        return propose.pack(self.suite, self.skill, self.store, **options)


class ProposeTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def packet(self, **options):
        self.fixture = getattr(self, 'fixture', None) or Fixture(self.root)
        manifest = self.fixture.pack(**options)
        return Path(manifest['packet']), manifest

    def workspace(self, packet, name='edited'):
        """A proposing agent's workspace: a fresh copy of what the packet gives it."""
        target = self.root / name
        shutil.copytree(packet / 'agent', target)
        return target

    def proposal(self, workspace, decision='change', **fields):
        value = {'schema_version': 1, 'decision': decision, 'reason': 'Counts were reported without a check against the source.'}
        if decision == 'change':
            value['lessons'] = [{'cue': 'Totals are about to be reported', 'lesson': 'Re-check counts against the source (instructions, body)',
                                 'evidence': ['cases/train-a/runs/1/session.jsonl:1']}]
            value['decision_rule'] = {'skill': 'plum-ledger', 'surface': 'body', 'held_out': ['held-c', 'held-d'],
                                      'noise_baseline_required': True}
        value.update(fields)
        (workspace / 'out/proposal.json').write_text(json.dumps(value, indent=2))
        return value

    def edit(self, workspace, line=GENERIC, count=1):
        skill = workspace / 'skill/SKILL.md'
        skill.write_text(skill.read_text().replace('Report totals in a table.\n', line * count + 'Report totals in a table.\n'))

    def all_text(self, root):
        return ''.join(propose.readable(path) for path in root.rglob('*') if path.is_file()).casefold()


class PackTests(ProposeTestCase):
    def test_held_out_cases_reach_the_packet_as_scores_only(self):
        packet, manifest = self.packet()
        text = self.all_text(packet)
        for case in ('held-c', 'held-d'):
            self.assertNotIn(PROMPTS[case].casefold(), text, 'a held-out prompt never enters any packet file')
            self.assertNotIn(CRITERIA[case].casefold(), text)
            grams = {' '.join(words(PROMPTS[case])[i:i + 8]) for i in range(len(words(PROMPTS[case])) - 7)}
            joined = ' '.join(words(text))
            self.assertFalse([gram for gram in grams if gram in joined], 'nor eight consecutive words of one')
        self.assertFalse((packet / 'agent/cases/held-c').exists())
        scores = json.loads((packet / 'agent/scores.json').read_text())
        held = scores['reports'][0]['held_out']
        self.assertEqual(sorted(held), ['held-c', 'held-d'])
        for entry in held.values():
            self.assertEqual(set(entry), {'runs', 'usable_runs', 'passed', 'failed', 'without_outcome', 'task_success', 'ci95'})
        self.assertEqual(held['held-c']['passed'], 1)
        left = {path for item in manifest['left_out'] for path in item['paths']}
        for case in ('held-c', 'held-d'):
            self.assertIn(str(self.fixture.runs / hashlib.sha256(case.encode()).hexdigest()[:12]), left)
        # The train runs arrive raw: transcripts, the judged observation and the capture, paths pointing into the packet.
        run = packet / 'agent/cases/train-a/runs/1'
        self.assertEqual(sorted(path.name for path in run.iterdir()),
                         ['judged-observation.json', 'observation.json', 'session.jsonl', 'stdout.txt'])
        self.assertIn(PROMPTS['train-a'], (run / 'session.jsonl').read_text())
        self.assertNotIn(str(self.fixture.store), (run / 'observation.json').read_text())
        self.assertEqual(json.loads((run / 'observation.json').read_text())['provenance'],
                         'adapter:claude-code:cases/train-a/runs/1')
        self.assertFalse(list(packet.rglob('account.json')), 'a run\'s home is never packed')
        case = json.loads((packet / 'agent/cases/train-a/case.json').read_text())
        self.assertEqual(case['criteria'][0]['description'], CRITERIA['train-a'])
        self.assertEqual(scores['reports'][0]['train'][0]['evidence'], 'cases/train-a/runs/1')

    def test_a_train_file_that_quotes_held_out_text_is_left_out_and_reported(self):
        self.fixture = Fixture(self.root)
        run = self.fixture.runs / hashlib.sha256(b'train-b').hexdigest()[:12]
        (run / 'stdout.txt').write_text('The other task was: ' + PROMPTS['held-c'] + '\n')
        packet, manifest = self.packet()
        self.assertFalse((packet / 'agent/cases/train-b/runs/1/stdout.txt').exists())
        self.assertTrue((packet / 'agent/cases/train-b/runs/1/session.jsonl').exists())
        reasons = [item['reason'] for item in manifest['left_out'] if item['paths'] == ['cases/train-b/runs/1/stdout.txt']]
        self.assertEqual(len(reasons), 1)
        self.assertIn('held-out case held-c', reasons[0])
        self.assertNotIn(PROMPTS['held-c'].casefold(), self.all_text(packet))

    def test_a_run_directory_that_holds_a_held_out_run_is_left_out(self):
        self.fixture = Fixture(self.root)
        held = self.fixture.runs / hashlib.sha256(b'held-c').hexdigest()[:12]
        nested = held / 'nested-train'
        nested.mkdir()
        (nested / 'observation.json').write_text(json.dumps({'case_id': 'train-b', 'provenance': 'x'}))
        packet, manifest = self.packet(reports=[], observations=[], runs=[held])
        self.assertFalse((packet / 'agent/cases/train-b/runs').exists())
        self.assertTrue(any('held-out case held-c' in item['reason'] for item in manifest['left_out']))

    def test_a_suite_with_no_split_is_refused_unless_every_case_is_declared_train(self):
        self.fixture = Fixture(self.root, split=False)
        with self.assertRaisesRegex(ValueError, 'no train/held-out split'):
            self.fixture.pack()
        packet, manifest = self.packet(all_train=True)
        self.assertTrue(manifest['split']['all_train'])
        self.assertEqual(manifest['split']['held_out'], [])
        self.assertTrue(json.loads((packet / 'agent/scores.json').read_text())['all_train'])
        brief = (packet / 'agent/BRIEF.md').read_text()
        self.assertIn('No case is held out', brief)
        self.assertIn('exploratory', brief)
        self.assertIn('"held_out": "all"', brief)

    def test_all_train_is_refused_when_a_split_exists(self):
        self.fixture = Fixture(self.root)
        with self.assertRaisesRegex(ValueError, 'has a split'):
            self.fixture.pack(all_train=True)

    def test_the_split_file_intake_writes_is_found_in_the_store(self):
        self.fixture = Fixture(self.root, split=False)
        record, path, _ = intake.split(self.fixture.suite, self.fixture.store, seed=0, fraction=0.5)
        packet, manifest = self.packet()
        self.assertEqual(manifest['split']['held_out'], record['held_out'])
        self.assertIn(str(path), manifest['split']['source'])
        for case in record['held_out']:
            self.assertNotIn(PROMPTS[case].casefold(), self.all_text(packet))

    def test_refuses_a_packet_inside_a_repository_with_a_remote(self):
        self.fixture = Fixture(self.root)
        repository = self.root / 'public'
        repository.mkdir()
        subprocess.run(['git', 'init', '-q', str(repository)], check=True)
        subprocess.run(['git', '-C', str(repository), 'remote', 'add', 'origin', 'https://example.com/r.git'], check=True)
        with self.assertRaisesRegex(ValueError, 'may be public'):
            self.fixture.pack(output=repository / 'packets/one')
        self.assertFalse((repository / 'packets').exists())

    def test_the_packet_is_private_and_passes_the_adapters_exposure_check(self):
        packet, _ = self.packet()
        self.assertEqual(packet.parent.name, 'proposals')
        self.assertTrue(packet.is_relative_to(self.fixture.store))
        for path in [packet, *packet.rglob('*')]:
            if path.is_dir():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700, path)
            else:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o077, 0, path)
        self.assertEqual(adapter.rubric_paths(packet / 'agent'), [])
        self.assertEqual(sorted(path.name for path in (packet / 'agent/skill').rglob('*')), ['SKILL.md', 'extra.md', 'references'])
        self.assertFalse(list((packet / 'agent').rglob('propose.py')), "the evaluator's own files stay out")

    def test_the_ledger_entries_and_noise_floor_of_the_skill_come_with_it(self):
        self.fixture = Fixture(self.root)
        ledger = self.fixture.store / evaluate.LEDGER_NAME
        for skill in ('plum-ledger', 'other-skill'):
            path = self.fixture.store / f'{skill}-proposal.json'
            path.write_text(json.dumps({'schema_version': 1, 'decision': 'change', 'reason': 'Tried before.',
                                        'lessons': [{'cue': 'c', 'lesson': 'l', 'evidence': ['e']}],
                                        'decision_rule': {'skill': skill, 'surface': 'body', 'held_out': 'all'}}))
            evaluate.register(path, ledger)
        digest = hashlib.sha256((self.fixture.store / 'plum-ledger-proposal.json').read_bytes()).hexdigest()
        floor = {'schema_version': 1, 'terms': {'task_outcome': {'floor': 0.27}}}
        evaluate.append_ledger(ledger, {'schema_version': 1, 'type': 'verdict', 'recorded_at': '2026-12-01T00:00:00+00:00',
                                        'proposal_sha256': digest, 'skill': 'plum-ledger', 'surface': 'body', 'verdict': 'keep',
                                        'gate': 'no gate', 'noise_floor': floor,
                                        'reports': {'baseline': {'path': str(self.fixture.report), 'sha256': 'x'}}})
        packet, manifest = self.packet()
        entries = [json.loads(line) for line in (packet / 'agent/ledger/entries.jsonl').read_text().splitlines()]
        self.assertEqual([entry['type'] for entry in entries], ['registration', 'verdict'])
        self.assertEqual({entry['skill'] for entry in entries}, {'plum-ledger'})
        self.assertEqual(entries[0]['proposal'], f'ledger/proposals/{digest[:12]}.json')
        self.assertTrue((packet / 'agent' / entries[0]['proposal']).is_file())
        self.assertNotIn(str(self.fixture.store), (packet / 'agent/ledger/entries.jsonl').read_text())
        self.assertEqual(json.loads((packet / 'agent/noise-floor.json').read_text())['noise_floor'], floor)
        self.assertEqual(manifest['inputs']['ledger_entries'], 2)

    def test_the_brief_attributes_first_keeps_by_default_and_names_no_host_tool(self):
        packet, _ = self.packet()
        brief = (packet / 'agent/BRIEF.md').read_text()
        for rule in ('Attribute each failure to its layer before anything else',
                     'Keeping the skill as it is is a valid and expected answer',
                     'at most one bounded change', 'A deletion is as valid as an addition',
                     'State the failure behaviour, not the failing content', f'Change at most {propose.MAX_LINES} lines',
                     'Environment', 'Tool', 'Judge or observation', 'they earn no edit', '"held_out": [\n      "held-c",',
                     '"noise_baseline_required": true', 'outcome first, then wall time, then tokens', 'out/proposal.json'):
            self.assertIn(rule, brief)
        for name in ('Bash', 'Read tool', 'Edit tool', 'Write tool', 'apply_patch', 'str_replace', 'Skill tool', 'Task tool'):
            self.assertNotIn(name, brief)
        for host in ('claude', 'codex', 'copilot', 'CLAUDE.md', 'AGENTS.md'):
            self.assertNotIn(host.casefold(), brief.casefold())


class CollectTests(ProposeTestCase):
    def collect(self, packet, workspace, **options):
        return propose.collect(packet, workspace, **options)

    def test_a_keep_is_valid_and_carries_no_diff(self):
        packet, _ = self.packet()
        workspace = self.workspace(packet)
        self.proposal(workspace, 'keep', reason='The failed run shows the judge passing nothing it could see; no edit is earned.')
        record = self.collect(packet, workspace)
        self.assertEqual((record['status'], record['decision'], record['refusals']), ('ready', 'keep', []))
        self.assertTrue((packet / 'proposal.json').is_file())
        self.assertFalse((packet / 'change.diff').exists())
        with self.assertRaisesRegex(ValueError, 'collected already'):
            self.collect(packet, workspace)

    def test_a_keep_with_an_edit_is_refused(self):
        packet, _ = self.packet()
        workspace = self.workspace(packet)
        self.proposal(workspace, 'keep')
        self.edit(workspace)
        record = self.collect(packet, workspace)
        self.assertEqual(record['status'], 'refused')
        self.assertIn('A keep carries no diff', ' '.join(record['refusals']))
        self.assertFalse((packet / 'proposal.json').exists(), 'nothing refused is left where the owner would register it')
        self.assertTrue((Path(record['written']) / 'proposal.json').is_file())

    def test_a_change_round_trips_to_a_diff_that_applies_to_the_real_skill_and_changes_nothing(self):
        packet, _ = self.packet()
        before = propose.tree_digest(self.fixture.skill)
        workspace = self.workspace(packet)
        self.proposal(workspace)
        self.edit(workspace)
        (workspace / 'skill/references/extra.md').unlink()
        record = self.collect(packet, workspace)
        self.assertEqual(record['refusals'], [])
        self.assertEqual(record['diff'], {'files': ['SKILL.md', 'references/extra.md'], 'added': 1, 'removed': 1, 'lines_changed': 2})
        diff = (packet / 'change.diff').read_text()
        self.assertEqual(propose.tree_digest(self.fixture.skill), before, 'collect never edits the real skill')
        self.assertFalse((self.fixture.store / evaluate.LEDGER_NAME).exists(), 'nor registers the proposal')
        self.assertEqual((packet / 'proposal.json').read_bytes(), (workspace / 'out/proposal.json').read_bytes())
        evaluate.validate_proposal(json.loads((packet / 'proposal.json').read_text()))
        trial = self.root / 'trial'
        shutil.copytree(self.fixture.skill, trial)
        propose.apply_diff(propose.parse_diff(diff), trial)
        self.assertEqual(propose.tree_digest(trial), propose.tree_digest(workspace / 'skill'))
        if shutil.which('git'):
            check = subprocess.run(['git', '-C', str(self.fixture.skill), 'apply', '--check', str(packet / 'change.diff')],
                                   capture_output=True, text=True)
            self.assertEqual(check.returncode, 0, check.stderr)
        lines = propose.next_steps(record, propose.read_manifest(packet), packet)
        self.assertIn('register', '\n'.join(lines))
        self.assertIn('nothing was applied or registered', '\n'.join(lines))

    def test_a_diff_written_instead_of_an_edit_is_accepted(self):
        packet, _ = self.packet()
        workspace = self.workspace(packet)
        self.proposal(workspace)
        (workspace / 'out/change.diff').write_text('--- a/SKILL.md\n+++ b/SKILL.md\n@@ -9,3 +9,2 @@\n Count crates by variety.\n'
                                                   ' \n-Report totals in a table.\n')
        record = self.collect(packet, workspace)
        self.assertEqual(record['refusals'], [])
        self.assertEqual(record['diff']['removed'], 1)

    def test_a_change_outside_the_skill_copy_is_refused(self):
        packet, _ = self.packet()
        workspace = self.workspace(packet)
        self.proposal(workspace)
        self.edit(workspace)
        (workspace / 'scores.json').write_text('{}')
        (workspace / 'notes.txt').write_text('scratch')
        record = self.collect(packet, workspace)
        self.assertIn('outside skill/ and out/: notes.txt, scores.json', ' '.join(record['refusals']))

    def test_a_diff_that_leaves_the_skill_is_refused(self):
        packet, _ = self.packet()
        workspace = self.workspace(packet)
        self.proposal(workspace)
        (workspace / 'out/change.diff').write_text('--- a/../other/SKILL.md\n+++ b/../other/SKILL.md\n@@ -1,1 +1,1 @@\n-x\n+y\n')
        record = self.collect(packet, workspace)
        self.assertEqual(record['status'], 'refused')
        self.assertIn('not a file inside the skill', ' '.join(record['refusals']))
        (workspace / 'out/change.diff').write_text('--- /etc/passwd\n+++ /etc/passwd\n@@ -1,1 +1,1 @@\n-x\n+y\n')
        record = self.collect(packet, workspace)
        self.assertIn('relative to the skill', ' '.join(record['refusals']))

    def test_a_diff_that_does_not_apply_to_the_real_skill_is_refused(self):
        packet, _ = self.packet()
        workspace = self.workspace(packet)
        self.proposal(workspace)
        self.edit(workspace)
        (self.fixture.skill / 'SKILL.md').write_text(SKILL_TEXT.replace('Count crates by variety.', 'Count crates.'))
        record = self.collect(packet, workspace)
        self.assertIn('does not apply cleanly to the real skill', ' '.join(record['refusals']))
        self.assertIn('changed after packing', ' '.join(record['warnings']))

    def test_a_change_over_the_size_bound_is_refused(self):
        packet, _ = self.packet()
        workspace = self.workspace(packet)
        self.proposal(workspace)
        self.edit(workspace, 'Check the count.\n', count=propose.MAX_LINES + 1)
        record = self.collect(packet, workspace)
        self.assertIn(f'over the bound of {propose.MAX_LINES}', ' '.join(record['refusals']))
        record = propose.collect(packet, workspace, max_lines=100)
        self.assertEqual(record['refusals'], [])

    def test_copying_a_case_verbatim_is_refused(self):
        packet, _ = self.packet()
        for case, side in (('train-a', 'train'), ('held-c', 'held-out')):
            workspace = self.workspace(packet, f'copy-{case}')
            self.proposal(workspace)
            self.edit(workspace, f'If asked to {PROMPTS[case][0].lower()}{PROMPTS[case][1:]}\n')
            record = self.collect(packet, workspace)
            self.assertIn(f'The change repeats {propose.NGRAM} or more consecutive words of {side} case {case} (prompt)',
                          ' '.join(record['refusals']))
            self.assertNotIn(PROMPTS[case], json.dumps(record), 'a refusal names the case, not its text')
        workspace = self.workspace(packet, 'copy-criterion')
        self.proposal(workspace, reason='Fails when ' + CRITERIA['train-b'])
        self.edit(workspace)
        record = self.collect(packet, workspace)
        self.assertIn('The proposal repeats', ' '.join(record['refusals']))
        self.assertIn('train case train-b (criterion)', ' '.join(record['refusals']))

    def test_a_change_needs_the_owners_decision_rule_aimed_at_the_held_out_cases(self):
        packet, _ = self.packet()
        cases = [({'decision_rule': None}, 'carries a decision_rule'),
                 ({'decision_rule': {'skill': 'plum-ledger', 'surface': 'body', 'held_out': ['held-c']}}, 'held-out cases'),
                 ({'decision_rule': {'skill': 'plum-ledger', 'surface': 'body', 'held_out': ['held-c', 'held-d'],
                                     'noise_baseline_required': False}}, 'requires a noise baseline'),
                 ({'decision_rule': {'skill': 'plum-ledger', 'surface': 'body', 'held_out': ['held-c', 'held-d'],
                                     'gates': ['tokens']}}, "owner's order"),
                 ({'decision_rule': {'skill': 'another', 'surface': 'body', 'held_out': ['held-c', 'held-d']}}, 'not the packed skill')]
        for index, (fields, expected) in enumerate(cases):
            workspace = self.workspace(packet, f'rule-{index}')
            value = self.proposal(workspace)
            value.update(fields)
            if value['decision_rule'] is None:
                del value['decision_rule']
            (workspace / 'out/proposal.json').write_text(json.dumps(value))
            self.edit(workspace)
            record = self.collect(packet, workspace)
            self.assertIn(expected, ' '.join(record['refusals']), fields)

    def test_a_missing_or_malformed_proposal_is_refused(self):
        packet, _ = self.packet()
        workspace = self.workspace(packet)
        self.assertIn('No out/proposal.json', ' '.join(self.collect(packet, workspace)['refusals']))
        (workspace / 'out/proposal.json').write_text(json.dumps({'schema_version': 1, 'decision': 'change', 'reason': 'r',
                                                                 'lessons': [{'cue': 'c', 'lesson': 'l'}]}))
        self.edit(workspace)
        self.assertIn('evaluate.py proposal', ' '.join(self.collect(packet, workspace)['refusals']))


class DiffTests(unittest.TestCase):
    def test_derived_diffs_round_trip_additions_deletions_and_missing_final_newlines(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            base, edited = root / 'base', root / 'edited'
            for tree in (base, edited):
                (tree / 'sub').mkdir(parents=True)
            (base / 'a.md').write_text('one\ntwo\nthree')
            (edited / 'a.md').write_text('one\n2\nthree\n')
            (base / 'gone.md').write_text('bye\n')
            (edited / 'sub/new.md').write_text('hello\nworld')
            (base / 'crlf.md').write_bytes(b'x\r\ny\r\n')
            (edited / 'crlf.md').write_bytes(b'x\r\nz\r\n')
            (edited / 'empty.md').write_text('')
            text, problems = propose.make_diff(base, edited)
            self.assertEqual(problems, [])
            self.assertIn('\\ No newline at end of file', text)
            trial = root / 'trial'
            shutil.copytree(base, trial)
            propose.apply_diff(propose.parse_diff(text), trial)
            self.assertEqual(propose.tree_digest(trial), propose.tree_digest(edited))
            with self.assertRaisesRegex(ValueError, 'does not exist in the skill'):
                propose.apply_diff(propose.parse_diff(text), base / 'sub')
            (trial / 'a.md').write_text('one\nTWO\nthree')
            with self.assertRaisesRegex(ValueError, 'does not apply'):
                propose.apply_diff(propose.parse_diff(text), trial)

    def test_a_non_text_or_linked_change_is_a_problem_not_a_diff(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            base, edited = root / 'base', root / 'edited'
            base.mkdir()
            edited.mkdir()
            (edited / 'blob.bin').write_bytes(b'\xff\xfe\x00')
            (edited / 'link.md').symlink_to('/etc/hostname')
            text, problems = propose.make_diff(base, edited)
            self.assertEqual(text, '')
            self.assertEqual(len(problems), 2)


class RunTests(ProposeTestCase):
    AGENT = '''
import json, os, pathlib, sys
if sys.argv[1:] == ["--version"]:
    print("stand-in 1.0"); sys.exit()
pathlib.Path(os.environ["HOME"], "called.json").write_text(json.dumps({"argv": sys.argv[1:], "env": sorted(os.environ)}))
brief = pathlib.Path("BRIEF.md").read_text()
skill = pathlib.Path("skill/SKILL.md")
skill.write_text(skill.read_text().replace("Report totals in a table.\\n", "Report totals in a table, with the source row of each.\\n"))
pathlib.Path("out/proposal.json").write_text(json.dumps({"schema_version": 1, "decision": "change",
    "reason": "Totals were reported without the source rows that would let a reader check them.",
    "lessons": [{"cue": "Totals are reported", "lesson": "Name the source row of each total (instructions, body)",
                 "evidence": ["cases/train-a/runs/1/session.jsonl:2"]}],
    "decision_rule": {"skill": "plum-ledger", "surface": "body", "held_out": ["held-c", "held-d"], "noise_baseline_required": True}}))
print(json.dumps({"type": "result", "result": "Proposed one change."}))
'''

    def stand_in(self):
        path = self.root / 'host-cli'
        path.write_text(f'#!{sys.executable}\n' + self.AGENT)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        return str(path)

    def test_a_stand_in_agent_on_each_host_produces_a_collectable_proposal(self):
        ambient = {'PATH': os.environ['PATH'], 'HOME': str(self.root / 'own-home'), 'GH_TOKEN': 'gh-secret',
                   'GITHUB_TOKEN': 'github-secret', 'ANTHROPIC_API_KEY': 'k', 'CODEX_API_KEY': 'k', 'COPILOT_GITHUB_TOKEN': 'k'}
        for host in ('claude-code', 'codex', 'github-copilot'):
            with self.subTest(host=host):
                self.fixture = Fixture(self.root / host)
                packet, _ = self.packet()
                observation = propose.run_proposer(packet, host, binary=self.stand_in(), workspace_root=self.root / 'w',
                                                   home_root=self.root / 'h', ambient=ambient, extra=['--some-flag'])
                self.assertEqual(observation['capture']['host_exit']['status'], 0)
                self.assertIn('wall_minutes', observation['cost'])
                called = json.loads((Path(observation['capture']['home']['path']) / 'called.json').read_text())
                self.assertNotIn('GH_TOKEN', called['env'])
                self.assertNotIn('GITHUB_TOKEN', called['env'])
                self.assertIn(propose.RUN_PROMPT, called['argv'])
                self.assertEqual(called['argv'][-1], '--some-flag')
                self.assertFalse(Path(observation['capture']['ran_in']).is_relative_to(packet), 'the agent works on a copy')
                self.assertEqual((packet / 'agent/skill/SKILL.md').read_text(), SKILL_TEXT, 'the packet stays as packed')
                record = propose.collect(packet)
                self.assertEqual(record['refusals'], [], record)
                self.assertEqual(record['run']['host'], host)
                self.assertIn('wall_minutes', record['run']['cost'])
                self.assertEqual(record['diff']['lines_changed'], 2)
                self.assertEqual((self.fixture.skill / 'SKILL.md').read_text(), SKILL_TEXT)


class CommandLineTests(ProposeTestCase):
    def test_pack_and_collect_from_the_command_line(self):
        self.fixture = Fixture(self.root)
        script = BASE / 'propose.py'
        result = subprocess.run([sys.executable, '-I', str(script), '--profile', 'none', '--store', str(self.fixture.store), 'pack',
                                 '--suite', str(self.fixture.suite), '--skill', str(self.fixture.skill),
                                 '--report', str(self.fixture.report), '--runs', str(self.fixture.runs),
                                 '--project', str(self.root), '--id', 'first'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        packet = Path(result.stdout.splitlines()[0])
        self.assertEqual(packet.name, 'first')
        self.assertIn('2 held-out cases as scores only', result.stdout)
        self.assertIn('Left out:', result.stdout)
        workspace = self.workspace(packet)
        self.proposal(workspace)
        self.edit(workspace, 'x\n' * 50)
        result = subprocess.run([sys.executable, '-I', str(script), 'collect', '--packet', str(packet), '--workspace', str(workspace)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn('Refused: The diff changes 50 lines', result.stdout)
        result = subprocess.run([sys.executable, str(script), 'pack', '--skill', str(self.fixture.skill), '--', 'x'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)


if __name__ == '__main__':
    unittest.main()
