#!/usr/bin/env python3
from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import tempfile
from unittest.mock import patch
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "skillpack_check.py"
SPEC = spec_from_file_location("skillpack_check", SCRIPT)
assert SPEC and SPEC.loader
MODULE = module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class SkillpackCheckVerifyOwnershipTest(unittest.TestCase):
    def make_root(self, verify_body: str) -> Path:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        skill = root / ".codex" / "skills" / "skillify"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\n"
            "name: skillify\n"
            "description: Test lifecycle skill.\n"
            "---\n\n"
            "## Workflow\n\nRun checks.\n\n"
            "## Anti-Patterns\n\nDo not skip checks.\n",
            encoding="utf-8",
        )
        scripts = root / "scripts"
        scripts.mkdir()
        verify = scripts / "verify"
        verify.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + verify_body, encoding="utf-8")
        verify.chmod(0o755)
        return root

    def lifecycle_issues(self, root: Path) -> list[dict]:
        return [
            row for row in MODULE.check_skillpack(root)["issues"]
            if row["code"] == "verify_missing_lifecycle"
        ]

    def test_rejects_lifecycle_hook_owned_only_by_regression_mode(self) -> None:
        root = self.make_root(
            'if [[ "${1:-}" == "--regression" ]]; then\n'
            '  "$PYTHON" tests/codex/verify_skill_lifecycle_pack.py\n'
            "fi\n"
        )
        self.assertEqual(len(self.lifecycle_issues(root)), 1)

    def test_accepts_lifecycle_hook_dispatched_by_codex_tooling_mode(self) -> None:
        root = self.make_root(
            'if [[ "${1:-}" == "--codex-tooling" ]]; then\n'
            '  "$PYTHON" tests/codex/verify_skill_lifecycle_pack.py\n'
            "fi\n"
        )
        self.assertEqual(self.lifecycle_issues(root), [])

    def test_inspects_the_repository_capture_route_before_nested_dispatch(self) -> None:
        root = self.make_root(
            'if [[ "${1:-}" == "--codex-tooling" ]]; then\n'
            '  if [[ -n "${VERIFY_CAPTURE_PATH:-}" ]]; then\n'
            '    "$PYTHON" tests/codex/verify_skill_lifecycle_pack.py\n'
            '  else\n'
            '    "$PYTHON" process_guardian.py -- "$PYTHON" -c "nested dispatch"\n'
            '  fi\n'
            'fi\n'
        )
        self.assertEqual(self.lifecycle_issues(root), [])

    def test_actual_repository_lifecycle_hook_is_discoverable(self) -> None:
        root = SCRIPT.parents[4]
        with tempfile.TemporaryDirectory() as directory:
            logs = Path(directory) / "inherited"
            with patch.dict("os.environ", VERIFY_REGRESSION_OUTPUT_DIR=str(logs)):
                self.assertEqual(self.lifecycle_issues(root), [])
            self.assertFalse(logs.exists())


