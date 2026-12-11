import datetime
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / 'skills/engineering/agent-eval/scripts/rework.py'
spec = importlib.util.spec_from_file_location('rework', SCRIPT)
rework = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rework)
START = datetime.datetime(2026, 1, 1, 12, tzinfo=datetime.timezone.utc)


class ReworkTests(unittest.TestCase):
    """A tiny repository: feat A is rewritten by a fix in its window, feat B only after it."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.git('init', '-q', '-b', 'main')
        self.commit(0, 'chore: init', {'README.md': 'readme\n'})
        self.a = self.commit(1, 'feat: add app', {'app.py': ''.join(f'app {i}\n' for i in range(6)),
                                                  'guide.md': 'one\ntwo\nthree\n'})
        self.b = self.commit(2, 'feat: add other', {'other.py': ''.join(f'other {i}\n' for i in range(4))})
        self.commit(3, 'fix: correct app', {'app.py': 'app 0\nfixed\nfixed\nfixed\napp 4\napp 5\n',
                                            'guide.md': 'uno\ndos\ntres\n'})
        self.commit(4, 'docs: notes', {'docs/notes.md': 'notes\n'})
        self.commit(5, 'fix(app): small touch', {'app.py': 'app 0\nfixed\nfixed\nfixed\nagain\nagain\n'})
        self.commit(30, 'fix: late other fix', {'other.py': 'x\nx\nx\nother 3\n'})

    def git(self, *args, day=0):
        stamp = (START + datetime.timedelta(days=day)).isoformat()
        env = {**os.environ, 'GIT_AUTHOR_DATE': stamp, 'GIT_COMMITTER_DATE': stamp}
        return subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Test', '-c', 'user.email=t@example.com',
                               '-c', 'commit.gpgsign=false', *args], check=True, capture_output=True, text=True,
                              env=env).stdout.strip()

    def commit(self, day, subject, files):
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git('add', '-A')
        self.git('commit', '-qm', subject, day=day)
        return self.git('rev-parse', 'HEAD')

    def row(self, result, commit):
        return next(r for r in result['commits'] if r['hash'] == commit)

    def test_fix_within_window_reworks_target_and_ignores_excluded_paths(self):
        result = rework.rework(self.repo, 14, targets=[self.a, self.b], as_of=START + datetime.timedelta(days=60))
        a, b = self.row(result, self.a), self.row(result, self.b)
        self.assertTrue(a['reworked'])
        self.assertEqual([(f['subject'], f['lines']) for f in a['fixes']],
                         [('fix: correct app', 3), ('fix(app): small touch', 2)])
        self.assertFalse(b['reworked'], 'a fix after the window is not rework')
        self.assertEqual(b['fixes'], [])
        self.assertEqual(result['summary'], {'targets': 2, 'reworked': 1, 'window_complete': 2, 'rework_share': 0.5})

    def test_fewer_lines_than_threshold_is_listed_but_not_rework(self):
        result = rework.rework(self.repo, 14, targets=[self.a], min_lines=4, as_of=START + datetime.timedelta(days=60))
        self.assertFalse(self.row(result, self.a)['reworked'])
        self.assertEqual(len(self.row(result, self.a)['fixes']), 2)

    def test_open_window_is_right_censored(self):
        result = rework.rework(self.repo, 14, targets=[self.a, self.b], as_of=START + datetime.timedelta(days=15.5))
        self.assertTrue(self.row(result, self.a)['window_complete'])
        self.assertFalse(self.row(result, self.b)['window_complete'])
        self.assertEqual(result['summary']['rework_share'], 1)
        self.assertEqual(result['summary']['window_complete'], 1)

    def test_merged_branch_lines_blame_to_the_merge_commit(self):
        self.git('switch', '-qc', 'feature')
        self.commit(40, 'wip', {'merged.py': 'm\nm\nm\n'})
        self.git('switch', '-q', 'main')
        self.git('merge', '-q', '--no-ff', '-m', 'feat: merge feature', 'feature', day=41)
        merge = self.git('rev-parse', 'HEAD')
        self.commit(42, 'fix: merged lines', {'merged.py': 'n\nn\nn\n'})
        result = rework.rework(self.repo, 14, since='2026-02-01', as_of=START + datetime.timedelta(days=90))
        self.assertTrue(self.row(result, merge)['reworked'])
        with self.assertRaisesRegex(ValueError, 'first-parent'):
            rework.rework(self.repo, 14, targets=['feature'])

    def plant(self):
        """Configuration an agent could leave behind: each setting names a script that drops a marker when run."""
        markers = self.repo.parent / (self.repo.name + '-markers')
        markers.mkdir()
        self.addCleanup(shutil.rmtree, markers, True)
        signed = self.git('cat-file', 'commit', 'HEAD').replace(
            '\n\n', '\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n planted\n -----END PGP SIGNATURE-----\n\n', 1) + '\n'
        head = subprocess.run(['git', '-C', str(self.repo), 'hash-object', '-t', 'commit', '-w', '--stdin'],
                              input=signed, capture_output=True, text=True, check=True).stdout.strip()
        self.git('reset', '-q', '--soft', head)
        for name, body in [('fsmonitor', ''), ('external', ''), ('textconv', 'cat "$1"\n'), ('gpg', '')]:
            script = markers / f'{name}.sh'
            script.write_text(f'#!/bin/sh\ntouch {markers / name}\n{body}')
            script.chmod(0o755)
        for key, value in [('core.fsmonitor', markers / 'fsmonitor.sh'), ('diff.external', markers / 'external.sh'),
                           ('diff.planted.textconv', markers / 'textconv.sh'), ('log.showSignature', 'true'),
                           ('gpg.program', markers / 'gpg.sh')]:
            self.git('config', key, str(value))
        (self.repo / '.git/info/attributes').write_text('*.py diff=planted\n')
        return lambda: sorted(path.name for path in markers.iterdir() if path.suffix != '.sh')

    def test_planted_configuration_runs_no_program(self):
        fired = self.plant()
        result = rework.rework(self.repo, 14, targets=[self.a, self.b], as_of=START + datetime.timedelta(days=60))
        self.assertEqual(fired(), [], 'git ran a program the repository named')
        self.assertEqual([f['lines'] for f in self.row(result, self.a)['fixes']], [3, 2])
        self.assertEqual(result['summary']['reworked'], 1)

    def test_planted_fsmonitor_is_live_and_the_hardened_call_skips_it(self):
        fired = self.plant()
        subprocess.run(['git', '-C', str(self.repo), 'status', '--porcelain'], capture_output=True, check=True)
        self.assertEqual(fired(), ['fsmonitor'], 'the planted monitor must be live for this test to mean anything')
        (self.repo.parent / (self.repo.name + '-markers') / 'fsmonitor').unlink()
        rework.git(self.repo, 'status', '--porcelain')
        self.assertEqual(fired(), [])

    def test_cli_writes_json_and_leaves_the_repository_untouched(self):
        before = self.git('status', '--porcelain'), self.git('rev-parse', 'HEAD')
        output = self.repo.parent / (self.repo.name + '-rework.json')
        self.addCleanup(lambda: output.unlink(missing_ok=True))
        result = subprocess.run([sys.executable, str(SCRIPT), '--repo', str(self.repo), '--commit', self.a,
                                 '--days', '14', '--output', str(output)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(output.read_text())['commits'][0]['reworked'])
        self.assertEqual((self.git('status', '--porcelain'), self.git('rev-parse', 'HEAD')), before)
        result = subprocess.run([sys.executable, str(SCRIPT), '--repo', str(self.repo), '--commit', 'nope'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)


if __name__ == '__main__':
    unittest.main()
