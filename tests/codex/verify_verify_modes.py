#!/usr/bin/env python3
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
VERIFY = ROOT / "scripts" / "verify"

CODEX_TOOLING_TESTS = {
    "tests/verification",
    ".codex/skills/codex-agy-teamwork/tests/verify.py",
    "tests/codex/verify_artifact_diff_policy.py",
    "tests/codex/verify_agent_model_policy.py",
    "tests/codex/verify_context_proportional_reviewer_policy.py",
    "tests/codex/verify_evaluation_contract_gate.py",
    "tests/codex/verify_evaluation_contract_obligations.py",
    "tests/codex/verify_evaluation_gate_separation.py",
    "tests/codex/verify_evaluation_adapter_v2.py",
    "tests/codex/verify_worktree_path_policy.py",
    "tests/codex/verify_worktree_preflight.py",
    "tests/codex/verify_removed_artifact_contract.py",
    "tests/codex/verify_requirement_stress_questioner_skill_contract.py",
    "tests/codex/verify_requirement_stress_questioner_output_validator.py",
    ".codex/skills/requirement-clarifier/tests/test_review_obligations.py",
    "tests/codex/verify_gstack_skill_contracts.py",
    "tests/codex/verify_gbrain_protocol_skill_contract.py",
    "tests/codex/verify_skill_lifecycle_pack.py",
    "tests/codex/verify_subagent_lifecycle.py",
    ".codex/skills/systematic-debugging/tests/test_hierarchical_orchestration.py",
    ".codex/skills/finding-arbitration/tests/test_finding_arbitration.py",
    "tests/codex/verify_visual_qa_skill_contract.py",
    "tests/codex/verify_verify_modes.py",
    ".codex/skills/skillpack-check/tests/test_skillpack_check.py",
    "tests/codex/verify_codex_review_skill.py",
    ".codex/skills/codex-review/scripts/quality_report.py",
    "tests/codex/verify_skill_test_suites.py",
}


class VerifyModesTest(unittest.TestCase):
    def run_verify(self, *args: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            capture = temporary / "commands.log"
            fake_python = temporary / "python"
            fake_python.write_text(
                "#!/usr/bin/env bash\n"
                "if [[ \"$1\" == \"-m\" && \"$2\" == \"pytest\" ]]; then\n"
                "  printf '%s\\n' \"$3\" >> \"$VERIFY_CAPTURE_PATH\"\n"
                "else\n"
                "  printf '%s\\n' \"$1\" >> \"$VERIFY_CAPTURE_PATH\"\n"
                "fi\n",
                encoding="utf-8",
            )
            fake_python.chmod(0o755)
            environment = os.environ.copy()
            environment["PYTHON"] = str(fake_python)
            environment["VERIFY_CAPTURE_PATH"] = str(capture)
            environment["VERIFY_REGRESSION_OUTPUT_DIR"] = str(temporary / "output")
            environment["VERIFY_REGRESSION_RUNS_DIR"] = str(temporary / "runs")
            result = subprocess.run(
                [str(VERIFY), *args],
                cwd=ROOT,
                env=environment,
                text=True,
                capture_output=True,
                check=False,
            )
            commands = capture.read_text(encoding="utf-8").splitlines() if capture.exists() else []
            return result, commands

    def test_default_is_only_the_fast_project_baseline(self) -> None:
        result, commands = self.run_verify()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(commands, [
            ".claude/skills/neon-mode/tests/test_import_contract.py",
            "tests/dev/test_agents_skills_links.py",
            "tests/dev/test_check_src_readmes.py",
        ])

    def test_regression_does_not_run_codex_tooling_or_external_checks(self) -> None:
        result, commands = self.run_verify("--regression")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("-m", commands)
        self.assertTrue(all(cmd not in CODEX_TOOLING_TESTS for cmd in commands))

    def test_codex_tooling_runs_the_complete_offline_tooling_suite(self) -> None:
        result, commands = self.run_verify("--codex-tooling")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(commands), CODEX_TOOLING_TESTS)
        self.assertEqual(len(commands), len(CODEX_TOOLING_TESTS))

    def test_external_does_not_run_offline_regression_or_codex_tooling(self) -> None:
        result, commands = self.run_verify("--external")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(commands, [])

    def test_unknown_modes_name_the_rejected_option(self) -> None:
        for option in ("--all", "--unknown"):
            with self.subTest(option=option):
                result, commands = self.run_verify(option)
                self.assertEqual(result.returncode, 2)
                self.assertIn(f"error: unknown verification mode: {option}", result.stderr)
                self.assertEqual(commands, [])

    def test_conflicting_mode_flags_fail_fast(self) -> None:
        result, commands = self.run_verify("--regression", "--codex-tooling")
        self.assertEqual(result.returncode, 2)
        self.assertIn("error: choose exactly one verification mode", result.stderr)
        self.assertEqual(commands, [])


if __name__ == "__main__":
    unittest.main()