class SkillpackBodyStructureTest(unittest.TestCase):
    def check_body(
        self, body: str, targets: tuple[str, ...] = (),
        external_link: str | None = None, checkout_link: tuple[str, str] | None = None,
    ) -> dict:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "checkout"
            skill = root / ".codex" / "skills" / "demo" / "SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text(
                "---\nname: demo\ndescription: Demo skill.\n---\n\n" + body,
                encoding="utf-8",
            )
            for target in targets:
                path = root / target
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.name == "SKILL.md":
                    path.write_text(
                        f"---\nname: {path.parent.name}\ndescription: Test skill.\n---\n\n"
                        "## Workflow\n\nFollow the checkout procedure.\n\n"
                        "## Anti-Patterns\n\n- Keep checkout paths local.\n",
                        encoding="utf-8",
                    )
                else:
                    path.touch()
            if external_link:
                target = root.parent / "external.md"
                target.touch()
                link = root / external_link
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(target)
            if checkout_link:
                link_path, target_path = checkout_link
                (root / link_path).symlink_to(root / target_path)
            return MODULE.check_skillpack(root)

    def test_accepts_existing_procedure_and_constraint_heading_variants(self) -> None:
        for workflow in ("Core Workflow", "Mandatory Workflow", "Standard flow", "Process", "4. CLI Execution Guide", "Execution Boundary"):
            for boundary in ("Rules", "Constraints", "Constraints and Anti-Patterns", "Non-Authorship Invariant", "CRO review boundary and anti-patterns"):
                with self.subTest(workflow=workflow, boundary=boundary):
                    result = self.check_body(f"## {workflow}\n\n1. Execute the task.\n\n## {boundary}\n\n- Never change scope.\n")
                    self.assertTrue(result["healthy"], result)

    def test_ignores_heading_examples_in_code_fences(self) -> None:
        for fence in ("```", "~~~~"):
            with self.subTest(fence=fence):
                result = self.check_body(f"# Demo\n\n{fence}md\n## Workflow\n\nDo work.\n\n## Anti-Patterns\n\nDo not skip.\n{fence}\n")
                self.assertFalse(result["healthy"])
                self.assertEqual(sum(row["code"] == "missing_section" for row in result["issues"]), 2)

    def test_rejects_empty_sections_and_unrelated_workflow_template_heading(self) -> None:
        for body in ("## Workflow\n\n## Anti-Patterns\n", "## Form Or Workflow Screen Template\n\nRender a form.\n\n## Rules\n\nDo not change scope.\n"):
            with self.subTest(body=body):
                result = self.check_body(body)
                self.assertFalse(result["healthy"])
                self.assertTrue(any(row["code"] == "missing_section" for row in result["issues"]))

    def test_accepts_workflow_content_in_subsections(self) -> None:
        result = self.check_body("## Workflow\n\n### First step\n\nRun the check.\n\n## Anti-Patterns\n\n- Do not skip it.\n")
        self.assertTrue(result["healthy"], result)

    def test_resolved_shell_variable_is_not_a_host_specific_leak(self) -> None:
        result = self.check_body('## Workflow\n\n```bash\nB="$(command -v browse)"\n"$B" snapshot\n```\n\n## Rules\n\n- Resolve the binary before using it.\n')
        self.assertFalse(any(row["code"] == "host_specific_leak" for row in result["issues"]))

    def check_reference(self, reference: str, targets: tuple[str, ...] = ()) -> dict:
        return self.check_body(
            f"## Workflow\n\n{reference}\n\n## Anti-Patterns\n\n- Keep checkout paths local.\n",
            targets,
        )

    def test_accepts_checkout_targets_from_either_pack(self) -> None:
        for host in (".codex", ".claude"):
            for reference, target in (
                (f"Read `{host}/skills/common/references/workflow.md#steps`.",
                 f"{host}/skills/common/references/workflow.md"),
                (f"See [workflow](../../../{host}/skills/common/references/workflow.md).",
                 f"{host}/skills/common/references/workflow.md"),
                (f"Run ./{host}/skills/common/scripts/helper --json.",
                 f"{host}/skills/common/scripts/helper"),
                (f"For companion review, hand off via `{host}/skills/common/SKILL.md`.",
                 f"{host}/skills/common/SKILL.md"),
                (f"Inspect `{host}/skills/*/SKILL.md` or a new `{host}/skills/<name>/SKILL.md`.",
                 f"{host}/skills/common/SKILL.md"),
            ):
                with self.subTest(reference=reference):
                    result = self.check_reference(reference, (target,))
                    self.assertTrue(result["healthy"], result)

    def test_rejects_incorrect_targets_from_either_pack(self) -> None:
        for host in (".codex", ".claude"):
            target = f"{host}/skills/common/references/workflow.md"
            for path in (
                f"{host}/skills/uninstalled",
                f"{host}/skills/common/references/worklof.md",
                f"{host}/skills/common/references/workflow.md/extra",
                f"{host}/skills//common/references/workflow.md",
                f"../../{target}",
                f"{host}/skills/missing/<name>/SKILL.md",
                f"{host}/skills/*/missing.md",
                f"{host}/skills/common/..",
                f"{host}/skills/../skills/common/references/workflow.md",
            ):
                with self.subTest(path=path):
                    result = self.check_reference(f"Read `{path}`.", (target,))
                    self.assertEqual(
                        [(row["skill"], row["code"]) for row in result["issues"] if row["skill"] == "demo"],
                        [("demo", "invalid_skill_reference")],
                    )

    def test_rejects_a_skill_reference_symlink_outside_the_checkout(self) -> None:
        for host in (".codex", ".claude"):
            with self.subTest(host=host):
                path = f"{host}/skills/common/references/escape.md"
                result = self.check_body(
                    f"## Workflow\n\nRead `{path}`.\n\n## Anti-Patterns\n\n- Keep paths local.\n",
                    external_link=path,
                )
                self.assertEqual([row["code"] for row in result["issues"]], ["invalid_skill_reference"])

    def test_accepts_markdown_links_relative_to_the_document(self) -> None:
        for destination, target in (
            ("references/workflow.md#steps", f".codex/skills/demo/references/workflow.md"),
            ("<../../../.codex/skills/common/references/workflow.md>",
             ".codex/skills/common/references/workflow.md"),
            ('../../../docs/guide.md "Guide"', "docs/guide.md"),
        ):
            with self.subTest(destination=destination):
                result = self.check_reference(f"See [workflow]({destination}).", (target,))
                self.assertTrue(result["healthy"], result)

    def test_rejects_missing_local_markdown_links_without_checkout_root_fallback(self) -> None:
        target = ".codex/skills/common/references/workflow.md"
        for destination in (f"./{target}", f"{target}", "references/missing.md", "../misspelled/SKILL.md"):
            with self.subTest(destination=destination):
                result = self.check_reference(f"See [workflow]({destination}).", (target,))
                self.assertEqual([row["code"] for row in result["issues"]], ["invalid_skill_reference"])

    def test_preserves_external_urls_and_fragment_only_links(self) -> None:
        result = self.check_reference(
            "See [web](https://example.test/.codex/skills/missing.md), "
            "[anchor](#section), and [network URL](//example.test/.claude/skills/missing.md)."
        )
        self.assertTrue(result["healthy"], result)

    def test_allows_checkout_shared_symlinks_for_document_relative_links(self) -> None:
        link = ".codex/skills/demo/references"
        shared = ".claude/skills/common/references"
        for destination, expected in (
            ("references/shared.md", []),
            (f"../../../{link}/shared.md", ["invalid_skill_reference"]),
        ):
            with self.subTest(destination=destination):
                result = self.check_body(
                    f"## Workflow\n\nSee [shared]({destination}).\n\n## Rules\n\nKeep paths local.\n",
                    targets=(f"{shared}/shared.md",),
                    checkout_link=(link, shared),
                )
                self.assertEqual([row["code"] for row in result["issues"]], expected)

    def test_rejects_local_markdown_symlinks_leaving_the_checkout(self) -> None:
        result = self.check_body(
            "## Workflow\n\nSee [workflow](references/escape.md).\n\n## Rules\n\nKeep paths local.\n",
            external_link=".codex/skills/demo/references/escape.md",
        )
        self.assertEqual([row["code"] for row in result["issues"]], ["invalid_skill_reference"])

    def test_rejects_glob_with_valid_matches_and_an_escaping_symlink(self) -> None:
        for host in (".codex", ".claude"):
            for link_name in ("a-escape.md", "z-escape.md"):
                with self.subTest(host=host, link_name=link_name):
                    references = f"{host}/skills/common/references"
                    result = self.check_body(
                        f"## Workflow\n\nRead `{references}/*`.\n\n## Rules\n\nKeep paths local.\n",
                        targets=(f"{references}/local.md",),
                        external_link=f"{references}/{link_name}",
                    )
                    self.assertEqual([row["code"] for row in result["issues"]], ["invalid_skill_reference"])

    def test_rejects_machine_paths_and_foreign_tool_or_config(self) -> None:
        for leak in ('/Users/example/private/', '/home/example/private/', '.claude/settings.json', 'AskUserQuestion', 'allowed-tools:', 'allowed-tools : [Read]', 'subagent_type:'):
            with self.subTest(leak=leak):
                result = self.check_reference(f"Use {leak}.")
                self.assertTrue(any(row["code"] == "host_specific_leak" for row in result["issues"]))

    def test_accepts_native_tool_and_config(self) -> None:
        for convention in ('.codex/config.toml', 'collaboration.spawn_agent', 'collaboration.wait_agent'):
            with self.subTest(convention=convention):
                result = self.check_reference(f"Use {convention}.")
                self.assertTrue(result["healthy"], result)

    def test_local_target_does_not_excuse_personal_path(self) -> None:
        target = ".claude/skills/common/SKILL.md"
        for prefix in ("/Users/example/repo/", "~/", "$HOME/"):
            with self.subTest(prefix=prefix):
                result = self.check_reference(f"Read `{prefix}{target}`.", (target,))
                self.assertTrue(any(row["code"] == "host_specific_leak" for row in result["issues"]))


if __name__ == "__main__":
    unittest.main()
