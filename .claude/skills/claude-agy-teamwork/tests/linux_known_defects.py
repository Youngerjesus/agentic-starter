"""Known Linux-only product defects whose tests are skipped on Linux by owner decision.

Each defect has exactly one skip marker so every affected test names the same
cause. Remove the marker (and its uses) when the defect is fixed.
"""

from __future__ import annotations

import sys

import pytest

LINUX_ORPHAN_ATTRIBUTION_DEFECT = (
    "Known Linux defect R1: post-baseline process attribution compares wall-clock "
    "`ps lstart` (integer btime plus whole-second truncation, up to ~2 s early) "
    "against baseline_observed_at - 1.0, so an orphaned provider helper can stay "
    "unowned, unsignaled and alive"
)
LINUX_ZOMBIE_OBSERVER_DEFECT = (
    "Known Linux defect R2: the Linux verification-domain observer (pgrep/ps) counts "
    "killed-but-unreaped zombies as live, so closure under the subreaping process "
    "guardian stays UNCERTAIN"
)

skip_linux_orphan_attribution = pytest.mark.skipif(
    sys.platform == "linux", reason=LINUX_ORPHAN_ATTRIBUTION_DEFECT
)
skip_linux_zombie_observer = pytest.mark.skipif(
    sys.platform == "linux", reason=LINUX_ZOMBIE_OBSERVER_DEFECT
)
