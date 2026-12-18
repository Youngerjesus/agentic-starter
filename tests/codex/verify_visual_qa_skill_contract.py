#!/usr/bin/env python3
from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BENCHMARK_PATH = ROOT / ".codex" / "skills" / "visual-qa-hardening" / "skillopt-benchmark.jsonl"


class VisualQaSkillContractTest(unittest.TestCase):
    def test_visual_qa_skillopt_benchmark_artifacts_are_removed(self) -> None:
        self.assertFalse(BENCHMARK_PATH.exists())


if __name__ == "__main__":
    unittest.main()
