"""The calendar Blue actually uses: CalendarManager in blue_tools_enhanced.

Every chat reminder and the calendar page go through these methods (the
blue/tools/calendar.py module is an older copy the server does not call).
Each test runs on its own SQLite file in tmp_path, never data/enhanced.db.
"""

import sqlite3
from datetime import datetime, timedelta

import pytest

import blue_tools_enhanced as bte


@pytest.fixture
def cal(monkeypatch, tmp_path):
    monkeypatch.setattr(bte, "_DB_DIR", str(tmp_path))
    monkeypatch.setattr(bte, "_DB_PATH", str(tmp_path / "enhanced.db"))
    bte._init_db()
    bte._migrate_reminders_columns()      # as at import: adds the later columns
    return bte.CalendarManager


def at(days, hour=15, minute=0):
    when = (datetime.now() + timedelta(days=days)).replace(
        hour=hour, minute=minute, second=0, microsecond=0)
    return when.strftime("%Y-%m-%dT%H:%M")


def rows(tmp_path, sql="SELECT * FROM reminders"):
    with sqlite3.connect(tmp_path / "enhanced.db") as c:
        c.row_factory = sqlite3.Row
        return [dict(r) for r in c.execute(sql)]


def test_the_suite_never_writes_the_real_calendar(cal, tmp_path):
    assert bte._DB_PATH.startswith(str(tmp_path))


def test_a_reminder_is_stored_and_confirmed_with_its_date(cal, tmp_path):
    res = cal.create_reminder("Alex", "Dentist", at(3))
    assert res["success"] and res["when"] == at(3)
    day = datetime.fromisoformat(at(3))
    assert day.strftime("%A") in res["when_human"] and str(day.year) in res["when_human"]
    assert res["relative_day"] == f"this coming {day.strftime('%A')}"
    [row] = rows(tmp_path)
    assert (row["user_name"], row["title"], row["when_iso"]) == ("Alex", "Dentist", at(3))


def test_tomorrow_is_called_tomorrow(cal):
    assert cal.create_reminder("Alex", "Call", at(1))["relative_day"] == "tomorrow"


def test_a_time_in_the_past_is_refused_not_scheduled(cal, tmp_path):
    res = cal.create_reminder("Alex", "Too late", at(-2))
    assert res["success"] is False and res["past"] is True
    assert "Do NOT claim a reminder was set" in res["_instruction"]
    assert rows(tmp_path) == []


def test_an_unreadable_time_is_refused(cal, tmp_path):
    res = cal.create_reminder("Alex", "Huh", "when the moon is blue")
    assert res["success"] is False and "Could not parse" in res["message"]
    assert rows(tmp_path) == []


def test_the_same_reminder_twice_in_a_row_is_stored_once(cal, tmp_path):
    first = cal.create_reminder("Alex", "Dentist", at(3))
    again = cal.create_reminder("Alex", "dentist", at(3))
    assert again["duplicate"] is True and again["reminder_id"] == first["reminder_id"]
    assert len(rows(tmp_path)) == 1


def test_an_end_given_as_a_clock_lands_on_the_same_day(cal):
    res = cal.create_reminder("Alex", "Seminar", at(2, 14), end="4pm")
    assert res["end"] == at(2, 16)
    assert " to 4:00 PM" in res["when_human"]
    before = cal.create_reminder("Alex", "Backwards", at(2, 14), end="1pm")
    assert before["end"] is None


def test_lead_time_is_stored_and_said(cal, tmp_path):
    res = cal.create_reminder("Alex", "Bus", at(2), remind_before="15 minutes")
    assert res["remind_before_min"] == 15 and "15 min" in res["message"]
    assert rows(tmp_path)[0]["remind_before_min"] == 15


def test_a_weekly_event_repeats_in_the_calendar_until_its_end(cal):
    start = at(2, 10)
    res = cal.create_reminder("Alex", "Seminar", start, recurrence="weekly",
                              until=at(16))
    assert res["success"] and res["recurrence"] == "weekly"
    assert res["message"].startswith("Recurring reminder set for Alex")
    assert res["until"].endswith("T23:59")
    window = cal.list_events(at(1, 0), at(40, 0))
    starts = [e["start"] for e in window["events"] if e["title"] == "Seminar"]
    assert starts[0] == start and len(starts) == 3          # weeks 0, 1 and 2
    assert all(e["recurring"] for e in window["events"])


def test_upcoming_lists_only_the_users_own_within_the_window(cal):
    cal.create_reminder("Alex", "Mine", at(2))
    cal.create_reminder("Vilda", "Hers", at(2))
    cal.create_reminder("Alex", "Far away", at(30))
    res = cal.get_upcoming_reminders("Alex", hours_ahead=24 * 7)
    assert [r["title"] for r in res["reminders"]] == ["Mine"]


