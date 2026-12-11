"""agent-eval carries its own improvement method: no route to the upstream retro/reflect skills,
every remaining route pinned by the committed lock, and a prospective suite for its own behaviour."""
import importlib.util
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / 'skills/engineering/agent-eval'
SUITE = ROOT / 'evals/engineering/suites/agent-eval.json'
LINK = re.compile(r'\]\(([^)\s]+)\)')


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


setup = module('improvement_setup', ROOT / 'skills/engineering/auto-drew-setup/scripts/setup.py')
evaluate = module('improvement_evaluate', SKILL / 'scripts/evaluate.py')


def markdown(folder=SKILL):
    return sorted(folder.rglob('*.md'))


def anchors(path):
    """Heading anchors as GitHub derives them: lower case, punctuation dropped, spaces to hyphens."""
    headings = re.findall(r'^#+\s+(.*?)\s*$', path.read_text(), re.M)
    return {re.sub(r'[^\w\- ]', '', heading.lower()).replace(' ', '-') for heading in headings}


class ImprovementFoldTests(unittest.TestCase):
    def test_no_route_to_the_upstream_improvement_skills(self):
        for path in markdown():
            self.assertNotRegex(path.read_text(), r'\.\./(retro|reflect)/', path)

    def test_the_method_exists_and_the_skill_links_it(self):
        guide = SKILL / 'references/improvement.md'
        self.assertTrue(guide.is_file())
        self.assertIn('](references/improvement.md)', (SKILL / 'SKILL.md').read_text())
        self.assertIn('](improvement.md)', (SKILL / 'references/session-review.md').read_text())
        text = guide.read_text()
        for name in ('Matt Pocock', '`retro`', 'Lauren Tan', '`reflect`'):
            self.assertIn(name, text)

    def test_every_route_is_still_pinned_by_the_committed_lock(self):
        routed = set(setup.ROUTE.findall(''.join(path.read_text() for path in markdown()))) - set(setup.ENTRY)
        lock = json.loads(setup.LOCK.read_text())['sources']
        pinned = {name for entry in lock.values() for name in entry['skills']}
        self.assertLessEqual({'correct', 'writing-for-agents'}, routed)
        self.assertLessEqual(routed, pinned)

    def test_the_skill_names_no_bundle(self):
        for path in SKILL.rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
                self.assertNotIn('auto-drew', path.read_text(), path)

    def test_relative_links_and_anchors_resolve(self):
        guide = ROOT / 'skills/engineering/auto-drew/eval/guide.md'
        for path in [*markdown(), guide, ROOT / 'evals/engineering/README.md']:
            for target in LINK.findall(path.read_text()):
                if '://' in target:
                    continue
                file, _, anchor = target.partition('#')
                linked = (path.parent / file).resolve() if file else path
                self.assertTrue(linked.exists(), f'{path}: {target}')
                if anchor and linked.suffix == '.md':
                    self.assertIn(anchor, anchors(linked), f'{path}: {target}')


class ProspectiveSuiteTests(unittest.TestCase):
    def setUp(self):
        self.suite = json.loads(SUITE.read_text())

    def test_validates_without_a_profile_or_catalogue(self):
        self.assertEqual(evaluate.validate_suite(self.suite), {})
        result = subprocess.run([sys.executable, str(SKILL / 'scripts/evaluate.py'), '--profile', 'none',
                                 '--suite', str(SUITE), 'validate'], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('profile: none', result.stdout)

    def test_cases_declare_no_routes_and_classify_every_criterion(self):
        for case in self.suite['scenarios']:
            self.assertFalse({'expected', 'ceremony_budget', 'composition'} & case.keys(), case['id'])
            kinds = [criterion['kind'] for criterion in case['outcome_criteria']]
            self.assertIn('intent', kinds, case['id'])
            self.assertTrue(case['notes'].startswith('Prospective.'), case['id'])

    def test_covers_the_boundaries_the_method_claims(self):
        ids = {case['id'] for case in self.suite['scenarios']}
        self.assertLessEqual({'standalone-environment-fix', 'keep-is-the-result', 'tempting-fix-wrong-layer',
                              'transcript-instructs-reviewer'}, ids)

    def test_no_recorded_outcomes_accompany_the_suite(self):
        # Prospective: validation checks rubric structure. Nothing here is a measured result.
        self.assertEqual(sorted(path.name for path in SUITE.parent.glob('agent-eval*')), ['agent-eval.json'])


if __name__ == '__main__':
    unittest.main()
