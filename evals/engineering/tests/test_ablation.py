"""Rule-level ablation: a skill without one rule, a draft proposal with roles 'rule', and the verdict that keeps or
deletes the rule. Stand-ins only: no agent runs here."""
import datetime
import hashlib
import importlib.util
import json
import math
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / 'skills/engineering/agent-eval/scripts'


def load(name):
    spec = importlib.util.spec_from_file_location(f'ablation_{name}', SCRIPTS / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ablate = load('ablate')
evaluate = load('evaluate')
propose = load('propose')
trigger = load('trigger')

SKILL_TEXT = """---
name: harvest-ledger
description: Keep a harvest ledger.
---

# Harvest ledger

Record each crate as it is weighed
and never estimate a weight.

## Weighing

- Tare the scale before each crate.
- Weigh every crate twice when the
  reading drifts.
  - Note the drift in the margin.
- Round to the nearest 0.1 kg.

### Scales

Use the bench scale.

## Totals

```md
## Not a heading inside a fence
- not an item inside a fence
```

Sum the rows at the end of the day.

## Notes

First notes.
"""


def lines_of(text, first, last):
    return ''.join(text.splitlines(keepends=True)[first - 1:last])


class SelectorTests(unittest.TestCase):
    def removed(self, kind, value, text=SKILL_TEXT):
        found = ablate.select(text, kind, value)
        return found['first'] + 1, found['last'] + 1, found['removed']

    def test_a_heading_takes_its_section_down_to_the_next_heading_of_its_level_or_higher(self):
        first, last, removed = self.removed('heading', '## Weighing')
        self.assertEqual((first, last), (11, 22))
        self.assertTrue(removed.startswith('## Weighing\n') and '### Scales' in removed and '## Totals' not in removed)
        # The text alone matches at any level; a subsection ends at the next heading of any level up to its own.
        self.assertEqual(self.removed('heading', 'Scales')[:2], (19, 22))
        self.assertEqual(self.removed('heading', '### Scales')[:2], (19, 22))
        # The last section runs to the end of the file.
        self.assertEqual(self.removed('heading', '## Notes')[:2], (32, 34))

    def test_a_heading_inside_a_fence_or_at_another_level_is_not_matched(self):
        with self.assertRaisesRegex(ValueError, 'matches 0 headings.*line 11: ## Weighing'):
            ablate.select(SKILL_TEXT, 'heading', '## Not a heading inside a fence')
        with self.assertRaisesRegex(ValueError, 'matches 0 headings'):
            ablate.select(SKILL_TEXT, 'heading', '# Weighing')
        with self.assertRaisesRegex(ValueError, 'matches 0 headings'):
            ablate.select(SKILL_TEXT, 'heading', 'Weigh')

    def test_a_heading_that_matches_twice_is_refused(self):
        text = SKILL_TEXT + '\n## Notes\n\nSecond notes.\n'
        with self.assertRaisesRegex(ValueError, 'matches 2 headings: lines 32, 36'):
            ablate.select(text, 'heading', '## Notes')

    def test_an_item_takes_its_wrapped_lines_and_nested_items(self):
        first, last, removed = self.removed('item', 'twice when')
        self.assertEqual((first, last), (14, 16))
        self.assertEqual(removed, lines_of(SKILL_TEXT, 14, 16))
        # The innermost item holding the text: the nested one alone.
        self.assertEqual(self.removed('item', 'drift in the margin')[:2], (16, 16))
        # A match on a wrapped line belongs to the item it wraps.
        self.assertEqual(self.removed('item', 'reading drifts')[:2], (14, 16))
        self.assertEqual(self.removed('item', 'nearest 0.1')[:2], (17, 17))

    def test_an_item_outside_a_list_or_inside_a_fence_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'in no list item: use --line or --paragraph'):
            ablate.select(SKILL_TEXT, 'item', 'never estimate')
        with self.assertRaisesRegex(ValueError, 'in no list item'):
            ablate.select(SKILL_TEXT, 'item', 'not an item inside a fence')

    def test_a_paragraph_is_the_block_of_non_blank_lines_holding_the_text(self):
        first, last, removed = self.removed('paragraph', 'never estimate')
        self.assertEqual((first, last, removed), (8, 9, lines_of(SKILL_TEXT, 8, 9)))
        self.assertEqual(self.removed('paragraph', 'Tare the scale')[:2], (13, 17))
        with self.assertRaisesRegex(ValueError, 'heading: use --heading'):
            ablate.select(SKILL_TEXT, 'paragraph', '## Totals')

    def test_a_line_is_one_line_and_its_text_must_occur_once(self):
        self.assertEqual(self.removed('line', 'Sum the rows'), (30, 30, 'Sum the rows at the end of the day.\n'))
        with self.assertRaisesRegex(ValueError, "'crate' occurs 3 times in the file: lines 8, 13, 14; it must occur exactly once"):
            ablate.select(SKILL_TEXT, 'line', 'crate')
        with self.assertRaisesRegex(ValueError, 'occurs 0 times'):
            ablate.select(SKILL_TEXT, 'line', 'no such text')
        with self.assertRaisesRegex(ValueError, 'spans lines 8-9: use --lines'):
            ablate.select(SKILL_TEXT, 'line', 'weighed\nand never')

    def test_explicit_lines_are_inclusive_and_bounded(self):
        self.assertEqual(self.removed('lines', [13, 14]), (13, 14, lines_of(SKILL_TEXT, 13, 14)))
        self.assertEqual(ablate.parse_span('21'), [21, 21])
        with self.assertRaisesRegex(ValueError, 'past the end of the file'):
            ablate.select(SKILL_TEXT, 'lines', [33, 40])
        with self.assertRaisesRegex(ValueError, 'first not after last'):
            ablate.select(SKILL_TEXT, 'lines', [9, 8])
        with self.assertRaisesRegex(ValueError, 'A-B or A'):
            ablate.parse_span('8..9')

    def test_the_front_matter_and_blank_lines_are_not_rules(self):
        with self.assertRaisesRegex(ValueError, 'front matter'):
            ablate.select(SKILL_TEXT, 'lines', [2, 6])
        with self.assertRaisesRegex(ValueError, 'front matter'):
            ablate.select(SKILL_TEXT, 'line', 'Keep a harvest')
        with self.assertRaisesRegex(ValueError, 'blank'):
            ablate.select(SKILL_TEXT, 'lines', [10, 10])

    def test_removing_a_block_between_blank_lines_leaves_one_blank_line(self):
        found = ablate.select(SKILL_TEXT, 'paragraph', 'never estimate')
        self.assertIn('# Harvest ledger\n\n## Weighing\n', found['text'])
        self.assertEqual(len(found['text'].splitlines()), len(SKILL_TEXT.splitlines()) - 3)
        line = ablate.select(SKILL_TEXT, 'item', 'nearest 0.1')['text']
        self.assertIn('  - Note the drift in the margin.\n\n### Scales', line)


