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

    def test_current_skill_indexes_every_principle_it_links(self):
        self.assertEqual(len(validator.principle_index(ROOT / 'skills/engineering/auto-drew/SKILL.md')), 24)


if __name__ == '__main__':
    unittest.main()
