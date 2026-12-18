"""Structural registration check only; independent review owns prompt meaning."""
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[4]
AGENTS_DIR = ROOT / '.claude/agents'
WRITE_TOOLS = {'Edit', 'Write', 'NotebookEdit'}


def read_agent(role: str) -> dict:
    """Parse .claude/agents/<role>.md: YAML frontmatter plus the prompt body."""
    text = (AGENTS_DIR / f'{role}.md').read_text(encoding='utf-8')
    header, separator, body = text.removeprefix('---\n').partition('\n---\n')
    if not text.startswith('---\n') or not separator:
        raise AssertionError(f'{role}.md must start with a closed YAML frontmatter block')
    agent = yaml.safe_load(header)
    agent['prompt'] = body.strip()
    return agent


def disallowed_tools(agent: dict) -> set[str]:
    return {tool.strip() for tool in agent.get('disallowedTools', '').split(',') if tool.strip()}


class RoleWiringTest(unittest.TestCase):
    def test_registered_roles_have_valid_execution_boundaries(self):
        for role in ('root', 'optimizer', 'challenger', 'verifier', 'arbiter'):
            with self.subTest(role=role):
                name = f'performance-{role}'
                agent = read_agent(name)
                self.assertEqual(agent['name'], name)
                self.assertEqual(agent['model'], 'opus')
                self.assertEqual(agent['effort'], 'medium' if role == 'optimizer' else 'high')
                self.assertNotIn('tools', agent)
                if role == 'optimizer':
                    # Implementation leaf: write tools stay available, spawning does not.
                    self.assertFalse(WRITE_TOOLS & disallowed_tools(agent))
                    self.assertIn('Agent', disallowed_tools(agent))
                else:
                    self.assertLessEqual(WRITE_TOOLS, disallowed_tools(agent))
                if role in ('verifier', 'challenger', 'arbiter'):
                    self.assertIn('Agent', disallowed_tools(agent))
                self.assertTrue(agent['prompt'])
        self.assertTrue((ROOT / '.claude/skills/performance-engineering/templates/search-map.md').is_file())


if __name__ == '__main__':
    unittest.main()
