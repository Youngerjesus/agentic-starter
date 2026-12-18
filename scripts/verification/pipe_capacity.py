#!/usr/bin/env python3
"""Print how many bytes a new pipe takes before a reader reads any (one number, at most ``LIMIT``).

macOS gives a new pipe 16,384 bytes (growing to 65,536), but only 512 once the kernel's pipe memory is used up, which
one long-lived process holding hundreds of pipes does (2026-12-12: an app server with 344 child servers and 1,032
pipes). In that state ``select`` says a full pipe is writable while the write is refused, programs that talk over
pipes slow down, and a test that writes more than 512 bytes with no reader never ends. ``scripts/verify --regression``
prints a warning below ``USUAL``."""
from __future__ import annotations

import os

LIMIT = 65536
USUAL = 16384


def capacity() -> int:
    reader, writer = os.pipe()
    try:
        os.set_blocking(writer, False)
        total = 0
        while total < LIMIT:
            try:
                total += os.write(writer, b"\0" * min(512, LIMIT - total))
            except BlockingIOError:
                break
        return total
    finally:
        os.close(reader)
        os.close(writer)


if __name__ == "__main__":
    print(capacity())
