"""Which reply guards fire: the per-turn record and scripts/guard_report.py.

The guards rewrote about one reply in seven and nothing said which one did,
so none could be retired on evidence. apply() now prints a [GUARDS] line and
appends each turn to data/logs/guards.jsonl (here: a tmp folder).
"""

import importlib.util
import json
from pathlib import Path

import pytest

from blue import logs
from blue.server import reply_guards

REPO = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location(
    "guard_report", REPO / "scripts" / "guard_report.py")
guard_report = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(guard_report)


def make_ctx(reply="An ordinary answer about the weather."):
    return reply_guards.ReplyContext(
        reply=reply,
        response={"choices": [{"message": {"role": "assistant", "content": reply}}]},
        messages=[{"role": "user", "content": "how are you?"}],
        robot="blue", user_name="Alex", last_user_msg="how are you?",
        regen_once=lambda note, max_tokens=900: "")


@pytest.fixture
def events(monkeypatch, tmp_path):
    monkeypatch.setattr(logs, "_installed", {"dir": str(tmp_path)})
    path = tmp_path / "guards.jsonl"

    def read():
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return read


def test_every_turn_is_recorded_even_when_no_guard_fires(events):
    ctx = make_ctx()
    assert reply_guards.apply(ctx) == ctx.reply
    [event] = events()
    assert event["guard"] is None and event["changed"] is False
    assert event["robot"] == "blue" and event["at"][:2] == "20"


def test_the_guard_that_rewrote_the_reply_is_named(events, monkeypatch, capsys):
    def guard_fixes(ctx):
        return "The corrected reply."
    monkeypatch.setattr(reply_guards, "GUARDS", [lambda ctx: None, guard_fixes])
    assert reply_guards.apply(make_ctx()) == "The corrected reply."
    [event] = events()
    assert event["guard"] == "guard_fixes" and event["changed"] is True
    assert "[GUARDS] guard_fixes rewrote the reply" in capsys.readouterr().out


def test_a_match_that_keeps_the_reply_is_told_apart(events, monkeypatch, capsys):
    def guard_keeps(ctx):
        return ctx.reply
    monkeypatch.setattr(reply_guards, "GUARDS", [guard_keeps])
    reply_guards.apply(make_ctx())
    assert events()[0]["changed"] is False
    assert "guard_keeps matched, reply kept" in capsys.readouterr().out


def test_a_guard_that_raises_is_counted_and_the_next_still_runs(events, monkeypatch):
    def guard_broken(ctx):
        raise ValueError("bad pattern")

    def guard_after(ctx):
        return "fixed"
    monkeypatch.setattr(reply_guards, "GUARDS", [guard_broken, guard_after])
    assert reply_guards.apply(make_ctx()) == "fixed"
    assert events()[0]["failed"] == ["guard_broken"]


def test_nothing_is_written_until_the_logs_are_switched_on(monkeypatch, tmp_path):
    monkeypatch.setattr(logs, "_installed", {})
    monkeypatch.chdir(tmp_path)
    reply_guards.apply(make_ctx())
    assert not (tmp_path / "data").exists()


def test_the_report_reads_the_guard_order_from_source_without_importing():
    names = guard_report.guard_names()
    assert names == [g.__name__ for g in reply_guards.GUARDS]


def test_the_report_counts_and_names_the_ones_that_never_fired():
    rows = ([{"at": "2026-12-01T10:00:00", "robot": "blue", "guard": None, "changed": False}] * 7
            + [{"at": "2026-12-02T10:00:00", "robot": "blue", "guard": "guard_a", "changed": True},
               {"at": "2026-12-03T10:00:00", "robot": "hexia", "guard": "guard_a", "changed": False}])
    text = guard_report.report(rows, ["guard_a", "guard_b"])
    assert "9 turns checked, 2026-12-01 to 2026-12-03" in text
    assert "2 decided by a guard (22.2%), 1 of them changed" in text
    assert "Never fired in this period (1): guard_b" in text
    assert "too early to retire" in text


def test_the_report_filters_by_robot_and_date(tmp_path):
    log = tmp_path / "guards.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in [
        {"at": "2026-01-01T00:00:00", "robot": "blue", "guard": "old"},
        {"at": "2026-12-10T00:00:00", "robot": "hexia", "guard": "hers"},
        {"at": "2026-12-10T00:00:00", "robot": "blue", "guard": "his"},
    ]) + "\nnot json\n", encoding="utf-8")
    got = list(guard_report.read_events([log], since="2026-12-01", robot="blue"))
    assert [e["guard"] for e in got] == ["his"]


def test_an_empty_log_says_how_to_get_one():
    assert "python run.py" in guard_report.report([], ["guard_a"])
