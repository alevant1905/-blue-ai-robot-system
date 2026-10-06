"""Day words written out as dates, and day arithmetic, done in Python.

On Friday 2026-09-25 a Thursday-night memory, "i will explain how you work in
more detail tomorrow", put that explanation "tomorrow" again, and the J-space
FOCUS line did the same on every turn; the schedule said "today at 11:30 AM".
On 2026-10-06 at 8:23, with "tomorrow at 10:00 AM-12:50 PM (in 1d 1h)" in the
prompt, Blue said DH201 was "coming up in about an hour and a half", twice.
"""

from datetime import date, datetime, timezone

import pytest

from blue_relative_days import (anchor_relative_days, asked_date_lines,
                                dates_named, event_dates, gloss_absolute_dates,
                                time_until_words)

THU_NIGHT = datetime(2026, 9, 24, 21, 13)
FRI_MORNING = datetime(2026, 9, 25, 8, 37)


@pytest.mark.parametrize("said, read", [
    ("i will explain how you work in more detail tomorrow",
     "i will explain how you work in more detail on Fri Sep 25 (today)"),
    ("Tomorrow in DH399 we read Crawford.",
     "On Fri Sep 25 (today) in DH399 we read Crawford."),
    ("see you until tomorrow", "see you until Fri Sep 25 (today)"),
    ("today’s reading was long",
     "Thu Sep 24 (yesterday)’s reading was long"),
    ("tomorrow's class", "Fri Sep 25 (today)'s class"),
    ("the girls are at dance tonight",
     "the girls are at dance on the evening of Thu Sep 24 (yesterday)"),
    ("Tonight was fun", "The evening of Thu Sep 24 (yesterday) was fun"),
    ("tomorrow morning we start",
     "on the morning of Fri Sep 25 (today) we start"),
    ("what's on today?", "what's on Thu Sep 24 (yesterday)?"),
    ("Tomorrow is the deadline", "Fri Sep 25 (today) is the deadline"),
    ("the day after tomorrow", "the day after Fri Sep 25 (today)"),
    ("we talked about it yesterday",
     "we talked about it on Wed Sep 23 (2 days ago)"),
])
def test_a_day_word_said_yesterday_reads_as_its_date(said, read):
    assert anchor_relative_days(said, THU_NIGHT, FRI_MORNING) == read


def test_words_that_only_contain_a_day_word_are_untouched():
    assert anchor_relative_days("todays nowadays", THU_NIGHT,
                                FRI_MORNING) == "todays nowadays"


@pytest.mark.parametrize("said", [
    # Logged on Tue May 26 at 21:00 (conversation_log 3165), wrong at the
    # time; dated from its stamp it read "On Wed May 27, Tuesday May 26".
    "**Tomorrow, Tuesday May 26:** 10:00 AM lecture",
    "DH399 on Friday, Sept 25 (tomorrow)",
    "for tomorrow — Fri Sep 25",
    "A whole week from today—Saturday, June 13th.",
])
def test_a_day_word_beside_a_written_date_is_left_to_it(said):
    assert anchor_relative_days(said, THU_NIGHT, FRI_MORNING) == said


def test_dating_twice_changes_nothing():
    """The gloss is itself a day word ("(today)"); the date beside it keeps a
    second pass off it. Over the 1,123 logged lines with a day word, a second
    pass changed none."""
    once = anchor_relative_days("see you tomorrow, and tonight's plan",
                                THU_NIGHT, FRI_MORNING)
    assert anchor_relative_days(once, THU_NIGHT, FRI_MORNING) == once


def test_a_line_from_today_is_left_alone_unless_it_is_for_storage():
    said = datetime(2026, 9, 25, 7, 50)
    assert anchor_relative_days("DH399 tomorrow", said, FRI_MORNING) == "DH399 tomorrow"
    assert anchor_relative_days("DH399 tomorrow", said, FRI_MORNING,
                                gloss=False, force=True) == "DH399 on Sat Sep 26"


def test_the_stored_timestamp_forms_are_all_read():
    # conversation_log: naive local ISO; J-space: UTC with +00:00, read in
    # the local zone (01:13 UTC on the 25th is Thursday evening in Toronto).
    from zoneinfo import ZoneInfo
    toronto = ZoneInfo("America/Toronto")
    expected = "on Fri Sep 25 (today)"
    assert anchor_relative_days("tomorrow", "2026-09-24T21:13:00",
                                FRI_MORNING) == expected
    assert anchor_relative_days("tomorrow", "2026-09-25T01:13:00+00:00",
                                datetime(2026, 9, 25, 12, 37, tzinfo=timezone.utc),
                                tz=toronto) == expected
    assert anchor_relative_days("tomorrow", date(2026, 9, 24),
                                FRI_MORNING) == expected
    assert anchor_relative_days("tomorrow", "not a date", FRI_MORNING) == "tomorrow"
    assert anchor_relative_days("tomorrow", None, FRI_MORNING) == "tomorrow"


