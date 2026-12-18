"""Validate executable native role bindings; semantic workflow review is independent."""
from pathlib import Path
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[4]


class NativeOrchestrationRoleTest(unittest.TestCase):
    def test_task_chain_can_resolve_native_roles_with_preserved_write_boundaries(self):
        configuration = tomllib.loads((ROOT / '.codex/config.toml').read_text())
        expected = {
            'task-orchestrator': ('read-only', 'high'),
            'worker': ('workspace-write', 'medium'),
            'sonnet-worker': ('workspace-write', 'medium'),
            'agent-environment-designer': ('workspace-write', 'medium'),
            'refactoring-agent': ('workspace-write', 'medium'),
            'architecture-agent': ('read-only', 'high'),
            'codex-review-orchestrator': ('read-only', 'high'),
            'reviewer': ('read-only', 'high'),
            'requirement-outcome-reviewer': ('read-only', 'high'),
            'oac-verifier': ('read-only', 'high'),
        }
        self.assertGreaterEqual(configuration['agents']['max_depth'], 3)
        for name, (sandbox, effort) in expected.items():
            with self.subTest(role=name):
                path = ROOT / '.codex' / configuration['agents'][name]['config_file']
                self.assertEqual(path.suffix, '.toml')
                role = tomllib.loads(path.read_text())
                self.assertEqual(role['name'].lower().replace(' ', '-'), name)
                self.assertEqual(role['model'], 'gpt-6.3-astra')
                self.assertEqual(role['model_reasoning_effort'], effort)
                self.assertEqual(role['sandbox_mode'], sandbox)
                self.assertTrue(role['developer_instructions'].strip())


if __name__ == '__main__':
    unittest.main()
