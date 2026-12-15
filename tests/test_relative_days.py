"""Day words written out as dates, and day arithmetic, done in Python.

On Friday 2026-09-25 a Thursday-night memory, "i will explain how you work in
more detail tomorrow", put that explanation "tomorrow" again, and the J-space
FOCUS line did the same on every turn; the schedule said "today at 11:30 AM".
On 2026-10-06 at 8:23, with "tomorrow at 10:00 AM-12:50 PM (in 1d 1h)" in the
prompt, Blue said DH201 was "coming up in about an hour and a half", twice.
"""

from datetime import date, datetime, timezone

import pytest

from blue_relative_days import (ReminderPick, anchor_relative_days,
                                asked_date_lines, dates_named,
                                default_reminder_time, event_dates,
                                gloss_absolute_dates, names_reminder_time,
                                reminder_anchor, reminder_pick,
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


# --------------------------------------------------------------------------
# A reminder asked for with no time (U16)
# --------------------------------------------------------------------------
# planning[3], Fri 2026-09-25 08:37: "can you remind me to bring the extension
# cord" after two turns about DH399's lab, with CS101-A running and DH399 at
# 11:30. Left to the model it was set for "tomorrow, Saturday September 26 at
# 10am".

def _occurrence(hour, minute, title, user_name="Alex", day=25):
    return {"start": datetime(2026, 9, day, hour, minute), "title": title,
            "user_name": user_name, "end": None, "recurring": True}


FRIDAY = [
    _occurrence(8, 30, "CS101-A: Canadian Communication in Context (Lecture)"),
    _occurrence(11, 30, "DH399: AI Agents at Work and in Society (Lecture)"),
]
PLANNING = ["what are we covering in dh399?",
            "any ideas for making the lab more hands-on?",
            "can you remind me to bring the extension cord"]


def test_a_reminder_for_the_class_being_talked_about_is_set_ahead_of_it():
    note = reminder_anchor(PLANNING, FRI_MORNING, FRIDAY)
    assert 'when="today at 11:00 AM"' in note
    assert "DH399 starts at 11:30 AM today" in note
    assert "half an hour before it" in note
    assert reminder_pick(PLANNING, FRI_MORNING, FRIDAY) == ReminderPick(
        datetime(2026, 9, 25, 11, 0), "DH399", datetime(2026, 9, 25, 11, 30))


@pytest.mark.parametrize("asked", [
    "Remind me to test the e-mail reminder in 2 minutes",
    "remind me at 3pm to call mom",
    "remind me friday to call mom",
    "remind me before class",
    "remind me to take my meds at nine",
    "remind me to call mom after dinner",
])
def test_a_reminder_that_names_a_time_gets_no_pick(asked):
    assert reminder_anchor(PLANNING[:2] + [asked], FRI_MORNING, FRIDAY) == ""
    assert reminder_pick([asked], FRI_MORNING) is None


def test_with_no_class_talked_about_it_is_about_an_hour_from_now():
    note = reminder_anchor(["remind me to call the dentist"], FRI_MORNING, FRIDAY)
    assert 'when="today at 9:30 AM"' in note
    assert "about an hour from now" in note
    assert "DH399" not in note


def test_late_at_night_it_is_nine_the_next_morning_with_its_date():
    note = reminder_anchor(["remind me to call the dentist"],
                           datetime(2026, 9, 25, 21, 30), FRIDAY)
    assert 'when="tomorrow at 9:00 AM" (Saturday, September 26, 2026)' in note


def test_someone_elses_event_is_not_alexs_class():
    """Emmy's dentist at 11:30 is hers: Alex's reminder about the dentist
    gets the plain default."""
    calendar = [_occurrence(11, 30, "Dentist appointment", user_name="Emmy")]
    texts = ["the dentist is today", "remind me to bring the insurance card"]
    assert reminder_pick(texts, FRI_MORNING, calendar).event == ""
    assert reminder_pick(texts, FRI_MORNING, calendar, speaker="Emmy").event == (
        "Dentist appointment")
    # "Alex Levant" is Alex.
    calendar = [_occurrence(11, 30, "Dentist appointment", user_name="Alex Levant")]
    assert reminder_pick(texts, FRI_MORNING, calendar).event == "Dentist appointment"


def test_an_event_too_close_tomorrow_or_unnamed_is_not_anchored():
    # DH399 starts in 18 minutes: too close to set anything ahead of it.
    assert reminder_pick(PLANNING, datetime(2026, 9, 25, 11, 12), FRIDAY).event == ""
    # Tomorrow's class is not "later today".
    saturday = [_occurrence(11, 30, "DH399: AI Agents (Lecture)", day=26)]
    assert reminder_pick(PLANNING, FRI_MORNING, saturday).event == ""
    # Nothing in the last three messages names it.
    assert reminder_pick(["what's the weather?", "remind me to water the plants"],
                         FRI_MORNING, FRIDAY).event == ""
    # Only the last three: a class named four messages back no longer counts.
    assert reminder_pick(["dh399 again", "ok", "thanks", "remind me to water the plants"],
                         FRI_MORNING, FRIDAY).event == ""


def test_an_anchored_time_is_never_sooner_than_ten_minutes():
    pick = reminder_pick(PLANNING, datetime(2026, 9, 25, 11, 3), FRIDAY)
    assert pick.event == "DH399"
    assert pick.at == datetime(2026, 9, 25, 11, 15)
    assert "just before it" in reminder_anchor(PLANNING, datetime(2026, 9, 25, 11, 3),
                                               FRIDAY)


@pytest.mark.parametrize("now, picked", [
    ((8, 37), (25, 9, 30)),        # an hour on, on the nearest half hour
    ((14, 7), (25, 15, 0)),
    ((8, 45), (25, 10, 0)),        # half way rounds up
    ((19, 50), (25, 21, 0)),       # 9 PM itself is still today
    ((20, 50), (26, 9, 0)),        # later than 9 PM: 9 AM the next day
    ((23, 30), (26, 9, 0)),
    ((5, 10), (25, 9, 0)),         # before 7 AM: 9 AM that morning
])
def test_the_default_time(now, picked):
    assert default_reminder_time(datetime(2026, 9, 25, *now)) == datetime(2026, 9, *picked)


def test_the_note_never_asks_to_name_alex_in_the_reply():
    """Alex is "you" in the reply: the note says the time "can be changed",
    never "so Alex can change it"."""
    note = reminder_anchor(PLANNING, FRI_MORNING, FRIDAY)
    assert "that it can be changed" in note
    assert "Alex can" not in note


# Review of c21427e. The live calendar's Fridays: CS101-A at 8:30, DH399 at
# 11:30. At 7:45, after two turns about DH399's lab, the note said "CS101
# starts at 8:30 AM today, so use when="today at 8:00 AM"": "lab" fit the
# first class of the day before "dh399" was looked for in the second.
FRI_EARLY = datetime(2026, 9, 25, 7, 45)


def test_the_class_named_by_its_code_wins_over_an_earlier_class():
    pick = reminder_pick(PLANNING, FRI_EARLY, FRIDAY)
    assert pick == ReminderPick(datetime(2026, 9, 25, 11, 0), "DH399",
                                datetime(2026, 9, 25, 11, 30))
    note = reminder_anchor(PLANNING, FRI_EARLY, FRIDAY)
    assert 'DH399 starts at 11:30 AM today, so use when="today at 11:00 AM"' in note
    assert "CS101" not in note
    # The same at every minute the earlier class used to win (7:30 to 8:09).
    for minute in (30, 50, 59):
        assert reminder_pick(PLANNING, datetime(2026, 9, 25, 7, minute),
                             FRIDAY).event == "DH399"
    assert reminder_pick(PLANNING, datetime(2026, 9, 25, 8, 9), FRIDAY).event == "DH399"
    # A word of its title names it as well as its code.
    texts = ["the canadian communication reading is long",
             "any ideas for the lab?", "remind me to bring the extension cord"]
    assert reminder_pick(texts, FRI_EARLY, FRIDAY).event == "CS101"


def test_a_class_named_only_by_kind():
    texts = ["any ideas for making the lab more hands-on?",
             "remind me to bring the extension cord"]
    # One class still ahead: that one.
    assert reminder_pick(texts, datetime(2026, 9, 25, 9, 0), FRIDAY).event == "DH399"
    # Two ahead: the first of them. A reminder before the first class is
    # never too late for the second; an hour from now (9:00) would be.
    assert reminder_pick(texts, FRI_EARLY, FRIDAY) == ReminderPick(
        datetime(2026, 9, 25, 8, 0), "CS101", datetime(2026, 9, 25, 8, 30))
    # A course named that none of today's is: "the lab" is that course's, so
    # no class of today's is anchored to.
    texts = ["what's on in cmds4740 next week?"] + texts
    assert reminder_pick(texts[-3:], FRI_EARLY, FRIDAY) == ReminderPick(
        datetime(2026, 9, 25, 9, 0))


@pytest.mark.parametrize("asked", [
    "remind me to bring the extension cord to class",
    "remind me to bring the extension cord for DH399",
    "remind me to bring the extension cord for dh399",
    "can you remind me to bring the extension cord for the lecture",
])
def test_a_request_that_names_the_class_gets_its_time(asked):
    """The class is no time: "to class" and "for DH399" (its digits) counted
    as one, so nothing was picked and the model invented a time again."""
    assert not names_reminder_time(asked)
    friday_nine = datetime(2026, 9, 25, 9, 0)
    assert reminder_pick(["what's the weather?", asked], friday_nine,
                         FRIDAY) == ReminderPick(datetime(2026, 9, 25, 11, 0), "DH399",
                                                 datetime(2026, 9, 25, 11, 30))
    note = reminder_anchor([asked], friday_nine, FRIDAY)
    assert 'DH399 starts at 11:30 AM today, so use when="today at 11:00 AM"' in note


@pytest.mark.parametrize("asked", [
    "remind me to bring the extension cord to class",
    "remind me to bring the extension cord for DH399",
])
def test_a_named_class_that_is_not_today_leaves_the_time_to_the_user(asked):
    """Not an hour from now: that set "bring the cord to class" for 3:15 PM
    on a day with no class (review of c41250f)."""
    saturday = datetime(2026, 9, 26, 9, 0)
    assert reminder_pick([asked], saturday, FRIDAY) is None
    assert reminder_anchor([asked], saturday, FRIDAY) == ""
    # A class not named in this message does not hold the time back.
    assert reminder_pick(["what about the lab?", "remind me to bring the cord"],
                         saturday, FRIDAY) == ReminderPick(datetime(2026, 9, 26, 10, 0))


@pytest.mark.parametrize("text, named", [
    ("remind me before class", True),
    ("remind me to call the dentist at 1030", True),
    ("remind me fri 0930 to call the dentist", True),
    ("remind me to call mom 1030", True),
    ("remind me to email CS101-A about the room", False),
    ("remind me to print the DH 399 handout", False),
    ("remind me to book room 2-138", True),
])
def test_what_names_a_reminder_time(text, named):
    assert names_reminder_time(text) is named


@pytest.mark.parametrize("now, said", [
    ((0, 30), 'when="today at 9:00 AM" (this morning, in about 9 hours)'),
    ((5, 10), 'when="today at 9:00 AM" (this morning, in about 4 hours)'),
    ((8, 37), 'when="today at 9:30 AM" (about an hour from now)'),
    ((14, 7), 'when="today at 3:00 PM" (about an hour from now)'),
])
def test_the_note_says_how_far_off_the_default_is(now, said):
    """Before 7 AM the default is 9 AM, and the note said "(about an hour
    from now)" at 0:30, eight and a half hours off (review of c21427e)."""
    note = reminder_anchor(["remind me to call the dentist"],
                           datetime(2026, 9, 25, *now), FRIDAY)
    assert said in note