def test_a_written_date_near_now_is_glossed_by_its_date_not_its_weekday():
    friday = datetime(2026, 9, 25, 9, 0)
    assert gloss_absolute_dates("DH399 on Friday Sept 25", friday) == \
        "DH399 on Friday Sept 25 (today)"
    assert gloss_absolute_dates("the Wed Sep 30 lab", friday) == \
        "the Wed Sep 30 (in 5 days) lab"
    # The model named the wrong weekday: the date decides.
    assert gloss_absolute_dates("Monday, Sep 24", friday) == "Monday, Sep 24 (yesterday)"
    for left_alone in ("Fri Sep 25 (today)", "Thu Oct 8", "Sep 25-27",
                       "on Sep 25"):
        assert gloss_absolute_dates(left_alone, friday) == left_alone


def test_dates_named_reads_the_written_forms_in_order():
    assert dates_named("awaiting the Fri Sep 25 class, then Oct 9 and 2026-10-12",
                       date(2026, 10, 6)) == [
        date(2026, 9, 25), date(2026, 10, 9), date(2026, 10, 12)]
    # A "Jan 5" written in December is next year's.
    assert dates_named("Jan 5", date(2026, 12, 20)) == [date(2027, 1, 5)]


def test_event_dates_are_the_ones_that_say_when():
    today = date(2026, 10, 6)
    assert event_dates("class on Friday, Sept 25 and the lab by Oct 9", today) == [
        date(2026, 9, 25), date(2026, 10, 9)]
    assert event_dates("feedback on the Fri Oct 2 report", today) == []


# 2026-10-06 08:23, the corrections_flow capture.
TUE_0823 = datetime(2026, 10, 6, 8, 23)


@pytest.mark.parametrize("start, words", [
    (datetime(2026, 10, 7, 10, 0), "about a day from now (26 hours)"),
    (datetime(2026, 10, 7, 20, 0), "more than a day from now (36 hours)"),
    (datetime(2026, 10, 6, 9, 3), "in 40 minutes"),
    (datetime(2026, 10, 6, 9, 53), "in 1 hour and 30 minutes"),
    (datetime(2026, 10, 6, 9, 23), "in 1 hour"),
    (datetime(2026, 10, 6, 14, 30), "in about 6 hours"),
    (datetime(2026, 10, 9, 8, 30), "in 3 days"),
    (datetime(2026, 10, 6, 8, 22), "starting now"),
    (datetime(2026, 10, 6, 8, 0), "under way now"),
])
def test_time_to_an_event_is_plain_words(start, words):
    assert time_until_words(start, TUE_0823) == words


def test_tomorrow_morning_seen_from_the_evening_is_hours_away():
    assert time_until_words(datetime(2026, 10, 7, 8, 30),
                            datetime(2026, 10, 6, 22, 0)) == "about 11 hours from now"


TUESDAY = date(2026, 10, 6)


@pytest.mark.parametrize("asked, line", [
    ("how many days until friday?",
     "The coming Friday is Friday, October 9, 2026, 3 days from today."),
    ("what day was last friday",
     "Last Friday was Friday, October 2, 2026, 4 days ago."),
    ("how many sleeps until halloween?",
     "Halloween is Saturday, October 31, 2026, 25 days (3 weeks and 4 days) "
     "from today."),
    ("how many days till thanksgiving",
     "Thanksgiving (Canada) is Monday, October 12, 2026, 6 days from today."),
    ("what's the date in 3 weeks?", "3 weeks from today is Tuesday, October 27, 2026."),
    ("what day is the 28th?",
     "The next 28th is Wednesday, October 28, 2026, 22 days (3 weeks and 1 day) "
     "from today."),
    ("what day of the week is the 5th of january?",
     "Tuesday, January 5, 2027 is 91 days (13 weeks) from today."),
    ("how many days until 2026-12-01",
     "Tuesday, December 1, 2026 is 56 days (8 weeks) from today."),
    ("how many days until new year's eve",
     "New Year's Eve is Thursday, December 31, 2026, 86 days (12 weeks and 2 "
     "days) from today."),
])
def test_the_day_arithmetic_asked_for_is_worked_out(asked, line):
    assert asked_date_lines(asked, TUESDAY) == [line]


def test_next_friday_gives_both_readings():
    (line,) = asked_date_lines("how many days until next friday", TUESDAY)
    assert "October 9, 2026 (3 days from today)" in line
    assert "October 16, 2026 (10 days (1 week and 3 days) from today)" in line


