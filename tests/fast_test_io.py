"""Run the slowest offline test files first using the repository's test order."""
from pathlib import Path
from typing import Any


_HEAVY_FILES = Path(__file__).with_name("regression_heavy_files.txt")


def _heavy_order() -> dict[str, int]:
    """Path (as in a node id) -> its place in ``regression_heavy_files.txt`` (slowest first)."""
    try:
        lines = _HEAVY_FILES.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    names = [line.split("#", 1)[0].strip() for line in lines]
    return {name: place for place, name in enumerate(n for n in names if n)}


def pytest_collection_modifyitems(session: Any, config: Any, items: list[Any]) -> None:
    """The slow files first, slowest first; every other test keeps its place after them (a stable sort, so the tests
    of one file keep their order). The list is a file in the repository, so every xdist worker collects the same order
    (xdist requires that). ``scripts/verify`` passes ``--no-loadscope-reorder`` so xdist keeps this order."""
    order = _heavy_order()
    if not order:
        return
    last = len(order)
    items.sort(key=lambda item: order.get(item.nodeid.split("::", 1)[0], last))
