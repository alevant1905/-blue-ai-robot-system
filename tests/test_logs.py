"""The console log and the swallowed-error log (blue/logs.py).

Everything here writes to pytest's tmp_path, and puts sys.stdout, sys.stderr
and the loggers back afterwards.
"""

import ast
import logging
import sys
from pathlib import Path

import pytest

from blue import logs

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def installed(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    monkeypatch.setattr(logs, "_installed", {})
    monkeypatch.setattr(logs, "_last_logged", {})
    monkeypatch.setattr(logs, "_counts", {})
    # Installed inside each test: pytest puts its own stdout back between a
    # fixture's set-up and the test body.
    yield lambda: logs.install_console_log(str(tmp_path))
    for name in ("blue.console", "blue.swallowed"):
        logger = logging.getLogger(name)
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


def _read(tmp_path, name):
    for handler in logging.getLogger("blue.console").handlers:
        handler.flush()
    for handler in logging.getLogger("blue.swallowed").handlers:
        handler.flush()
    return (tmp_path / name).read_text(encoding="utf-8")


def test_what_the_console_shows_is_kept(installed, tmp_path):
    installed()
    print("   [MEMORY] Injecting 6 messages")
    print("   [TRIM] dropped", 2, "oldest")
    text = _read(tmp_path, "blue.log")
    assert "[MEMORY] Injecting 6 messages" in text
    assert "[TRIM] dropped 2 oldest" in text
    # Each line is stamped with when it was said.
    line = [ln for ln in text.splitlines() if "[MEMORY]" in ln][0]
    assert line[:4].isdigit() and line[4] == "-"


def test_a_line_written_in_pieces_is_one_line(installed, tmp_path):
    installed()
    sys.stdout.write("[LM] model ")
    sys.stdout.write("qwen, 1 call\n")
    assert "[LM] model qwen, 1 call" in _read(tmp_path, "blue.log")


def test_installing_twice_does_not_double_the_lines(installed, tmp_path):
    installed()
    installed()
    print("once")
    assert _read(tmp_path, "blue.log").count("once") == 1


def test_a_swallowed_error_is_recorded_with_its_traceback(installed, tmp_path):
    installed()
    def best_effort():
        try:
            {}["missing"]
        except Exception:
            logs.swallowed()
        return "carried on"

    assert best_effort() == "carried on"
    text = _read(tmp_path, "swallowed.log")
    assert "KeyError in best_effort (test_logs.py:" in text
    assert "Traceback" in text and "'missing'" in text


def test_a_loop_cannot_flood_it(installed, tmp_path):
    installed()
    for _ in range(50):
        try:
            raise ValueError("again")
        except ValueError:
            logs.swallowed()
    assert _read(tmp_path, "swallowed.log").count("ValueError in") == 1
    assert sum(logs.swallowed_counts().values()) == 50


def test_outside_an_except_block_it_does_nothing(installed, tmp_path):
    installed()
    logs.swallowed()
    assert not (tmp_path / "swallowed.log").exists() or \
        _read(tmp_path, "swallowed.log") == ""


def test_before_install_nothing_is_written(monkeypatch, tmp_path):
    """Importing Blue in a test or a script must not touch data/logs."""
    monkeypatch.setattr(logs, "_installed", {})
    monkeypatch.chdir(tmp_path)
    try:
        raise RuntimeError("x")
    except RuntimeError:
        logs.swallowed()
    assert not (tmp_path / "data").exists()


APP_FILES = [p for p in REPO.glob("*.py") if p.name != "conftest.py"] + \
    [p for p in (REPO / "blue").rglob("*.py")]


def _catches_everything(handler) -> bool:
    kind = handler.type
    return kind is None or (isinstance(kind, ast.Name)
                            and kind.id in ("Exception", "BaseException"))


def test_no_error_is_swallowed_silently_any_more():
    """About 100 `except Exception: pass` blocks hid failures until
    2026-12-15. A new one should call _swallowed() (or handle the error).
    A narrow catch of one expected error (`except FileNotFoundError: pass`)
    is a decision, not a hiding place, and is allowed."""
    silent = []
    for path in APP_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.ExceptHandler) and _catches_everything(node)
                    and len(node.body) == 1 and isinstance(node.body[0], ast.Pass)):
                silent.append(f"{path.relative_to(REPO)}:{node.lineno}")
    assert not silent, silent
