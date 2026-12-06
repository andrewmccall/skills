import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / 'scripts/host-metadata.py'


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


class HostMetadataTests(unittest.TestCase):
    def test_repository_metadata_matches_frontmatter(self):
        result = run('--check', ROOT / 'skills/engineering')
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_policy_follows_the_explicit_only_mark_and_keeps_interface(self):
        with tempfile.TemporaryDirectory() as temporary:
            skill = Path(temporary) / 'probe'
            (skill / 'agents').mkdir(parents=True)
            (skill / 'SKILL.md').write_text('---\nname: probe\ndescription: d\ndisable-model-invocation: true\n---\nBody\n')
            interface = 'interface:\n  display_name: "Probe"\n'
            (skill / 'agents/openai.yaml').write_text(interface)
            self.assertEqual(run('--check', temporary).returncode, 1)
            self.assertEqual(run(temporary).returncode, 0)
            text = (skill / 'agents/openai.yaml').read_text()
            self.assertTrue(text.startswith(interface))
            self.assertIn('policy:\n  allow_implicit_invocation: false\n', text)
            self.assertEqual(run('--check', temporary).returncode, 0)
            (skill / 'SKILL.md').write_text('---\nname: probe\ndescription: d\n---\nBody\n')
            self.assertEqual(run('--check', temporary).returncode, 1)
            run(temporary)
            self.assertEqual((skill / 'agents/openai.yaml').read_text(), interface)


if __name__ == '__main__':
    unittest.main()
