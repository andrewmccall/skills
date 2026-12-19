"""The weekly cycle: a proposal-only digest from the store, what it may run, its budget, its state, and the schedule
entries it prints. Also the upstream-watch PR section built from the same lock comparison.

Every store, repository, skill and lock here is synthetic and temporary. No agent is launched: where a probe would
run, a stand-in records the command and writes the report a probe would.
"""
import datetime
import hashlib
import importlib.util
import io
import json
import os
import plistlib
import shlex
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / 'skills/engineering/agent-eval/scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('cycle', SCRIPTS / 'cycle.py')
cycle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cycle)
import evaluate  # noqa: E402
import session  # noqa: E402

ablation_spec = importlib.util.spec_from_file_location('upstream_ablation', ROOT / 'scripts/upstream-ablation.py')
upstream_ablation = importlib.util.module_from_spec(ablation_spec)
ablation_spec.loader.exec_module(upstream_ablation)

NOW = datetime.datetime(2026, 12, 14, 9, 0, tzinfo=datetime.timezone.utc)
SUITE = {'schema_version': 1, 'scenarios': [
    {'id': 'c1', 'prompt': 'Fix the retry bug.', 'status': 'active', 'outcome_criteria': [{'id': 'works', 'kind': 'intent'}]},
    {'id': 'c2', 'prompt': 'Add an export.', 'status': 'active', 'outcome_criteria': [{'id': 'opens', 'kind': 'intent'}]}]}
QUERIES = [{'id': 'q1', 'query': 'Review this session for me', 'should_trigger': True},
           {'id': 'q2', 'query': 'Rename this variable', 'should_trigger': False}]


def iso(at):
    return at.isoformat()


def git(repo, *args, day=None):
    env = dict(os.environ)
    if day is not None:
        stamp = iso(NOW - datetime.timedelta(days=day))
        env.update(GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
    return subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                           '-c', 'commit.gpgsign=false', *args], check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


def tree(root):
    """Every file under root with its bytes' digest: what a plan must leave unchanged."""
    if not root.exists():
        return {}
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}


def skill(root, name, text='Use for reviews.'):
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: {text}\n---\n\n# {name}\n\nBody.\n')
    return folder


def lock(skills):
    return {'sources': {'example/skills': {'commit': 'c' * 40, 'skills': {
        name: {'path': f'skills/{name}', 'computedHash': digest} for name, digest in skills.items()}}}}


class Stub:
    """Stands in for subprocess.run: records every command; a probe writes the report a real one would."""

    def __init__(self, real=False):
        self.calls, self.real = [], real

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        if 'probe' in argv:
            output = Path(argv[argv.index('--output') + 1])
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps({'summary': {'recall': 1.0}, 'cost': {'runs': 2}}))
            return subprocess.CompletedProcess(argv, 0, '', '')
        if self.real:
            return subprocess.run(argv, **kwargs)
        return subprocess.CompletedProcess(argv, 0, '[]', '')


class CycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.store = self.root / 'store'
        self.store.mkdir()
        self.skills = self.root / 'skills'
        skill(self.skills, 'alpha')
        skill(self.skills, 'beta', 'Use for exports.')
        self.queries = self.root / 'private'
        self.queries.mkdir()
        for name in ('alpha', 'beta'):
            (self.queries / f'{name}.json').write_text(json.dumps(QUERIES))
        self.lock = self.root / 'upstreams.lock.json'
        self.lock.write_text(json.dumps(lock({'one': '1' * 64, 'two': '2' * 64})))

    def args(self, *extra, command='weekly', now=NOW):
        parsed = cycle.build_parser().parse_args(['--profile', 'none', '--store', str(self.store), command,
                                                  '--now', iso(now), *extra])
        parsed.dry_run = parsed.dry_run or parsed.command == 'plan'
        cycle.validate_weekly(parsed)
        return parsed

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = cycle.main(list(argv))
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue(), err.getvalue()

    # --- fixtures in the store ----------------------------------------------------------------------------------

    def repository(self):
        repo = self.root / 'project'
        repo.mkdir()
        git(repo, 'init', '-q', '-b', 'main')
        (repo / 'README').write_text('start\n')
        git(repo, 'add', '-A')
        git(repo, 'commit', '-qm', 'chore: start', day=45)  # blame marks a root commit's lines as a boundary
        (repo / 'app.py').write_text(''.join(f'line {i}\n' for i in range(6)))
        git(repo, 'add', '-A')
        git(repo, 'commit', '-qm', 'feat: add app', day=40)
        feat = git(repo, 'rev-parse', 'HEAD')
        (repo / 'app.py').write_text('line 0\nfixed\nfixed\nfixed\nline 4\nline 5\n')
        git(repo, 'commit', '-qam', 'fix: correct app', day=35)
        return repo, feat

    def task(self, name, project, merge=None, rework=False):
        run = self.store / 'project-1234' / name / 'review-1'
        run.mkdir(parents=True)
        (run / 'score.json').write_text(json.dumps({'summary': {}}))
        (run / 'evidence.json').write_text(json.dumps({'project': str(project)}))
        if merge is not None:
            (run.parent / 'merge.json').write_text(json.dumps(merge))
        if rework:
            (run.parent / 'rescore-1').mkdir()
            (run.parent / 'rescore-1' / 'rework.json').write_text('{}')
        return run.parent

    def index(self, session_id, recorded):
        path = self.root / f'{session_id}.jsonl'
        path.write_text('{}\n')
        entry = {'schema_version': 1, 'id': session_id[:12], 'recorded_at': iso(recorded), 'host': 'codex',
                 'format': 'rollout', 'session_id': session_id, 'path': str(path), 'cwd': str(self.root),
                 'project': str(self.root / 'project'), 'project_id': 'project-1234', 'event': 'session_end',
                 'present': True, 'size': 3, 'sha256': None}
        with (self.store / 'sessions.jsonl').open('a') as stream:
            stream.write(json.dumps(entry) + '\n')

    def ledger(self):
        report = self.root / 'baseline-score.json'
        report.write_text(json.dumps({'cases': [{'id': 'c1', 'outcome': True, 'unusable': None}] * 3}))
        rule = {'skill': 'alpha', 'surface': 'body', 'held_out': 'all'}
        lines = [{'schema_version': 1, 'type': 'registration', 'recorded_at': iso(NOW - datetime.timedelta(days=30)),
                  'proposal_sha256': 'a' * 64, 'skill': 'alpha', 'surface': 'body', 'decision_rule': rule},
                 {'schema_version': 1, 'type': 'registration', 'recorded_at': iso(NOW - datetime.timedelta(days=20)),
                  'proposal_sha256': 'b' * 64, 'skill': 'beta', 'surface': 'description', 'decision_rule': rule},
                 {'schema_version': 1, 'type': 'verdict', 'recorded_at': iso(NOW - datetime.timedelta(days=2)),
                  'proposal_sha256': 'b' * 64, 'skill': 'beta', 'surface': 'description', 'verdict': 'keep',
                  'action': 'keep the current version', 'gate': 'no gate',
                  'reports': {'baseline': {'path': str(report), 'sha256': hashlib.sha256(report.read_bytes()).hexdigest()},
                              'candidate': None, 'noise_baseline': None}}]
        (self.store / 'ledger.jsonl').write_text(''.join(json.dumps(line) + '\n' for line in lines))

    def probes(self, flip, days_old):
        packet = self.store / 'project-1234' / 'blind' / 'unpacked'
        packet.mkdir(parents=True)
        path = packet / 'probes.json'
        path.write_text(json.dumps({'schema_version': 1, 'case_id': 'c1', 'controls': [], 'duplicates': [],
                                    'controls_wrong': 0, 'controls_unjudged': 0, 'judge_flip_rate': flip}))
        stamp = (NOW - datetime.timedelta(days=days_old)).timestamp()
        os.utime(path, (stamp, stamp))

    def full_store(self):
        repo, feat = self.repository()
        project = session.project_identity(repo)
        self.task('due', project, {'repository': str(repo), 'commit': feat, 'merged_at': iso(NOW - datetime.timedelta(days=40))})
        self.task('unrecorded', project)
        self.task('wrong-repo', project, {'repository': str(self.root), 'commit': feat, 'merged_at': '2026-11-01'})
        self.task('bad-commit', project, {'repository': str(repo), 'commit': '0' * 40, 'merged_at': '2026-11-01'})
        self.task('recent', project, {'repository': str(repo), 'commit': feat, 'merged_at': iso(NOW - datetime.timedelta(days=3))})
        self.task('done', project, rework=True)
        self.index('session-new-1', NOW - datetime.timedelta(days=1))
        self.index('session-old-1', NOW - datetime.timedelta(days=30))
        self.suite = self.root / 'suite.json'
        self.suite.write_text(json.dumps(SUITE))
        self.ledger()
        self.probes(0.5, days_old=3)
        return repo

    # --- tests ---------------------------------------------------------------------------------------------------

    def test_plan_writes_nothing_and_runs_nothing(self):
        self.full_store()
        before, skill_before = tree(self.root), tree(SCRIPTS)
        stub = Stub()
        digest = cycle.weekly(self.args('--suite', str(self.suite), '--skills', str(self.skills), '--lock', str(self.lock),
                                        '--probe-queries', f"alpha={self.queries / 'alpha.json'}", command='plan'),
                              execute=stub)
        self.assertEqual(stub.calls, [])
        self.assertTrue(digest['dry_run'])
        self.assertTrue(all(not command['ran'] for command in digest['commands']))
        self.assertEqual(tree(self.root), before)
        self.assertEqual(tree(SCRIPTS), skill_before, 'importing a sibling script left a cache in the skill')
        self.assertFalse((self.store / 'cycles').exists())
        # The plan still says what weekly would do.
        steps = [command['step'] for command in digest['commands']]
        self.assertEqual(steps[:2], ['sessions', 'rework'])
        self.assertIn('screen', steps)
        code, out, _ = self.run_cli('--profile', 'none', '--store', str(self.store), 'plan', '--now', iso(NOW))
        self.assertEqual(code, 0)
        self.assertIn('# Weekly cycle, 2026-12-14 (plan)', out)
        self.assertEqual(tree(self.root), before)

    def test_digest_reports_every_section(self):
        self.full_store()
        digest = cycle.weekly(self.args('--suite', str(self.suite), '--skills', str(self.skills), '--lock', str(self.lock),
                                        '--probe-queries', f"alpha={self.queries / 'alpha.json'}"))
        folder = self.store / 'cycles' / '2026-12-14'
        self.assertEqual(Path(digest['cycle_dir']), folder)
        text = (folder / 'digest.md').read_text()
        stored = json.loads((folder / 'digest.json').read_text())
        sections = stored['sections']
        self.assertEqual(oct((folder / 'digest.json').stat().st_mode & 0o777), '0o600')

        # Sessions: only the new unreviewed one, listed for the owner.
        self.assertEqual(sections['sessions']['status'], 'ran')
        self.assertEqual([row['id'] for row in sections['sessions']['sessions']], ['session-new-'])
        self.assertIn('session-new-', text)
        self.assertNotIn('session-old-', text)

        # Rework: run where merge.json is valid and due; listed, refused or not yet due otherwise.
        rework = sections['rework']
        self.assertEqual([item['task'] for item in rework['ran']], ['project-1234/due'])
        self.assertEqual(rework['ran'][0]['status'], 'ran')
        self.assertEqual(rework['ran'][0]['summary']['reworked'], 1)
        self.assertTrue(Path(rework['ran'][0]['output']).is_file())
        self.assertEqual([item['task'] for item in rework['listed']], ['project-1234/unrecorded'])
        self.assertIn('--commit \'<merge-sha>\'', rework['listed'][0]['command'])
        refused = {item['task']: item['why'] for item in rework['refused']}
        self.assertIn('is not the reviewed project', refused['project-1234/wrong-repo'])
        self.assertIn('does not resolve', refused['project-1234/bad-commit'])
        self.assertEqual([item['task'] for item in rework['not_due']], ['project-1234/recent'])
        self.assertNotIn('project-1234/done', json.dumps(rework))
        self.assertIn('## Rework rescore', text)

        # Saturation: the ledger's verdict cites a report where c1 passed three times.
        self.assertEqual(sections['saturation']['status'], 'ran')
        self.assertEqual(sections['saturation']['saturated'], [{'case': 'c1', 'runs': 3}])
        self.assertIn('c1 (3 runs)', text)

        # Judge: a recent packet with a high flip rate earns a reminder.
        self.assertEqual(sections['judge']['status'], 'reminder')
        self.assertIn('flip rate 0.50', text)

        # Triggers: both skills are new, so both are screened; a probe is listed, not run.
        triggers = sections['triggers']
        self.assertEqual(sorted(item['skill'] for item in triggers['changed']), ['alpha', 'beta'])
        self.assertEqual(triggers['screen']['status'], 'ran')
        self.assertTrue((folder / 'screen.json').is_file())
        probes = {item['skill']: item for item in triggers['probes']}
        self.assertEqual(probes['alpha']['status'], 'listed')
        self.assertEqual(probes['alpha']['launches'], 6)
        self.assertEqual(probes['beta']['status'], 'no query file')

        # Upstream: the first sight of a lock outside Git is a baseline.
        self.assertEqual(sections['upstream']['status'], 'baseline')

        # Ledger: one open proposal, one decision since the last cycle.
        self.assertEqual([item['proposal'] for item in sections['ledger']['open']], ['a' * 12])
        self.assertEqual([item['verdict'] for item in sections['ledger']['decided_since']], ['keep'])

        # Proposer: off unless asked.
        self.assertEqual(sections['proposer']['status'], 'off')
        self.assertEqual(stored['launches'], {'max_runs': None, 'used': 0})
        for title in ('Sessions to pick from', 'Saturation and retirement candidates', 'Judge recheck',
                      'Trigger and cost check', 'Upstream lock changes', 'Ledger', 'Proposer packet', 'Commands'):
            self.assertIn(f'## {title}', text)
        self.assertIn('Proposal-only', text)

    def test_nothing_launches_without_the_flags(self):
        stub = Stub(real=True)
        self.assertFalse((self.store / 'cycles').exists())
        digest = cycle.weekly(self.args('--skills', str(self.skills),
                                        '--probe-queries', f"alpha={self.queries / 'alpha.json'}",
                                        '--probe-queries', f"beta={self.queries / 'beta.json'}"), execute=stub)
        self.assertFalse(any('probe' in call for call in stub.calls))
        self.assertTrue(all(command['launches'] == 0 for command in digest['commands'] if command['ran']))
        self.assertEqual({item['status'] for item in digest['sections']['triggers']['probes']}, {'listed'})
        self.assertEqual(digest['launches']['used'], 0)
        # --run-probes alone is refused before anything runs.
        code, _, err = self.run_cli('--profile', 'none', '--store', str(self.store), 'weekly', '--run-probes',
                                    '--probe-host', 'codex', '--skills', str(self.skills))
        self.assertEqual(code, 2)
        self.assertIn('--max-runs', err)
        self.assertEqual(sorted(path.name for path in (self.store / 'cycles').iterdir()), ['2026-12-14', 'state.json'])

    def test_probes_stop_at_the_run_budget(self):
        stub = Stub(real=True)
        # Each probe is 2 queries x 2 runs = 4 launches; a budget of 5 admits one.
        digest = cycle.weekly(self.args('--skills', str(self.skills), '--run-probes', '--probe-host', 'claude-code',
                                        '--max-runs', '5', '--probe-runs', '2', '--probe-host-arg=--max-budget-usd',
                                        '--probe-host-arg', '0.30',
                                        '--probe-queries', f"alpha={self.queries / 'alpha.json'}",
                                        '--probe-queries', f"beta={self.queries / 'beta.json'}"), execute=stub)
        probes = {item['skill']: item for item in digest['sections']['triggers']['probes']}
        self.assertEqual(probes['alpha']['status'], 'ran')
        self.assertEqual(probes['beta']['status'], 'over budget')
        self.assertEqual(digest['launches'], {'max_runs': 5, 'used': 4})
        launched = [call for call in stub.calls if 'probe' in call]
        self.assertEqual(len(launched), 1)
        self.assertEqual(launched[0][-3:], ['--', '--max-budget-usd', '0.30'])
        self.assertIn('--host', launched[0])

    def test_store_pile_up_section_reuses_store_usage_and_deletes_nothing(self):
        project = self.root / 'project'
        self.task('scored', project)
        for name in ('open-1', 'open-2'):
            (self.store / 'project-1234' / name).mkdir(parents=True)
            (self.store / 'project-1234' / name / 'history.jsonl').write_text('{}\n')
        before = tree(self.store)
        digest = cycle.weekly(self.args('--warn-unevaluated', '2'))
        section = digest['sections']['store']
        self.assertEqual(section['status'], 'reminder')
        self.assertEqual(section['piled_up'], ['project-1234'])
        self.assertEqual(section['projects'][0]['tasks'], 3)
        self.assertEqual(section['projects'][0]['unevaluated'], 2)
        self.assertIn('store.py', section['command'])
        self.assertIn('usage --json', section['command'])
        self.assertIn('store', [command['step'] for command in digest['commands'] if command['ran']])
        text = (Path(digest['cycle_dir']) / 'digest.md').read_text()
        self.assertIn('## Store pile-up', text)
        self.assertIn('2 tasks have no evaluation', text)
        self.assertIn('suggest an agent-eval review', text)
        self.assertEqual({k: v for k, v in tree(self.store).items() if not k.startswith('cycles')}, before)
        # Below the threshold the section is quiet; in a plan it is only planned.
        quiet = cycle.weekly(self.args('--warn-unevaluated', '3', now=NOW + datetime.timedelta(days=7)))
        self.assertEqual((quiet['sections']['store']['status'], quiet['sections']['store']['piled_up']), ('ok', []))
        plan = cycle.weekly(self.args(command='plan'), execute=Stub())
        self.assertEqual(plan['sections']['store']['status'], 'planned')
        code, _, err = self.run_cli('--profile', 'none', '--store', str(self.store), 'weekly', '--warn-mb', '0')
        self.assertEqual(code, 2)
        self.assertIn('positive', err)

    def test_children_never_get_github_tokens(self):
        stub = Stub()
        runner = cycle.Runner(self.root / 'cycle', False, stub, {'GH_TOKEN': 'x', 'GITHUB_TOKEN': 'y', 'PATH': '/bin'})
        seen = []
        stub_env = lambda argv, **kwargs: seen.append(kwargs['env']) or subprocess.CompletedProcess(argv, 0, '', '')
        runner.execute = stub_env
        runner.run('step', ['true'])
        self.assertEqual(seen, [{'PATH': '/bin'}])

    def test_state_carries_from_one_cycle_to_the_next(self):
        first = cycle.weekly(self.args('--skills', str(self.skills), '--lock', str(self.lock)), execute=Stub(real=True))
        state = json.loads((self.store / 'cycles' / 'state.json').read_text())
        self.assertEqual(state['last_cycle_at'], iso(NOW))
        self.assertEqual(first['since_basis'], 'no earlier cycle: the last 7 days')
        self.assertEqual(first['sections']['upstream']['status'], 'baseline')

        # A week later: one skill and the lock changed, one new session arrived.
        later = NOW + datetime.timedelta(days=7)
        skill(self.skills, 'alpha', 'Use for reviews of saved sessions.')
        self.lock.write_text(json.dumps(lock({'one': '1' * 64, 'two': '9' * 64, 'three': '3' * 64})))
        self.index('session-second', later - datetime.timedelta(hours=1))
        stub = Stub(real=True)
        second = cycle.weekly(self.args('--skills', str(self.skills), '--lock', str(self.lock), now=later), execute=stub)
        self.assertEqual(second['since'], iso(NOW))
        self.assertEqual(second['since_basis'], 'the last cycle')
        listing = next(call for call in stub.calls if 'list' in call)
        self.assertEqual(listing[listing.index('--since') + 1], iso(NOW))
        self.assertEqual([item['skill'] for item in second['sections']['triggers']['changed']], ['alpha'])
        upstream = second['sections']['upstream']
        self.assertEqual(upstream['status'], 'changed')
        self.assertEqual({(c['skill'], c['change']) for c in upstream['changes']}, {('two', 'changed'), ('three', 'added')})
        for change in upstream['changes']:
            proposal = json.loads(Path(change['draft_proposal']).read_text())
            self.assertEqual(evaluate.validate_proposal(proposal), 0)
            self.assertEqual(proposal['decision_rule']['roles'], 'external_skill')
        self.assertFalse((self.store / 'ledger.jsonl').exists(), 'a draft proposal must not be registered')
        self.assertTrue(Path(second['cycle_dir']).name.startswith('2026-12-21'))

        # A third run the same day gets its own directory; nothing changed since.
        third = cycle.weekly(self.args('--skills', str(self.skills), '--lock', str(self.lock), now=later), execute=Stub(real=True))
        self.assertEqual(Path(third['cycle_dir']).name, '2026-12-21-2')
        self.assertEqual(third['sections']['triggers']['status'], 'nothing changed')
        self.assertEqual(third['sections']['upstream']['status'], 'unchanged')

    def test_lock_in_git_is_compared_with_its_version_before_the_window(self):
        repo = self.root / 'checkout'
        repo.mkdir()
        git(repo, 'init', '-q', '-b', 'main')
        path = repo / 'upstreams.lock.json'
        path.write_text(json.dumps(lock({'one': '1' * 64})))
        git(repo, 'add', '-A')
        git(repo, 'commit', '-qm', 'lock', day=20)
        path.write_text(json.dumps(lock({'one': '4' * 64})))
        git(repo, 'commit', '-qam', 'move', day=2)
        digest = cycle.weekly(self.args('--lock', str(path), command='plan'), execute=Stub())
        upstream = digest['sections']['upstream']
        self.assertEqual(upstream['status'], 'changed')
        self.assertIn('the lock in Git at', upstream['basis'])
        self.assertEqual([c['skill'] for c in upstream['changes']], ['one'])

    def test_proposer_packet_degrades_and_refuses(self):
        code, _, err = self.run_cli('--profile', 'none', '--store', str(self.store), 'weekly', '--proposer-packet')
        self.assertEqual(code, 2)
        self.assertIn('--proposer-skill', err)
        self.assertFalse((self.store / 'cycles').exists())
        suite = self.root / 'suite.json'
        suite.write_text(json.dumps(SUITE))
        digest = cycle.weekly(self.args('--proposer-packet', '--proposer-skill', str(self.skills / 'alpha'),
                                        '--proposer-suite', str(suite)), execute=Stub())
        proposer = digest['sections']['proposer']
        if (SCRIPTS / 'propose.py').is_file():
            self.assertIn(proposer['status'], {'skipped', 'ran', 'error'})
        else:
            self.assertEqual(proposer['status'], 'unavailable')
            self.assertIn('propose.py is not installed', proposer['why'])
            self.assertIn('propose.py is not installed', (Path(digest['cycle_dir']) / 'digest.md').read_text())
        argv = cycle.proposer_argv(self.store, None, 'skill', 'suite', 'split', 'out', 'ledger')
        self.assertEqual(argv[argv.index('pack'):], ['pack', '--skill', 'skill', '--suite', 'suite', '--split', 'split',
                                                     '--output', 'out', '--ledger', 'ledger'])

    def test_print_schedule_for_each_kind_installs_nothing(self):
        before = tree(self.root)
        extra = ['--', '--skills', str(self.skills)]
        base = ['--profile', 'none', '--store', str(self.store), 'print-schedule']
        code, out, _ = self.run_cli(*base, '--kind', 'cron', *extra)
        self.assertEqual(code, 0)
        line = [row for row in out.splitlines() if row and not row.startswith('#')]
        self.assertEqual(len(line), 1)
        fields = line[0].split(' ', 5)
        self.assertEqual(fields[:5], ['17', '7', '*', '*', '1'])
        command = shlex.split(fields[5].split(' >> ')[0])
        self.assertTrue(Path(command[0]).is_absolute())
        self.assertEqual(command[2], str(SCRIPTS / 'cycle.py'))
        self.assertEqual(command[3:], ['--profile', 'none', '--store', str(self.store), 'weekly', '--skills', str(self.skills)])
        self.assertIn(str(self.store / 'cycles' / 'schedule.log'), line[0])

        code, out, _ = self.run_cli(*base, '--kind', 'launchd', '--weekday', '3', '--hour', '22', '--minute', '5', *extra)
        self.assertEqual(code, 0)
        plist = plistlib.loads(out.encode())
        self.assertEqual(plist['StartCalendarInterval'], {'Weekday': 3, 'Hour': 22, 'Minute': 5})
        self.assertEqual(plist['ProgramArguments'][2], str(SCRIPTS / 'cycle.py'))
        self.assertEqual(plist['Label'], cycle.LABEL)

        code, out, _ = self.run_cli(*base, '--kind', 'systemd', *extra)
        self.assertEqual(code, 0)
        self.assertIn('OnCalendar=Mon *-*-* 07:17:00', out)
        self.assertIn('Persistent=true', out)
        self.assertIn('Type=oneshot', out)
        exec_line = next(row for row in out.splitlines() if row.startswith('ExecStart='))
        self.assertIn(str(SCRIPTS / 'cycle.py'), exec_line)

        # Relative paths and a plan are refused: a scheduler starts elsewhere, and a plan writes no digest.
        code, _, err = self.run_cli(*base, '--kind', 'cron', '--', '--skills', 'relative/skills')
        self.assertEqual(code, 2)
        self.assertIn('absolute paths', err)
        code, _, err = self.run_cli(*base, '--kind', 'cron', '--', '--dry-run')
        self.assertEqual(code, 2)
        self.assertEqual(tree(self.root), before)
        self.assertFalse((self.store / 'cycles').exists())

    def test_systemd_escapes_specifiers(self):
        args = cycle.build_parser().parse_args(['--profile', 'none', '--store', str(self.store), 'print-schedule',
                                                '--kind', 'systemd'])
        out = cycle.print_schedule(args, ['--suite', '/tmp/a b$c%d/suite.json'], cycle.build_parser())
        self.assertIn('"/tmp/a b$$c%%d/suite.json"', out)