def test_cancel_by_words_from_the_title(cal):
    cal.create_reminder("Alex", "Pick up dry cleaning", at(2))
    res = cal.cancel_reminder(title_query="dry clean")
    assert res["success"] and res["message"] == "Cancelled 'Pick up dry cleaning'"
    assert cal.get_upcoming_reminders("Alex")["count"] == 0
    assert cal.cancel_reminder(title_query="dry clean")["success"] is False


def test_an_ambiguous_cancel_asks_instead_of_guessing(cal):
    cal.create_reminder("Alex", "Call mum", at(2))
    cal.create_reminder("Alex", "Call the bank", at(3))
    res = cal.cancel_reminder(title_query="call")
    assert res["needs_disambiguation"] and len(res["matches"]) == 2
    assert cal.get_upcoming_reminders("Alex")["count"] == 2
    assert cal.cancel_reminder(title_query="call", user_name="Vilda")["success"] is False


def test_cancel_by_id_works_once(cal):
    rid = cal.create_reminder("Alex", "Once", at(2))["reminder_id"]
    assert cal.cancel_reminder(reminder_id=rid)["success"]
    assert cal.cancel_reminder(reminder_id=rid)["success"] is False
    assert cal.cancel_reminder()["success"] is False


def test_moving_a_reminder_rearms_its_alerts(cal, tmp_path):
    rid = cal.create_reminder("Alex", "Dentist", at(3))["reminder_id"]
    with sqlite3.connect(tmp_path / "enhanced.db") as c:
        c.execute("UPDATE reminders SET alerted_email = 1 WHERE id = ?", (rid,))
        c.execute("INSERT INTO reminder_alerts (reminder_id, occurrence_iso, channel) "
                  "VALUES (?, ?, 'email')", (rid, at(3)))
    res = cal.update_reminder(title_query="dentist", when=at(4, 9))
    assert res["success"] and res["reminder_id"] == rid
    [row] = rows(tmp_path)
    assert row["when_iso"] == at(4, 9) and row["alerted_email"] == 0
    assert rows(tmp_path, "SELECT * FROM reminder_alerts") == []


def test_renaming_does_not_rearm(cal, tmp_path):
    rid = cal.create_reminder("Alex", "Dentist", at(3))["reminder_id"]
    with sqlite3.connect(tmp_path / "enhanced.db") as c:
        c.execute("UPDATE reminders SET alerted_email = 1 WHERE id = ?", (rid,))
    assert cal.update_reminder(rid, title="Orthodontist")["success"]
    [row] = rows(tmp_path)
    assert row["title"] == "Orthodontist" and row["alerted_email"] == 1


def test_update_refuses_nothing_and_unknowns(cal):
    rid = cal.create_reminder("Alex", "Thing", at(2))["reminder_id"]
    assert cal.update_reminder(rid)["message"] == "Nothing to update"
    assert cal.update_reminder(9999, title="x")["success"] is False
    assert cal.update_reminder(title_query="no such")["success"] is False
    assert "Could not parse" in cal.update_reminder(rid, when="blorp")["message"]


def test_update_can_end_a_repeat_and_clear_a_duration(cal, tmp_path):
    rid = cal.create_reminder("Alex", "Class", at(2, 10), end="11am",
                              recurrence="weekly")["reminder_id"]
    assert cal.update_reminder(rid, recurrence="none", end="")["success"]
    [row] = rows(tmp_path)
    assert not row["recurrence"] and row["end_iso"] is None


def test_completing_a_series_stops_its_future_occurrences(cal):
    rid = cal.create_reminder("Alex", "Weekly sync", at(2, 9),
                              recurrence="weekly")["reminder_id"]
    assert cal.complete_reminder(rid)["success"]
    assert cal.list_events(at(1, 0), at(40, 0))["count"] == 0
    assert cal.complete_reminder(rid)["success"] is False


def test_delete_removes_the_row_and_its_alerts(cal, tmp_path):
    rid = cal.create_reminder("Alex", "Gone", at(2))["reminder_id"]
    with sqlite3.connect(tmp_path / "enhanced.db") as c:
        c.execute("INSERT INTO reminder_alerts (reminder_id, occurrence_iso, channel) "
                  "VALUES (?, ?, 'email')", (rid, at(2)))
    assert cal.delete_reminder(rid)["success"]
    assert rows(tmp_path) == [] and rows(tmp_path, "SELECT * FROM reminder_alerts") == []
    assert cal.delete_reminder(rid)["success"] is False


def test_the_calendar_page_window_defaults_and_user_filter(cal):
    cal.create_reminder("Alex", "His", at(2))
    cal.create_reminder("Vilda", "Hers", at(2))
    assert {e["title"] for e in cal.list_events("", "")["events"]} == {"His", "Hers"}
    only = cal.list_events("not a date", "", user_name="Vilda")["events"]
    assert [e["title"] for e in only] == ["Hers"]
