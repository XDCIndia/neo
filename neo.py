#!/usr/bin/env python3
"""Neo: one set of checks for any execution client. See README.md."""
import sys

if sys.version_info < (3, 9):
    sys.exit("neo needs Python 3.9 or later")

from harness.cli import main

if __name__ == "__main__":
    sys.exit(main())
