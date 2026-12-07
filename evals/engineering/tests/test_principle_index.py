import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('validate_engineering', ROOT / 'scripts/validate-engineering.py')
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)


class PrincipleIndexTest(unittest.TestCase):
    def check(self, body):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            skill = Path(folder) / 'SKILL.md'
            skill.write_text(body)
            return validator.principle_index(skill)

    def test_index_returns_each_linked_principle(self):
        body = ('## Triggers\n\n- A number → **Explain the Number**.\n\n## Principles\n\n'
                '- **A** (`../principle-a/SKILL.md`): x.\n- **B** (`../principle-b/SKILL.md`): y.\n\n## Agents\n')
        self.assertEqual(self.check(body), {'principle-a', 'principle-b'})

    def test_principle_linked_outside_the_index_fails(self):
        body = ('## Triggers\n\n- A number → `../principle-a/SKILL.md`.\n\n## Principles\n\n'
                '- **A** (`../principle-a/SKILL.md`): x.\n\n## Agents\n')
        with self.assertRaisesRegex(ValueError, 'repeated: principle-a'):
            self.check(body)

    def test_missing_index_fails(self):
        with self.assertRaisesRegex(ValueError, 'no ## Principles'):
            self.check('## Triggers\n\n- x\n\n## Agents\n')

    def test_index_and_lock_must_name_the_same_principles(self):
        source = ROOT / 'skills/engineering'
        validator.indexed_matches_lock(source)
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            copy = Path(folder)
            (copy / 'auto-drew').mkdir()
            (copy / 'auto-drew-setup').mkdir()
            text = (source / 'auto-drew/SKILL.md').read_text()
            line = next(l for l in text.splitlines() if '../principle-attack-the-premise/' in l)
            (copy / 'auto-drew/SKILL.md').write_text(text.replace(line + '\n', ''))
            (copy / 'auto-drew-setup/upstreams.lock.json').write_text(
                (source / 'auto-drew-setup/upstreams.lock.json').read_text())
            with self.assertRaisesRegex(ValueError, r"not indexed \['principle-attack-the-premise'\]"):
                validator.indexed_matches_lock(copy)


if __name__ == '__main__':
    unittest.main()