class UpstreamAblationTests(unittest.TestCase):
    """The upstream-watch PR section: the same lock comparison, run on GitHub with no agent and no model."""

    def test_lock_changes(self):
        old = lock({'kept': '1' * 64, 'moved': '2' * 64, 'gone': '3' * 64})
        new = lock({'kept': '1' * 64, 'moved': '5' * 64, 'fresh': '4' * 64})
        new['sources']['example/skills']['commit'] = 'd' * 40
        changes = {(c['skill'], c['change']) for c in cycle.lock_changes(old, new)}
        self.assertEqual(changes, {('moved', 'changed'), ('fresh', 'added'), ('gone', 'removed')})
        # Without a content hash, a moved commit may have changed the skill.
        bare = lambda commit: {'sources': {'s': {'commit': commit, 'skills': {'x': {'path': 'x'}}}}}
        self.assertEqual([c['change'] for c in cycle.lock_changes(bare('a'), bare('b'))], ['changed'])
        self.assertEqual(cycle.lock_changes(bare('a'), bare('a')), [])

    def test_section_lists_skills_and_a_local_ablation(self):
        old = lock({'moved': '2' * 64, 'gone': '3' * 64})
        new = lock({'moved': '5' * 64})
        text = upstream_ablation.section(old, new)
        self.assertIn('runs no agent and calls no model', text)
        self.assertIn('`moved` | changed', text)
        self.assertIn('`gone` | removed', text)
        self.assertIn('evaluate.py register', text)
        self.assertIn('--noise-baseline', text)
        self.assertIn('external_skill', text)
        self.assertIn('probe the triggering of the skills that remain', text)
        self.assertEqual(upstream_ablation.section(old, old).strip().splitlines()[-1], 'No external skill changed in the lock.')

    def test_body_stays_under_the_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            base, new, body = (Path(folder) / name for name in ('base.json', 'new.json', 'body.md'))
            base.write_text(json.dumps(lock({'moved': '2' * 64})))
            new.write_text(json.dumps(lock({'moved': '5' * 64})))
            body.write_text('x' * 64300)
            subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/upstream-ablation.py'), '--base', str(base),
                            '--lock', str(new), '--body', str(body)], check=True, env={'PATH': os.environ['PATH']})
            text = body.read_text()
            self.assertLessEqual(len(text), upstream_ablation.BODY_LIMIT)
            self.assertIn('`moved` (changed)', text)
            body.write_text('short\n')
            subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/upstream-ablation.py'), '--base', str(base),
                            '--lock', str(new), '--body', str(body)], check=True)
            self.assertIn('evaluate.py compare', body.read_text())

    def test_workflow_runs_the_section_without_a_token(self):
        workflow = (ROOT / '.github/workflows/upstream-watch.yml').read_text()
        step = workflow[workflow.index('upstream-ablation.py') - 400:workflow.index('upstream-ablation.py') + 200]
        self.assertIn("GH_TOKEN: ''", step)
        self.assertIn('--body "$RUNNER_TEMP/body.md"', step)
        command = step.split('run:')[1].splitlines()[0]
        for cli in ('claude', 'codex', 'copilot'):
            self.assertNotIn(cli, command)


if __name__ == '__main__':
    unittest.main()