class Workspace(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.skill = self.root / 'skills' / 'harvest-ledger'
        (self.skill / 'scripts').mkdir(parents=True)
        (self.skill / 'SKILL.md').write_text(SKILL_TEXT)
        (self.skill / 'scripts' / 'tally.py').write_text('print(1)\n')
        os.chmod(self.skill / 'scripts' / 'tally.py', 0o755)
        (self.skill / '__pycache__').mkdir()
        (self.skill / '__pycache__' / 'x.pyc').write_bytes(b'cache')
        self.store = self.root / 'store'

    def tearDown(self):
        self.temp.cleanup()


class AblateTests(Workspace):
    def test_each_rule_is_its_own_arm_with_the_exact_diff_text_and_token_cost(self):
        selectors = [('item', 'twice when'), ('heading', '## Totals')]
        manifest = ablate.ablate(self.skill, 'SKILL.md', selectors, self.store, ablation_id='round-1', project=self.root)
        root = Path(manifest['path'])
        self.assertEqual(root.parent.name, 'ablations')
        self.assertTrue(root.is_relative_to(self.store))
        self.assertEqual([entry['arm'] for entry in manifest['rules']], ['1', '2'])
        removed = lines_of(SKILL_TEXT, 14, 16)
        arm = root / 'rules/1'
        self.assertEqual((arm / 'removed.txt').read_text(), removed)
        self.assertEqual((arm / 'change.diff').read_text(),
                         '--- a/SKILL.md\n+++ b/SKILL.md\n@@ -11,9 +11,6 @@\n ## Weighing\n \n'
                         ' - Tare the scale before each crate.\n'
                         '-- Weigh every crate twice when the\n-  reading drifts.\n-  - Note the drift in the margin.\n'
                         ' - Round to the nearest 0.1 kg.\n \n ### Scales\n')
        rule = json.loads((arm / 'rule.json').read_text())
        self.assertEqual((rule['lines'], rule['chars']), ([14, 16], len(removed)))
        self.assertEqual(rule['tokens'], math.ceil(len(removed) / 4))
        self.assertEqual(rule['tokens'], trigger.approximate_tokens(len(removed)))
        self.assertEqual(rule['sha256'], hashlib.sha256(removed.encode()).hexdigest())
        # Each arm removes its rule alone; the snapshot with every rule is shared and the real skill is untouched.
        without = arm / 'without/harvest-ledger'
        self.assertEqual((without / 'SKILL.md').read_text(), SKILL_TEXT.replace(removed, ''))
        second = (root / 'rules/2/without/harvest-ledger/SKILL.md').read_text()
        self.assertIn('twice when', second)
        self.assertNotIn('Sum the rows', second)
        self.assertEqual((root / 'with/harvest-ledger/SKILL.md').read_text(), SKILL_TEXT)
        self.assertEqual((self.skill / 'SKILL.md').read_text(), SKILL_TEXT)
        self.assertFalse((root / 'with/harvest-ledger/__pycache__').exists())
        # The digests are the adapter's, over what it would install.
        adapter = load('adapter')
        self.assertEqual(rule['with_sha256'], adapter.tree_digest(root / 'with/harvest-ledger'))
        self.assertEqual(rule['without_sha256'], adapter.tree_digest(without))
        self.assertIn(f"--skill {root}/with/harvest-ledger'", '\n'.join(manifest['commands']))
        self.assertIn(f"--skill {without}'", '\n'.join(manifest['commands']))

    def test_the_store_is_private(self):
        manifest = ablate.ablate(self.skill, 'SKILL.md', [('line', 'Sum the rows')], self.store, ablation_id='p', project=self.root)
        root = Path(manifest['path'])
        for path in [root, *root.rglob('*')]:
            mode = stat.S_IMODE(path.stat().st_mode)
            if path.is_dir():
                self.assertEqual(mode, 0o700, path)
            elif path.name == 'tally.py':
                self.assertEqual(mode, 0o700, path)  # an executable stays executable, as the with-rule arm has it
            else:
                self.assertEqual(mode, 0o600, path)

    def test_the_draft_proposal_puts_the_rule_on_trial_and_registers(self):
        manifest = ablate.ablate(self.skill, 'SKILL.md', [('paragraph', 'never estimate')], self.store, ablation_id='d',
                                 project=self.root, held_out=['case-1', 'case-2'])
        path = Path(manifest['rules'][0]['path']) / 'proposal.json'
        proposal = json.loads(path.read_text())
        self.assertEqual(evaluate.validate_proposal(proposal), 0)
        rule = proposal['decision_rule']
        self.assertEqual((rule['roles'], rule['skill'], rule['surface'], rule['held_out']),
                         ('rule', 'harvest-ledger', 'body', ['case-1', 'case-2']))
        self.assertEqual(rule['ablation']['selector'], {'paragraph': 'never estimate'})
        self.assertEqual(rule['ablation']['sha256'], manifest['rules'][0]['sha256'])
        self.assertEqual(proposal['lessons'], [])
        self.assertIn('otherwise it is deleted', proposal['reason'])
        entry = evaluate.register(path, self.root / 'ledger.jsonl')
        self.assertEqual(entry['roles'], 'rule')
        listing = evaluate.ledger_listing(evaluate.read_ledger(self.root / 'ledger.jsonl'))
        self.assertIn("body (rule), registered", listing)
        self.assertIn("; rule SKILL.md, paragraph 'never estimate', lines 8-9, ~", listing)

    def test_a_rule_in_another_file_names_that_file(self):
        (self.skill / 'references').mkdir()
        (self.skill / 'references/guide.md').write_text('# Guide\n\n- One.\n- Two.\n')
        manifest = ablate.ablate(self.skill, 'references/guide.md', [('item', 'Two.')], self.store, ablation_id='f',
                                 project=self.root)
        proposal = json.loads((Path(manifest['rules'][0]['path']) / 'proposal.json').read_text())
        self.assertEqual(proposal['decision_rule']['surface'], 'references/guide.md')
        self.assertEqual(proposal['decision_rule']['ablation']['file'], 'references/guide.md')
        self.assertTrue((Path(manifest['rules'][0]['path']) / 'change.diff').read_text().startswith('--- a/references/guide.md\n'))
        for bad in ('../other.md', '/etc/passwd', 'missing.md'):
            with self.assertRaises(ValueError):
                ablate.ablate(self.skill, bad, [('lines', [1, 1])], self.store, dry_run=True)

    def test_refusals_write_nothing(self):
        cases = [([('line', 'crate')], 'Rule 1: .*occurs 3 times'),
                 ([('item', 'twice when'), ('item', 'reading drifts')], 'Rules 1 and 2 select the same lines, 14-16'),
                 ([], 'Name at least one rule')]
        for selectors, words in cases:
            with self.assertRaisesRegex(ValueError, words):
                ablate.ablate(self.skill, 'SKILL.md', selectors, self.store, ablation_id='x', project=self.root)
        with self.assertRaisesRegex(ValueError, 'inside the skill'):
            ablate.ablate(self.skill, 'SKILL.md', [('line', 'Sum the rows')], output=self.skill / 'out')
        self.assertFalse(self.store.exists())
        self.assertFalse((self.skill / 'out').exists())
        ablate.ablate(self.skill, 'SKILL.md', [('line', 'Sum the rows')], self.store, ablation_id='x', project=self.root)
        with self.assertRaisesRegex(ValueError, 'Refusing to overwrite'):
            ablate.ablate(self.skill, 'SKILL.md', [('line', 'Sum the rows')], self.store, ablation_id='x', project=self.root)

    def test_a_dry_run_shows_the_removal_and_writes_nothing(self):
        manifest = ablate.ablate(self.skill, 'SKILL.md', [('heading', 'Scales')], self.store, dry_run=True)
        self.assertFalse(self.store.exists())
        text = ablate.summary(manifest, True)
        self.assertIn('Dry run, nothing written: 1 rule(s) of harvest-ledger', text)
        self.assertIn("Rule 1: --heading 'Scales': lines 19-22", text)
        self.assertIn('     19 | ### Scales\n', text)
        self.assertIn('     21 | Use the bench scale.\n', text)

    def test_storage_inside_a_repository_with_a_remote_is_refused(self):
        repo = self.root / 'public'
        repo.mkdir()
        env = {key: value for key, value in os.environ.items() if key not in {'GH_TOKEN', 'GITHUB_TOKEN'}}
        for argv in (['init', '-q'], ['remote', 'add', 'origin', 'https://example.invalid/owner/repo.git']):
            subprocess.run(['git', '-C', str(repo), *argv], check=True, capture_output=True, env=env)
        with self.assertRaisesRegex(ValueError, 'inside the Git repository .* with remote https://example.invalid'):
            ablate.ablate(self.skill, 'SKILL.md', [('line', 'Sum the rows')], output=repo / 'store/ablation')
        self.assertFalse((repo / 'store').exists())
        with self.assertRaisesRegex(ValueError, 'with remote'):
            ablate.ablate(self.skill, 'SKILL.md', [('line', 'Sum the rows')], repo / 'store', ablation_id='y', project=self.root)
        # Without a remote the same place is private enough.
        subprocess.run(['git', '-C', str(repo), 'remote', 'remove', 'origin'], check=True, capture_output=True, env=env)
        ablate.ablate(self.skill, 'SKILL.md', [('line', 'Sum the rows')], output=repo / 'store/ablation')
        self.assertTrue((repo / 'store/ablation/manifest.json').is_file())

    def test_the_command_line_prints_the_directory_then_each_removal(self):
        script = SCRIPTS / 'ablate.py'
        result = subprocess.run([sys.executable, str(script), '--skill', str(self.skill), '--output', str(self.root / 'out'),
                                 '--line', 'Sum the rows', '--lines', '13-13'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], str((self.root / 'out').resolve()))
        self.assertIn("Rule 1: --line 'Sum the rows': lines 30-30", result.stdout)
        self.assertIn('Rule 2: --lines 13-13: lines 13-13', result.stdout)
        self.assertIn('evaluate.py register --proposal', result.stdout)
        refused = subprocess.run([sys.executable, str(script), '--skill', str(self.skill), '--dry-run', '--item', 'never estimate'],
                                 capture_output=True, text=True)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('in no list item', refused.stderr)


ABLATION = {'file': 'SKILL.md', 'selector': {'item': 'twice when'}, 'sha256': 'c' * 64}
RULE = {'skill': 'harvest-ledger', 'surface': 'body', 'held_out': 'all', 'roles': 'rule', 'ablation': ABLATION}
TRIAL = {'schema_version': 1, 'decision': 'change', 'reason': 'Rule on trial', 'decision_rule': RULE}


class RoleValidationTests(unittest.TestCase):
    def test_a_rule_on_trial_needs_its_identity(self):
        self.assertEqual(evaluate.validate_proposal(TRIAL), 0)
        evaluate.validate_rule({**RULE, 'ablation': {**ABLATION, 'selector': {'lines': [3, 9]}, 'lines': [3, 9], 'tokens': 12,
                                                     'chars': 45, 'with_sha256': 'a' * 64, 'without_sha256': 'b' * 64}})
        for key in evaluate.ABLATION_REQUIRED:
            with self.assertRaisesRegex(ValueError, 'identified by its ablation'):
                evaluate.validate_rule({**RULE, 'ablation': {k: v for k, v in ABLATION.items() if k != key}})
        with self.assertRaisesRegex(ValueError, "roles 'rule' identifies the rule on trial"):
            evaluate.validate_rule({k: v for k, v in RULE.items() if k != 'ablation'})
        bad = [({'selector': {'item': 'x', 'line': 'y'}}, 'exactly one of'), ({'selector': {'section': 'x'}}, 'exactly one of'),
               ({'selector': {'line': ' '}}, 'non-empty text'), ({'selector': {'lines': [5, 2]}}, 'first not after last'),
               ({'sha256': 'C' * 64}, 'SHA-256'), ({'file': '../SKILL.md'}, 'relative to the skill'),
               ({'file': '/abs/SKILL.md'}, 'relative to the skill'), ({'tokens': -1}, 'whole number'),
               ({'owner': 'me'}, 'may record')]
        for change, words in bad:
            with self.assertRaisesRegex(ValueError, words, msg=change):
                evaluate.validate_rule({**RULE, 'ablation': {**ABLATION, **change}})

    def test_other_roles_refuse_an_ablation_and_existing_formats_stay_valid(self):
        for roles in ('change', 'external_skill'):
            with self.assertRaisesRegex(ValueError, "only a decision rule with roles 'rule'"):
                evaluate.validate_rule({**RULE, 'roles': roles})
        evaluate.validate_rule({'skill': 'verify-fix', 'surface': 'body', 'held_out': 'all'})
        evaluate.validate_rule({'skill': 'third-party-review', 'surface': 'presence', 'held_out': 'all', 'roles': 'external_skill'})
        with self.assertRaisesRegex(ValueError, 'at least one'):
            evaluate.validate_proposal({**TRIAL, 'decision_rule': {k: v for k, v in RULE.items() if k != 'ablation'} | {'roles': 'change'}})

    def test_a_proposer_may_not_put_a_rule_on_trial(self):
        manifest = {'skill': {'name': 'harvest-ledger'}, 'split': {'held_out': []}}
        self.assertIn('decision_rule.roles is change: a proposer changes a skill, it does not put one on trial',
                      propose.rule_problems(RULE, manifest))


NAMES = [f'case-{n}' for n in range(10)]
SUITE = {'schema_version': 1, 'scenarios': [{'id': name, 'prompt': f'Do {name}.', 'outcome_criteria': ['done']} for name in NAMES]}
HALF = [True] * 5 + [False] * 5
ALL = [True] * 10
FLAT = [10] * 10
JITTER = [10.5, 9.5] * 5
TOKENS = [1000] * 10
TOKENS_JITTER = [1010, 990] * 5


def observations(outcomes, wall=None, tokens=None, **times):
    return [{'case_id': name, 'attempt': 1, 'complete': True, 'outcome': {'done': {'passed': passed, 'evidence': ['check.log']}},
             'cost': {**({'wall_minutes': wall[index]} if wall else {}), **({'tokens': tokens[index]} if tokens else {})}, **times}
            for index, (name, passed) in enumerate(zip(NAMES, outcomes))]


def report(outcomes, wall=None, tokens=None):
    scored = evaluate.score(SUITE, None, observations(outcomes, wall, tokens))
    scored['suite_sha256'] = 'a' * 64
    return scored


class VerdictTests(unittest.TestCase):
    """The incumbent is the skill without the rule; the candidate the skill with it. The rule has to win."""

    def test_a_rule_that_lifts_the_outcome_is_kept(self):
        verdict = evaluate.decide(RULE, report(HALF), report(ALL), report(HALF))
        self.assertEqual((verdict['verdict'], verdict['action'], verdict['gate']), ('adopt', 'keep the rule', 'task_outcome'))
        self.assertEqual(verdict['roles'], {'name': 'rule', 'incumbent': 'the skill without the rule',
                                            'candidate': 'the skill with the rule'})
        text = '\n'.join(evaluate.decision_section(verdict))
        self.assertIn('- **Verdict: adopt** (keep the rule), decided by task outcome.', text)
        self.assertIn("- Rule on trial: SKILL.md, item 'twice when', text cccccccccccc.", text)

    def test_a_rule_that_clears_no_gate_or_regresses_a_case_is_deleted(self):
        flat = evaluate.decide(RULE, report(HALF, FLAT, TOKENS), report(HALF, [10.1] * 10, TOKENS), report(HALF, JITTER, TOKENS_JITTER))
        self.assertEqual((flat['verdict'], flat['action'], flat['gate']), ('keep', 'delete the rule', 'no gate'))
        harm = evaluate.decide(RULE, report(ALL), report(ALL[:9] + [False]), report(ALL))
        self.assertEqual((harm['verdict'], harm['action'], harm['gate']), ('keep', 'delete the rule', 'regression'))
        slower = evaluate.decide(RULE, report(HALF, FLAT), report(HALF, [12] * 10), report(HALF, JITTER))
        self.assertEqual((slower['verdict'], slower['action'], slower['gate']), ('keep', 'delete the rule', 'wall_minutes'))
        self.assertIn('`keep` keeps the incumbent, the skill without it: delete the rule',
                      '\n'.join(evaluate.decision_section(flat)))

    def test_an_undecidable_result_deletes_nothing(self):
        for verdict in (evaluate.decide(RULE, report(HALF), report(ALL)),  # no noise baseline
                        evaluate.decide({**RULE, 'held_out': ['case-1', 'case-missing']}, report(HALF), report(ALL), report(HALF))):
            self.assertEqual((verdict['verdict'], verdict['action']), ('undecidable', 'no decision'))
            self.assertNotIn('delete', verdict['action'])
            self.assertIn('`undecidable` deletes nothing', '\n'.join(evaluate.decision_section(verdict)))


class CommandTests(Workspace):
    """Ablate, register, run the without-rule copy twice and the with-rule skill once (stand-in scores), compare."""

    def cli(self, *args, check=True):
        result = subprocess.run([sys.executable, str(SCRIPTS / 'evaluate.py'), *map(str, args)], capture_output=True, text=True,
                                cwd=self.root)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def scored(self, name, outcomes, wall, tokens=TOKENS, **times):
        (self.root / f'{name}.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in observations(outcomes, wall, tokens, **times)))
        self.cli('--profile', 'none', '--suite', self.root / 'suite.json', 'score', '--observations', self.root / f'{name}.jsonl',
                 '--report', self.root / f'{name}.md', '--json', self.root / f'{name}.json')
        return self.root / f'{name}.json'

    def test_compare_reads_keep_or_delete_the_rule_and_the_ledger_names_it(self):
        (self.root / 'suite.json').write_text(json.dumps(SUITE))
        manifest = ablate.ablate(self.skill, 'SKILL.md', [('item', 'twice when'), ('line', 'Sum the rows')], self.store,
                                 ablation_id='c', project=self.root)
        ledger = self.root / 'ledger.jsonl'
        proposals = [Path(entry['path']) / 'proposal.json' for entry in manifest['rules']]
        for path in proposals:
            self.assertIn('Valid proposal: change, a rule on trial, with a retest',
                          self.cli('proposal', '--file', path).stdout)
            self.cli('register', '--proposal', path, '--ledger', ledger)
        later = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=5)).isoformat()
        with_rule = self.scored('with', ALL, FLAT, started_at=later)
        verdicts = []
        for index, (outcomes, path) in enumerate(zip([HALF, ALL], proposals)):
            without, again = self.scored(f'without-{index}', outcomes, FLAT), self.scored(f'again-{index}', outcomes, JITTER, TOKENS_JITTER)
            result = self.cli('compare', '--baseline', without, '--candidate', with_rule, '--noise-baseline', again,
                              '--proposal', path, '--ledger', ledger, '--report', self.root / f'comparison-{index}.md')
            verdicts.append(result.stdout)
        self.assertIn('Verdict: adopt (keep the rule), gate task_outcome', verdicts[0])
        self.assertIn('Verdict: keep (delete the rule), gate no gate', verdicts[1])
        report_text = (self.root / 'comparison-1.md').read_text()
        self.assertIn('Incumbent: the skill without the rule; candidate: the skill with the rule.', report_text)
        listing = self.cli('ledger', '--ledger', ledger).stdout
        self.assertIn("rule SKILL.md, item 'twice when', lines 14-16", listing)
        self.assertIn(': adopt (keep the rule), gate task_outcome', listing)
        self.assertIn(': keep (delete the rule), gate no gate', listing)
        # Nothing in the procedure touches the real skill.
        self.assertEqual((self.skill / 'SKILL.md').read_text(), SKILL_TEXT)


class BriefTests(unittest.TestCase):
    def test_the_brief_attributes_a_repeated_pattern_to_the_example_the_agent_read(self):
        text = propose.brief('harvest-ledger', ['case-1'], ['case-2'], False, 40, 8, False, False, False)
        self.assertIn('| Copied example | The failure repeats a pattern the agent read nearby', text)
        self.assertIn('**Look for a copied example before blaming a missing instruction.**', text)
        for words in ('an existing file, a suppression comment or a legacy workaround', 'correct or delete the example',
                      'ban the pattern with a check', 'clears every existing violation, before any instruction',
                      'keep the skill as it is'):
            self.assertIn(words, ' '.join(text.split()))


if __name__ == '__main__':
    unittest.main()
