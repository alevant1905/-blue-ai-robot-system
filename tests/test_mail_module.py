"""blue/server/mail.py: Blue's email code, moved out of bluetools.py (12-15).

What the move could break without a single other test noticing:

  * a name bluetools imports back being a different object from the one the
    mail code uses, so a patch, a route or execute_tool sees a stale copy;
  * a bluetools name used bare in mail.py, which fails only when that line
    runs - in an email path the suite may never take;
  * the selector pre-run, which asked `"TOOL_SELECTOR" in globals()`. Moved
    as it was, that asks the mail module, is always False, and the email
    path would quietly stop running the tool the selector is sure about.
"""

import ast
import json
import types
from pathlib import Path

import pytest

import bluetools as bt
from blue.server import mail

MAIL_PY = Path(mail.__file__)


def _module_names():
    tree = ast.parse(MAIL_PY.read_text(encoding="utf-8"))
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return names


def test_every_name_bluetools_takes_back_is_the_same_object():
    for name in _module_names() - {"_EMAIL_AUTOREPLY_THREAD"}:
        assert hasattr(bt, name), f"bluetools no longer offers {name}"
        assert getattr(bt, name) is getattr(mail, name), name


def test_the_thread_handle_is_not_copied_into_bluetools():
    """Rebound when the loop starts: a copy would stay None for ever."""
    assert not hasattr(bt, "_EMAIL_AUTOREPLY_THREAD")


def test_mail_uses_no_bluetools_name_bare():
    pyflakes = pytest.importorskip("pyflakes.api")
    from pyflakes.reporter import Reporter
    import io

    out, err = io.StringIO(), io.StringIO()
    pyflakes.check(MAIL_PY.read_text(encoding="utf-8"), str(MAIL_PY),
                   Reporter(out, err))
    undefined = [line for line in out.getvalue().splitlines()
                 if "undefined name" in line]
    assert not undefined, "read these as bt.<name>:\n" + "\n".join(undefined)


def test_the_email_path_still_runs_the_tool_the_selector_is_sure_of(monkeypatch):
    ran = []
    primary = types.SimpleNamespace(tool_name="get_weather", confidence=0.95,
                                    extracted_params={"location": "Toronto"})
    selector = types.SimpleNamespace(
        select_tool=lambda text: types.SimpleNamespace(primary_tool=primary))
    monkeypatch.setattr(bt, "TOOL_SELECTOR", selector)
    monkeypatch.setattr(bt, "execute_tool",
                        lambda name, args: ran.append((name, args)) or
                        json.dumps({"success": True}))

    messages, executed = [], set()
    looked = mail._email_preexecute_confident_tool(
        messages, executed, lambda name: True,
        subject="weather", body="what's the weather", skip=set())

    assert ran == [("get_weather", {"location": "Toronto"})]
    assert executed == {"get_weather"} and looked is False
    assert "ALREADY handled" in messages[-1]["content"]


def test_a_tool_the_sender_may_not_use_is_never_run_early(monkeypatch):
    primary = types.SimpleNamespace(tool_name="control_lights", confidence=0.99,
                                    extracted_params={})
    monkeypatch.setattr(bt, "TOOL_SELECTOR", types.SimpleNamespace(
        select_tool=lambda text: types.SimpleNamespace(primary_tool=primary)))

    def refuse(*a, **k):
        raise AssertionError("a stranger's mail ran a house tool")

    monkeypatch.setattr(bt, "execute_tool", refuse)
    mail._email_preexecute_confident_tool(
        [], set(), lambda name: name in mail._EMAIL_SAFE_TOOL_NAMES,
        subject="lights", body="turn the lights on", skip=set())
