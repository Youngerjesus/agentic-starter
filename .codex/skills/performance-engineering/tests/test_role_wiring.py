"""Structural registration check only; independent review owns prompt meaning."""
from pathlib import Path
import unittest
import tomllib

ROOT = Path(__file__).resolve().parents[4]


class RoleWiringTest(unittest.TestCase):
    def test_registered_roles_have_valid_execution_boundaries(self):
        config = tomllib.loads((ROOT / '.codex/config.toml').read_text())
        for role in ('root', 'optimizer', 'challenger', 'verifier', 'arbiter'):
            with self.subTest(role=role):
                registration = config['agents'][f'performance-{role}']
                agent = tomllib.loads((ROOT / '.codex' / registration['config_file']).read_text())
                self.assertEqual(agent['model'], 'gpt-6.2-sol' if role == 'optimizer' else 'gpt-6.3-astra')
                self.assertEqual(agent['model_reasoning_effort'], 'medium' if role == 'optimizer' else 'high')
                self.assertEqual(agent['sandbox_mode'], 'workspace-write' if role == 'optimizer' else 'read-only')
                self.assertIsInstance(agent['developer_instructions'], str)
                self.assertTrue(agent['developer_instructions'].strip())


if __name__ == '__main__':
    unittest.main()
