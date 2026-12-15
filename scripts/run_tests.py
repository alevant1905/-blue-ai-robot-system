"""Run Blue's whole test suite the way the pre-push check does.

    python scripts/run_tests.py            # everything, in parallel when it can
    python scripts/run_tests.py --quiet    # one line per failure, then the total
    python scripts/run_tests.py -k duet    # anything else goes to pytest

Uses pytest-xdist when it is installed (the suite takes a few minutes in one
process). Never touches the house: conftest.py and every test stub the tools
before they could act.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list) -> int:
    args = ["-p", "no:cacheprovider"]
    quiet = "--quiet" in argv
    argv = [a for a in argv if a != "--quiet"]
    args += ["-q", "--no-header", "-rfE", "--tb=line"] if quiet else ["-q"]
    if importlib.util.find_spec("xdist") and not any(a.startswith("-n") for a in argv):
        workers = max(2, min(8, (os.cpu_count() or 4) // 2))
        args += ["-n", str(workers)]
    cmd = [sys.executable, "-m", "pytest", *args, *argv]
    return subprocess.call(cmd, cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
