"""Write constraints.txt: the exact versions of Blue's libraries installed now.

requirements.txt says what Blue needs (minimums). constraints.txt records
the versions that are installed and pass the tests, so the set can be put
back exactly:

    pip install -r requirements.txt -c constraints.txt

Run this after deliberately upgrading a library and running the tests, then
commit constraints.txt with the change:

    python scripts/pin_versions.py
"""

import importlib.metadata as metadata
import re
import sys
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def required_names(requirements: Path):
    """Package names in a requirements file, in order."""
    names = []
    for line in requirements.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line and not line.startswith("-"):
            names.append(re.split(r"[<>=!~;\[ ]", line, maxsplit=1)[0])
    return names


def constraints_text(names, version_of=metadata.version, today=None):
    pinned, missing = [], []
    for name in names:
        try:
            pinned.append(f"{name}=={version_of(name)}")
        except metadata.PackageNotFoundError:
            missing.append(name)
    head = [
        "# The versions of requirements.txt that are installed and pass the tests.",
        f"# Written by scripts/pin_versions.py on {today or date.today().isoformat()}"
        f" (Python {sys.version_info.major}.{sys.version_info.minor}).",
        "# Reinstall exactly these with:",
        "#     pip install -r requirements.txt -c constraints.txt",
        "",
    ]
    tail = ["", "# Not installed here (optional): " + ", ".join(missing)] if missing else []
    return "\n".join(head + pinned + tail) + "\n"


def main():
    text = constraints_text(required_names(REPO / "requirements.txt"))
    (REPO / "constraints.txt").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
