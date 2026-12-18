#!/usr/bin/env python3
"""Exercise OAC review-state mechanics, not semantic OAC acceptance."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import tempfile
import unittest


SKILL = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "oac_requirement_artifacts", SKILL / "scripts/requirement_artifacts.py"
)
assert SPEC and SPEC.loader
ARTIFACTS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ARTIFACTS)


class OACReviewStateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.requirement_dir = Path(self.temporary.name) / "001-oac-case"
        self.requirement_dir.mkdir()
        self.path = self.requirement_dir / "requirements.md"
        (self.requirement_dir / "reviews").mkdir()
        (self.requirement_dir / "reviews/oac.md").write_text(
            "Independent reviewer transcript fixture.\n", encoding="utf-8"
        )

    def write_requirement(
        self,
        status: str | None,
        *,
        readiness: str = "Ready",
        artifact: str = "reviews/oac.md",
        version: str = "requirement_review_state_v1",
        extra: str = "",
    ) -> None:
        self.path.write_text(
            "---\nrequirement_id: 001-oac-case\nfeature_name: OAC case\n"
            'updated_at: "2026-10-05"\n'
            f"readiness_status: {readiness}\nreview_state_ref: review-state.yml\n---\n"
            "# OAC case\n\n## Implementation Scope Boundaries\n"
            "Only accepted changes.\n\n## Verification Method\n"
            "See current reviewer transcript for applicability and semantics.\n",
            encoding="utf-8",
        )
        review = (
            f"  oac_review:\n    status: {status}\n    artifact: {artifact}\n{extra}"
            if status is not None
            else ""
        )
        (self.requirement_dir / "review-state.yml").write_text(
            f"schema_version: {version}\nrequirement_id: 001-oac-case\n"
            f"overall_status: {'SHIP' if readiness == 'Ready' else 'NOT_RUN'}\n"
            f"reviews:\n{review}",
            encoding="utf-8",
        )

    def test_legacy_v1_and_v2_without_oac_entry_remain_compatible(self) -> None:
        for version in ("requirement_review_state_v1", "requirement_review_state_v2"):
            with self.subTest(version=version):
                self.write_requirement(None, version=version)
                self.assertEqual(ARTIFACTS.validate_requirement(self.path), [])

    def test_v2_does_not_require_implementation_expansion_but_tolerates_old_row(self) -> None:
        self.write_requirement("OAC_SHIP", version="requirement_review_state_v2")
        self.assertEqual(ARTIFACTS.validate_requirement(self.path), [])
        state = self.requirement_dir / "review-state.yml"
        state.write_text(
            state.read_text(encoding="utf-8")
            + "  implementation_expansion:\n    status: EXPANSION_GUARD_SHIP\n    artifact: none\n",
            encoding="utf-8",
        )
        self.assertEqual(ARTIFACTS.validate_requirement(self.path), [])

    def test_generic_ship_cannot_replace_dedicated_oac_status(self) -> None:
        self.write_requirement("SHIP", readiness="Blocked")
        self.assertTrue(ARTIFACTS.validate_requirement(self.path))

    def test_unresolved_oac_statuses_block_ready(self) -> None:
        for status in (
            "OAC_FINDINGS",
            "OAC_BLOCKED_INVALID",
            "OAC_BLOCKED_UNAVAILABLE",
            "NOT_RUN",
        ):
            with self.subTest(status=status):
                self.write_requirement(status)
                self.assertTrue(ARTIFACTS.validate_requirement(self.path))

    def test_unresolved_oac_review_can_be_recorded_on_blocked_draft(self) -> None:
        for status in (
            "OAC_FINDINGS",
            "OAC_BLOCKED_INVALID",
            "OAC_BLOCKED_UNAVAILABLE",
            "NOT_RUN",
        ):
            with self.subTest(status=status):
                self.write_requirement(status, readiness="Blocked", artifact="none")
                self.assertEqual(ARTIFACTS.validate_requirement(self.path), [])

    def test_terminal_oac_status_with_durable_transcript_is_structurally_valid(self) -> None:
        for status in ("OAC_SHIP", "OAC_NOT_APPLICABLE"):
            for version in ("requirement_review_state_v1", "requirement_review_state_v2"):
                with self.subTest(status=status, version=version):
                    self.write_requirement(status, version=version)
                    self.assertEqual(ARTIFACTS.validate_requirement(self.path), [])

    def test_ready_accepts_existing_inline_transcript_reference(self) -> None:
        for status in ("OAC_SHIP", "OAC_NOT_APPLICABLE"):
            with self.subTest(status=status):
                self.write_requirement(status, artifact="inline-transcript")
                self.assertEqual(ARTIFACTS.validate_requirement(self.path), [])

    def test_ready_rejects_absent_or_invalid_oac_artifact_reference(self) -> None:
        for artifact in (
            "none",
            "reviews/missing.md",
            "../outside.md",
            str((self.requirement_dir / "reviews/oac.md").resolve()),
        ):
            for status in ("OAC_SHIP", "OAC_NOT_APPLICABLE"):
                with self.subTest(artifact=artifact, status=status):
                    self.write_requirement(status, artifact=artifact)
                    self.assertTrue(ARTIFACTS.validate_requirement(self.path))

    def test_review_entry_cannot_embed_runtime_verdict_as_readiness(self) -> None:
        self.write_requirement("OAC_SHIP", extra="    runtime_verdict: PASS\n")
        self.assertTrue(ARTIFACTS.validate_requirement(self.path))


if __name__ == "__main__":
    unittest.main()
