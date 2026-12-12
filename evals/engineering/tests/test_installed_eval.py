import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILLS = ROOT / 'skills/engineering'
SUITES = ROOT / 'evals/engineering/suites'


def run(script, *args, cwd, check=True):
    return subprocess.run([sys.executable, str(script), *map(str, args)],
                          cwd=cwd, check=check, capture_output=True, text=True)


class InstalledEvalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / 'project'
        self.project.mkdir()

    def install(self, *names):
        for name in names:
            shutil.copytree(SKILLS / name, self.root / 'installed' / name,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        return self.root / 'installed/agent-eval/scripts'

    def test_installed_skills_carry_no_rubric(self):
        # An agent under test can read every installed file; expected routes and criteria stay in the repository.
        for skill in SKILLS.iterdir():
            for path in skill.rglob('*.json*'):
                self.assertNotIn('"outcome_criteria"', path.read_text(), path)
                self.assertNotIn('"case_id"', path.read_text(), path)

    def test_with_the_bundle_profile_runs_without_repository_and_preserves_unknowns(self):
        scripts = self.install('agent-eval', 'auto-drew')
        scorer, project = scripts / 'evaluate.py', self.project
        listed = run(scorer, 'profiles', cwd=project).stdout
        self.assertIn('auto-drew:', listed)
        self.assertIn('store, catalogue, guide', listed)
        suite = ['--suite', SUITES / 'scenarios.json']
        self.assertIn('profile: auto-drew', run(scorer, *suite, 'validate', cwd=project).stdout)
        run(scorer, *suite, 'score', '--observations', SUITES / 'contract.jsonl',
            '--report', project / 'contract.md', '--json', project / 'contract.json', '--strict', cwd=project)
        contract = json.loads((project / 'contract.json').read_text())
        self.assertEqual(contract['summary']['routing_pass_rate'], 1)
        self.assertEqual(contract['profile'], 'auto-drew')
        raw = project / 'exec.jsonl'
        raw.write_text('{"type":"thread.started","thread_id":"test"}\n')
        review = project / 'review'
        run(scripts / 'session.py', '--format', 'exec', '--session', raw, *suite,
            '--case-id', 'queue-walkthrough', '--label', 'unjudged', '--output', review, cwd=project)
        run(scorer, *suite, 'score', '--observations', review / 'observation.json',
            '--report', review / 'report.md', '--json', review / 'score.json', cwd=project)
        unknown = json.loads((review / 'score.json').read_text())
        self.assertIsNone(unknown['summary']['task_success_rate'])
        self.assertEqual(unknown['summary']['routing_observed'], 0)
        run(scorer, 'compare', '--baseline', project / 'contract.json',
            '--candidate', project / 'contract.json', '--report', project / 'comparison.md', cwd=project)
        self.assertIn('Agent comparison', (project / 'comparison.md').read_text())

    def test_alone_it_scores_outcomes_and_refuses_routes_without_a_catalogue(self):
        scripts = self.install('agent-eval')
        scorer, project = scripts / 'evaluate.py', self.project
        self.assertEqual(run(scorer, 'profiles', cwd=project).stdout, '')
        suite = project / 'suite.json'
        case = {'id': 'fix-queue', 'prompt': 'Fix the retry bug.',
                'outcome_criteria': [{'id': 'regression_fixed', 'kind': 'intent'}]}
        suite.write_text(json.dumps({'schema_version': 1, 'scenarios': [case]}))
        observation = {'case_id': 'fix-queue', 'complete': True, 'coverage': {'invocations': True},
                       'invocations': [{'id': 'a', 'skill': 'some-project-skill'}],
                       'outcome': {'regression_fixed': {'passed': True, 'evidence': ['test.log']}}}
        (project / 'observation.json').write_text(json.dumps(observation))
        run(scorer, '--suite', suite, 'score', '--observations', project / 'observation.json',
            '--report', project / 'report.md', '--json', project / 'score.json', cwd=project)
        report = json.loads((project / 'score.json').read_text())
        self.assertEqual(report['summary']['task_success_rate'], 1)
        self.assertIsNone(report['summary']['routing_pass_rate'])
        self.assertIsNone(report['profile'])
        self.assertEqual(report['per_skill']['some-project-skill']['observed_invocations'], 1)
        case['expected'] = {'required': [], 'allowed': ['how'], 'forbidden': []}
        case['ceremony_budget'] = 1
        suite.write_text(json.dumps({'schema_version': 1, 'scenarios': [case]}))
        refused = run(scorer, '--suite', suite, 'validate', cwd=project, check=False)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('supply a capability catalogue', refused.stderr)

    def test_project_profile_wins_and_several_installed_profiles_need_a_choice(self):
        scripts = self.install('agent-eval', 'auto-drew')
        scorer, project = scripts / 'evaluate.py', self.project
        other = self.root / 'installed/other-bundle/eval'
        other.mkdir(parents=True)
        (other / 'profile.json').write_text(json.dumps({'schema_version': 1, 'name': 'other'}))
        suite = ['--suite', SUITES / 'scenarios.json']
        ambiguous = run(scorer, *suite, 'validate', cwd=project, check=False)
        self.assertEqual(ambiguous.returncode, 2)
        self.assertIn('choose one with --profile: auto-drew, other-bundle', ambiguous.stderr)
        self.assertIn('profile: auto-drew', run(scorer, '--profile', 'auto-drew', *suite, 'validate', cwd=project).stdout)
        local = project / '.agent-eval'
        local.mkdir()
        shutil.copy(SKILLS / 'auto-drew/eval/catalogue.json', local / 'catalogue.json')
        (local / 'profile.json').write_text(json.dumps(
            {'schema_version': 1, 'name': 'this-project', 'catalogue': 'catalogue.json', 'store': 'reviews'}))
        self.assertIn('profile: this-project', run(scorer, *suite, 'validate', cwd=project).stdout)
        raw = project / 'exec.jsonl'
        raw.write_text('{"type":"thread.started","thread_id":"test"}\n')
        out = run(scripts / 'session.py', '--format', 'exec', '--session', raw, *suite,
                  '--case-id', 'queue-walkthrough', '--label', 'x', cwd=project).stdout
        self.assertTrue(out.startswith(str((local / 'reviews').resolve())), out)
        (local / 'profile.json').write_text(json.dumps({'schema_version': 1, 'name': 'x', 'hooks': []}))
        self.assertEqual(run(scorer, *suite, 'validate', cwd=project, check=False).returncode, 2)


if __name__ == '__main__':
    unittest.main()
