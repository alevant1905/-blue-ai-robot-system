"""requirements.txt and constraints.txt agree with each other.

requirements.txt asked for pypdf>=4.0, openpyxl>=3.1 and watchdog>=3.0
while Blue ran, and passed its tests, on pypdf 3.17, openpyxl 3.0.10 and
watchdog 2.1.6: installing it as written would have upgraded all three,
untested (2026-12-15). constraints.txt now records the working versions.
"""

import importlib.util
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

REPO = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location(
    "pin_versions", REPO / "scripts" / "pin_versions.py")
pin_versions = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(pin_versions)


def _requirements():
    reqs = {}
    for line in (REPO / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line and not line.startswith("-"):
            req = Requirement(line)
            reqs[req.name.lower()] = req
    return reqs


def _pins():
    pins, missing = {}, set()
    for line in (REPO / "constraints.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("# Not installed here"):
            missing = {n.strip().lower() for n in line.split(":", 1)[1].split(",")}
        line = line.split("#", 1)[0].strip()
        if line:
            name, version = line.split("==")
            pins[name.lower()] = Version(version)
    return pins, missing


def test_every_requirement_is_pinned_or_marked_not_installed():
    pins, missing = _pins()
    unaccounted = set(_requirements()) - set(pins) - missing
    assert not unaccounted, f"run scripts/pin_versions.py: {sorted(unaccounted)}"


def test_every_pinned_version_meets_the_requirement():
    pins, _ = _pins()
    wrong = {name: f"{pins[name]} vs {req.specifier}"
             for name, req in _requirements().items()
             if name in pins and not req.specifier.contains(pins[name], prereleases=True)}
    assert not wrong, wrong


def test_chromadb_is_capped():
    """An unbounded ChromaDB lets `pip install -U` change the index's
    on-disk format."""
    spec = _requirements()["chromadb"].specifier
    assert any(s.operator in ("<", "<=", "==", "~=") for s in spec)


def test_the_pin_script_writes_what_is_installed_and_names_what_is_not():
    def version_of(name):
        if name == "pycaw":
            raise pin_versions.metadata.PackageNotFoundError(name)
        return {"flask": "3.1.2", "chromadb": "1.5.5"}[name]

    text = pin_versions.constraints_text(["flask", "chromadb", "pycaw"],
                                         version_of=version_of, today="2026-12-15")
    assert "flask==3.1.2\nchromadb==1.5.5\n" in text
    assert "# Not installed here (optional): pycaw" in text
    assert "2026-12-15" in text