@pytest.mark.parametrize("said", [
    "it's on wednesdays",                 # a weekly class, not a day asked about
    "see you friday",                     # no arithmetic asked for
    "is it friday?",
    "remind me on friday about the cord",
])
def test_no_arithmetic_unless_the_message_asks_for_it(said):
    assert asked_date_lines(said, TUESDAY) == []


# Review of P3-1 (2026-10-06): a bare weekday or "the 28th" asked about as
# past was read forward. On Tue Oct 6 "how many days since friday?" put "The
# coming Friday is Friday, October 9, 2026, 3 days from today" in <now>,
# under "do NOT recompute them"; it was Fri Oct 2, 4 days ago.
@pytest.mark.parametrize("asked, line", [
    ("how many days since friday?",
     "The most recent Friday was Friday, October 2, 2026, 4 days ago."),
    ("how many days ago was friday?",
     "The most recent Friday was Friday, October 2, 2026, 4 days ago."),
    ("friday was how many days ago?",
     "The most recent Friday was Friday, October 2, 2026, 4 days ago."),
    ("how many days since alex's party on friday?",
     "The most recent Friday was Friday, October 2, 2026, 4 days ago."),
    ("what date was monday?",
     "The most recent Monday was Monday, October 5, 2026, 1 day ago."),
    ("how long ago was saturday?",
     "The most recent Saturday was Saturday, October 3, 2026, 3 days ago."),
    ("how many days since tuesday?",
     "Today is Tuesday, October 6, 2026; the Tuesday before was Tuesday, "
     "September 29, 2026, 7 days (1 week) ago."),
    ("what day was the 28th?",
     "The most recent 28th was Monday, September 28, 2026, 8 days (1 week and "
     "1 day) ago."),
    ("how many days since the 1st?",
     "The most recent 1st was Thursday, October 1, 2026, 5 days ago."),
    ("how many days since christmas?",
     "Christmas was Thursday, December 25, 2025, 285 days (40 weeks and 5 "
     "days) ago."),
    # Asked ahead, still the coming one.
    ("how many days until friday?",
     "The coming Friday is Friday, October 9, 2026, 3 days from today."),
    ("what day does the 28th fall on?",
     "The next 28th is Wednesday, October 28, 2026, 22 days (3 weeks and 1 day) "
     "from today."),
])
def test_a_day_asked_about_as_past_is_the_one_gone_by(asked, line):
    assert asked_date_lines(asked, TUESDAY) == [line]


def test_each_day_asked_about_takes_its_own_tense():
    assert asked_date_lines("how many days until friday and since monday?",
                            TUESDAY) == [
        "The coming Friday is Friday, October 9, 2026, 3 days from today.",
        "The most recent Monday was Monday, October 5, 2026, 1 day ago."]


# Review of P3-1: the dates a FOCUS or NEXT EXPECTATION looks back on were
# read as when its event is, and the line was retired the day it was written.
@pytest.mark.parametrize("text", [
    "feedback on Mon Oct 5's reading report",
    "feedback on Mon Oct 5 (yesterday)'s reading report",
    "Alex will tell me how the DH201 lecture went on Mon Oct 5",
    "Alex will tell me how the class on Mon Oct 5 went",
    "the class on Mon Oct 5 was long",
    "Alex will share feedback from the meeting on Fri Oct 2",
    "the reading report Alex submitted on Mon Oct 5",
    "the class he taught on Mon Oct 5",
])
def test_a_date_a_line_looks_back_on_is_not_when(text):
    assert event_dates(text, date(2026, 10, 7)) == []


@pytest.mark.parametrize("text, day", [
    ("Alex will bring the cart to class on Fri Oct 2", date(2026, 10, 2)),
    ("the exam scheduled on Fri Oct 9", date(2026, 10, 9)),
    ("the reports will be graded on Fri Oct 9", date(2026, 10, 9)),
    ("Alex comes back from Toronto on Fri Oct 9", date(2026, 10, 9)),
])
def test_a_date_that_says_when_is_still_when(text, day):
    assert event_dates(text, date(2026, 10, 7)) == [day]


def test_a_line_that_looks_ahead_reads_a_yearless_date_forward():
    written = date(2026, 10, 6)
    assert dates_named("by Apr 30", written, written_on=written) == [date(2027, 4, 30)]
    assert dates_named("the defense on Fri Jun 11", written,
                       written_on=written) == [date(2027, 6, 11)]
    # A date up to a month before it was written is still this year's.
    assert dates_named("how the Oct 5 class went", written,
                       written_on=written) == [date(2026, 10, 5)]
    # Without a written day: the nearest, as before.
    assert dates_named("by Apr 30", written) == [date(2026, 4, 30)]
