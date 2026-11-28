"""Module entry point for ``python -m netupgrader``."""

from __future__ import annotations

import sys

from netupgrader.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
