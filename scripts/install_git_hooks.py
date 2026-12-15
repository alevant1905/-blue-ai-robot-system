"""Turn on Blue's git hooks for this clone: `python scripts/install_git_hooks.py`.

Points git's core.hooksPath at scripts/git-hooks, so the hooks are tracked
with the code and an update to them needs no reinstall. The setting lives in
this clone's .git/config only. Undo with:
    git config --unset core.hooksPath
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOKS = "scripts/git-hooks"


def main() -> int:
    hook = ROOT / HOOKS / "pre-push"
    if not hook.is_file():
        print(f"missing {hook}", file=sys.stderr)
        return 1
    subprocess.run(["git", "config", "core.hooksPath", HOOKS], cwd=ROOT, check=True)
    # Git for Windows runs hooks through its own sh and ignores the mode, but
    # a clone on macOS or Linux needs the bit set.
    subprocess.run(["git", "update-index", "--chmod=+x", f"{HOOKS}/pre-push"],
                   cwd=ROOT, check=False, capture_output=True)
    print(f"git hooks on: core.hooksPath = {HOOKS}")
    print("Every push now runs the test suite first (scripts/run_tests.py).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
