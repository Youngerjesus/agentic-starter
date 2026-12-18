from __future__ import annotations

from pathlib import Path
import pytest


@pytest.fixture
def tmp(tmp_path: Path) -> Path:
    """Fixture providing a temporary directory Path matching claude tests fixture signature."""
    return tmp_path


@pytest.fixture
def _tmp(tmp_path: Path) -> Path:
    """Fixture alias providing a temporary directory Path matching _tmp test signature."""
    return tmp_path
