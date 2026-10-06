"""Day words written out as dates, and day arithmetic, computed in Python.

The model reads an old line in its prompt as if it were said now. On Friday
morning a Thursday-night memory, "i will explain how you work in more detail
tomorrow", put that explanation "tomorrow" again — 8 of 57 harness replies in
one run placed DH399 or "how I work" on the wrong day, while the same prompt's
schedule said "today at 11:30 AM". The J-space FOCUS line had the same
"tomorrow" in it and carried it into every turn. On the model of the time,
telling it which day a line was said did not help (bracketing the date: 3 of
3 still wrong); rewriting the word as the date it meant did (1 of 3, and 0 of
13 together with the <now> sentence that says what the resolutions are for).

Nor can the model be trusted with the arithmetic: "October 28th is less than
six weeks away" (it was eleven), and with "tomorrow at 10:00 AM (in 1d 1h)"
in the prompt Blue said DH201 was "coming up in about an hour and a half",
twice (2026-10-06). Distances are worked out here and handed over in words.

Applied only to finished prompt lines, after every classifier has read the
raw words, and never to <remembered_days>, <earlier_answers>,
<last_conversation>, <dated_episode_recall> or the live thread.

Stdlib only: the memory module, the continuity routes and bluetools all use
it, and the harness loads it by file path.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, tzinfo
from typing import List, Optional, Tuple, Union

# Fixed English names: strftime's %a/%b follow the process locale.
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
             "Saturday", "Sunday")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")

When = Union[str, datetime, date, None]


def _local_date(value: When, tz: Optional[tzinfo] = None) -> Optional[date]:
    """The local calendar day of `value`.

    A naive datetime or ISO string is already local wall-clock time (the
    conversation log); an aware one (J-space stores UTC with +00:00) is
    converted to `tz`, the system's zone when None. A date is itself.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        return value
    else:
        try:
            moment = datetime.fromisoformat(
                str(value).strip().replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(tz)
    return moment.date()


def short_date(day: date, today: Optional[date] = None) -> str:
    """'Fri Sep 25'; the year is added when it is not `today`'s."""
    text = f"{_WEEKDAYS[day.weekday()][:3]} {_MONTHS[day.month - 1][:3]} {day.day}"
    if today is not None and day.year != today.year:
        text += f", {day.year}"
    return text


def long_date(day: date) -> str:
    """'Friday, October 9, 2026' — the form <now> uses."""
    return f"{_WEEKDAYS[day.weekday()]}, {_MONTHS[day.month - 1]} {day.day}, {day.year}"


def relation(day: date, today: date) -> str:
    """How `day` stands to `today`, in words: today, tomorrow, 3 days ago."""
    delta = (day - today).days
    if delta == 0:
        return "today"
    if delta == 1:
        return "tomorrow"
    if delta == -1:
        return "yesterday"
    if delta < 0:
        return f"{-delta} days ago"
    return f"in {delta} days"


# ---------------------------------------------------------------------------
# Day words in old lines
# ---------------------------------------------------------------------------

_DAY_WORD_RE = re.compile(
    r"\b(?P<word>tomorrow|tonight|today|yesterday)\b"
    r"(?:(?P<poss>['’]s)\b"
    r"|\s+(?P<part>morning|afternoon|evening|night)\b)?",
    re.I,
)
_OFFSETS = {"yesterday": -1, "today": 0, "tonight": 0, "tomorrow": 1}
# After these, "on" would be wrong or doubled: "until Fri Sep 25", not
# "until on Fri Sep 25"; "what's on Fri Sep 25", not "what's on on".
_NO_ON_BEFORE_RE = re.compile(
    r"\b(?:until|till|til|by|from|since|before|after|for|the|of|on|"
    r"through|than|into)\s+$",
    re.I,
)
# "Tomorrow is Friday" is the day as a subject: no "on" either.
_SUBJECT_AFTER_RE = re.compile(
    r"\s+(?:is|was|will|would|seems|seemed|feels|felt|looks|looked|has|had)\b",
    re.I,
)


def anchor_relative_days(text: str, said_at: When, now: When = None, *,
                         gloss: bool = True, force: bool = False,
                         tz: Optional[tzinfo] = None) -> str:
    """Rewrite today/tomorrow/tonight/yesterday in `text` as the dates they
    meant when `text` was said at `said_at`.

    'tomorrow' said Thu Sep 24 and read Fri Sep 25 becomes
    'on Fri Sep 25 (today)'; gloss=False leaves out the '(today)'.
    'tonight' becomes 'on the evening of …', 'tomorrow morning'
    'on the morning of …'. A possessive keeps its apostrophe and has no 'on'
    ("Fri Sep 25 (today)'s class"); so do the words after until/by/from/…
    and a day word that is the subject ("Fri Sep 25 is …"). A capital stays.

    Render mode (the default) leaves a line said on `now`'s own day as it
    is: its day words already mean what they say. force=True rewrites it
    too, for text that will be stored and read on later days.

    `said_at` and `now` may be naive local datetimes or ISO strings (the
    conversation log), aware ones or '+00:00' strings (J-space; converted to
    `tz`, the system zone when None), or dates. Unparseable `said_at`: the
    text comes back unchanged.
    """
    if not text:
        return text or ""
    said_day = _local_date(said_at, tz)
    if said_day is None:
        return text
    today = _local_date(now if now is not None else datetime.now(), tz)
    if today is None:
        return text
    if said_day == today and not force:
        return text
    if not _DAY_WORD_RE.search(text):
        return text

    def render(match: "re.Match[str]") -> str:
        if (_DATE_AFTER_RE.match(text, match.end())
                or _DATE_BEFORE_RE.search(text[:match.start()])):
            # "Tomorrow, Tuesday May 26" / "Sept 25 (tomorrow)": the line
            # names its day already, and a computed second one can contradict
            # it. A reply logged on Tue May 26 at 21:00 itself said
            # "Tomorrow, Tuesday May 26"; dated from its stamp, it read
            # "On Wed May 27, Tuesday May 26".
            return match.group(0)
        word = match.group("word")
        lower = word.lower()
        part = match.group("part")
        tail = ""
        if part and lower == "tonight":
            # "tonight evening": only "tonight" is a day word; keep the rest.
            tail = match.group(0)[len(word):]
            part = None
        day = said_day + timedelta(days=_OFFSETS[lower])
        stamp = short_date(day, today)
        if gloss:
            stamp += f" ({relation(day, today)})"
        part_of_day = "evening" if lower == "tonight" else (part or "").lower()
        if match.group("poss"):
            body = ((f"{stamp} {part_of_day}" if part_of_day else stamp)
                    + match.group("poss"))
        else:
            body = f"the {part_of_day} of {stamp}" if part_of_day else stamp
            if not (_NO_ON_BEFORE_RE.search(text[:match.start()])
                    or _SUBJECT_AFTER_RE.match(text, match.end())):
                body = "on " + body
        if word[0].isupper():
            body = body[0].upper() + body[1:]
        return body + tail

    return _DAY_WORD_RE.sub(render, text)


# ---------------------------------------------------------------------------
# Dates already written out: gloss the near ones
# ---------------------------------------------------------------------------

_WEEKDAY_ALT = (r"mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|"
                r"thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?")
_MONTH_ALT = (r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
              r"june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
              r"nov(?:ember)?|dec(?:ember)?")
# A written date right beside a day word (anchor_relative_days leaves it).
_DATE_AFTER_RE = re.compile(
    rf"\s*[,(—–-]?\s*(?:(?:{_WEEKDAY_ALT})\.?,?\s+)?"
    rf"(?:{_MONTH_ALT})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?\b",
    re.I,
)
_DATE_BEFORE_RE = re.compile(
    rf"\b(?:{_MONTH_ALT})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s*[(—–-]?\s*$",
    re.I,
)
_WEEKDAY_DATE_RE = re.compile(
    rf"\b(?:{_WEEKDAY_ALT})\.?,?\s+(?P<month>{_MONTH_ALT})\.?\s+"
    r"(?P<day>\d{1,2})(?:st|nd|rd|th)?\b"
    r"(?:,?\s+(?P<year>20\d\d)\b)?",
    re.I,
)
_MONTH_DAY_RE = re.compile(
    rf"\b(?P<month>{_MONTH_ALT})\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\b"
    r"(?:,?\s+(?P<year>20\d\d)\b)?",
    re.I,
)
_ISO_DATE_RE = re.compile(r"\b(?P<year>20\d\d)-(?P<month>\d\d)-(?P<day>\d\d)\b")
_ALREADY_GLOSSED_RE = re.compile(r"\s*\(|\s*[-–]\s*\d")


def _month_number(name: str) -> int:
    return [m[:3].lower() for m in _MONTHS].index(name[:3].lower()) + 1


def _nearest_date(month: int, day: int, year: Optional[str],
                  today: date) -> Optional[date]:
    """The date a month and day name: the given year, else the one nearest
    `today` (a "Jan 5" written in late December is next year's)."""
    try:
        if year:
            return date(int(year), month, day)
        candidates = []
        for y in (today.year - 1, today.year, today.year + 1):
            try:
                candidates.append(date(y, month, day))
            except ValueError:
                continue
        return min(candidates, key=lambda d: abs((d - today).days)) if candidates else None
    except ValueError:
        return None


def gloss_absolute_dates(text: str, now: When = None, *, window: int = 7,
                         tz: Optional[tzinfo] = None) -> str:
    """Add '(today)', '(yesterday)', '(in 3 days)'… after a 'Fri Sep 25' or
    'Friday, Sept 25' date within `window` days of now — keyed on the date,
    not the weekday, which a model-written line can get wrong. A date that is
    already glossed or opens a range ("Sep 25-27") is left alone."""
    if not text:
        return text or ""
    today = _local_date(now if now is not None else datetime.now(), tz)
    if today is None:
        return text

    def render(match: "re.Match[str]") -> str:
        if _ALREADY_GLOSSED_RE.match(text, match.end()):
            return match.group(0)
        day = _nearest_date(_month_number(match.group("month")),
                            int(match.group("day")), match.group("year"), today)
        if day is None or abs((day - today).days) > window:
            return match.group(0)
        return f"{match.group(0)} ({relation(day, today)})"

    return _WEEKDAY_DATE_RE.sub(render, text)


# How far before the day a forward-looking line was written one of its
# year-less dates may still lie: "how the Oct 5 class went", written Oct 6.
_LOOKBACK_DAYS = 31


def _written_date(month: int, day: int, year: Optional[str],
                  written_on: date) -> Optional[date]:
    """The date a line that looks ahead, written on `written_on`, meant by a
    month and day: a written year, else the first such date no more than a
    month before that day. "By Apr 30" and "the defense on Fri Jun 11",
    written Oct 6, are next year's; read as the nearest, each was a date gone
    by and retired the day it was written. The weekday beside a date does
    not pick the year: a model-written one can be wrong, and a year off is
    worse than a weekday off.
    """
    if not year:
        for y in (written_on.year - 1, written_on.year, written_on.year + 1):
            try:
                candidate = date(y, month, day)
            except ValueError:
                continue
            if candidate >= written_on - timedelta(days=_LOOKBACK_DAYS):
                return candidate
    return _nearest_date(month, day, year, written_on)


def _dates_at(text: str, today: date, written_on: Optional[date] = None
              ) -> List[Tuple[int, int, date]]:
    """(start, end, date) for each date written out in `text`, in order."""
    found: List[Tuple[int, int, date]] = []
    for match in _MONTH_DAY_RE.finditer(text):
        month, number = _month_number(match.group("month")), int(match.group("day"))
        day = (_written_date(month, number, match.group("year"), written_on)
               if written_on is not None
               else _nearest_date(month, number, match.group("year"), today))
        if day is not None:
            found.append((match.start(), match.end(), day))
    for match in _ISO_DATE_RE.finditer(text):
        try:
            found.append((match.start(), match.end(),
                          date(int(match.group("year")),
                               int(match.group("month")),
                               int(match.group("day")))))
        except ValueError:
            continue
    return sorted(found, key=lambda found_at: found_at[0])


def dates_named(text: str, now: When = None, *,
                tz: Optional[tzinfo] = None,
                written_on: Optional[date] = None) -> List[date]:
    """Every calendar date written out in `text` ('Fri Sep 25', 'September
    25th', '2026-09-25'), in order. Day words are not dates here.

    `written_on`: the day a line that looks ahead was written, for its
    year-less dates (_written_date)."""
    if not text:
        return []
    today = _local_date(now if now is not None else datetime.now(), tz)
    if today is None:
        return []
    return [day for _, _, day in _dates_at(text, today, written_on)]


# "on Fri Sep 25", "by Oct 9", "for Friday, Sept 25": a date that says when
# something happens. "the Fri Oct 2 report" only names one.
_WHEN_BEFORE_RE = re.compile(
    r"\b(?:on|for|by|until|till|due|this|next|coming)\s+"
    rf"(?:(?:{_WEEKDAY_ALT})\.?,?\s+)?$",
    re.I,
)
# A date that names an event the line looks back on, not when its own
# expectation happens. anchor_relative_days writes "yesterday's report" as
# "Mon Oct 5's report", "the report Alex submitted yesterday" as "submitted
# on Mon Oct 5", and "how the lecture went yesterday" as "went on Mon Oct 5";
# read as when, each FOCUS or NEXT EXPECTATION written so the next morning
# was retired by the pass that wrote it (review of P3-1, 2026-10-06).
_GLOSS = r"(?:\s*\([^)]*\))?"
_POSSESSIVE_AFTER_RE = re.compile(_GLOSS + r"['’]s\b", re.I)
# A participle that schedules is no past event ("the exam scheduled on Fri
# Oct 9"), and neither is a passive one ("will be graded on Fri Oct 9").
_SCHEDULING_WORDS = (r"scheduled|rescheduled|planned|booked|arranged|slated|"
                     r"moved|postponed|expected|timed|fixed|set|needed|"
                     r"required|based|due")
_PAST_VERB = (r"(?:went|was|were|had|did|happened|took place|turned out|ran|"
              r"came|met|taught|gave|held|wrote|sent|got|left|said|told|"
              rf"(?!(?:{_SCHEDULING_WORDS})\b)[a-z]{{2,}}ed)")
_PAST_VERB_BEFORE_RE = re.compile(
    r"(?<!\bbe\s)(?<!\bbeing\s)(?<!\bbeen\s)(?<!\bget\s)(?<!\bgets\s)"
    rf"\b{_PAST_VERB}\s+on\s+(?:(?:{_WEEKDAY_ALT})\.?,?\s+)?$",
    re.I,
)
_PAST_VERB_AFTER_RE = re.compile(_GLOSS + rf",?\s+{_PAST_VERB}\b", re.I)
# "how the class on Mon Oct 5 went", "feedback from the meeting on Fri Oct
# 2", "after the lecture on …": the expectation follows the dated event. The
# determiner keeps "back from Toronto on Fri Oct 9" an event.
_REFERENCE_BEFORE_RE = re.compile(
    r"\b(?:how|whether|after|from|about|following|regarding|since)\s+"
    r"(?:the|his|her|my|our|their|this|that|a|an|[a-z]+['’]s)\s+"
    r"(?:[\w-]+\s+){0,3}on\s+"
    rf"(?:(?:{_WEEKDAY_ALT})\.?,?\s+)?$",
    re.I,
)


def event_dates(text: str, now: When = None, *,
                tz: Optional[tzinfo] = None,
                written_on: Optional[date] = None) -> List[date]:
    """The dates in `text` written as when something happens.

    Not a possessive ("on Mon Oct 5's report"), a date after a past-tense
    verb ("went on Mon Oct 5") or before one ("the class on Mon Oct 5
    went"), or one inside "how / from / after the … on <date>": those name
    an event the line looks back on. `written_on` as for dates_named."""
    if not text:
        return []
    today = _local_date(now if now is not None else datetime.now(), tz)
    if today is None:
        return []
    found = []
    for start, end, day in _dates_at(text, today, written_on):
        before = text[:start]
        if not _WHEN_BEFORE_RE.search(before):
            continue
        if (_POSSESSIVE_AFTER_RE.match(text, end)
                or _PAST_VERB_AFTER_RE.match(text, end)
                or _PAST_VERB_BEFORE_RE.search(before)
                or _REFERENCE_BEFORE_RE.search(before)):
            continue
        found.append(day)
    return found


# ---------------------------------------------------------------------------
# Time to an event, in words (<upcoming_schedule>)
# ---------------------------------------------------------------------------

def _plural(n: int, unit: str) -> str:
    return f"{n} {unit}{'' if n == 1 else 's'}"


def time_until_words(start: datetime, now: datetime) -> str:
    """How far off `start` is, as a person would say it.

    'in 40 minutes', 'in 1 hour and 25 minutes' under two hours; later the
    same day 'in about 6 hours'; tomorrow 'about a day from now (26 hours)'
    ('about 10 hours from now' overnight); after that 'in 3 days' (calendar
    days). Never "1d 1h": with "(in 1d 1h)" a lecture 26 hours off was
    "coming up in about an hour and a half" (2026-10-06 harness, twice).
    """
    minutes = int((start - now).total_seconds() // 60)
    if minutes <= 0:
        # The schedule window overlaps now, so a running event is listed too.
        return "starting now" if minutes > -5 else "under way now"
    if minutes < 60:
        return f"in {_plural(minutes, 'minute')}"
    if minutes < 120:
        spare = minutes - 60
        return "in 1 hour" + (f" and {_plural(spare, 'minute')}" if spare else "")
    days = (start.date() - now.date()).days
    hours = int(minutes / 60 + 0.5)
    if days <= 0:
        return f"in about {hours} hours"
    if days == 1:
        # Said in hours alone, "about 26 hours from now" still came back as
        # "a little over two hours" and "about a day and a half" (2 of 3
        # replays of that turn); led by the day, 0 of 3.
        if hours < 18:
            return f"about {hours} hours from now"
        if hours <= 30:
            return f"about a day from now ({hours} hours)"
        return f"more than a day from now ({hours} hours)"
    return f"in {days} days"


# ---------------------------------------------------------------------------
# Day arithmetic the user's message asks for (<now>)
# ---------------------------------------------------------------------------

_ASKS_DAY_MATH_RE = re.compile(
    r"\bhow (?:many|much) (?:more )?(?:days?|weeks?|sleeps?|nights?|months?)\b"
    r"|\bhow (?:long|soon|far)\b[^?.!\n]{0,40}"
    r"\b(?:until|till|til|before|away|off|left|to go|from now|ago|since)\b"
    r"|\b(?:what|which) (?:day|date|weekday)\b"
    r"|\bwhat(?:['’]s| is| was) the date\b"
    r"|\b(?:days?|weeks?|sleeps?) (?:left|until|till|til|to go)\b",
    re.I,
)
_NAMED_WEEKDAY_RE = re.compile(
    r"\b(?:(?P<which>next|this|coming|last|this coming|this past)\s+)?"
    r"(?P<weekday>monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
    r"(?!s\b|['’]s\b)"
    rf"(?!,?\s+(?:{_MONTH_ALT})\b)",
    re.I,
)
_NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "a couple of": 2, "couple of": 2,
}
_NUMBER_ALT = r"\d{1,3}|" + "|".join(
    sorted(_NUMBER_WORDS, key=len, reverse=True))
_OFFSET_RE = re.compile(
    rf"\b(?:in\s+(?P<n1>{_NUMBER_ALT})\s+(?P<u1>days?|weeks?)"
    rf"|(?P<n2>{_NUMBER_ALT})\s+(?P<u2>days?|weeks?)\s+(?P<dir>from (?:now|today)|ago))\b",
    re.I,
)
_DAY_OF_MONTH_RE = re.compile(
    r"\bthe\s+(?P<ordinal>(?P<day>[12]\d|3[01]|[1-9])(?:st|nd|rd|th))\b", re.I)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


# Fixed and rule-based days the household asks about; Thanksgiving is
# Canada's (second Monday of October).
_OCCASIONS = (
    (re.compile(r"\bchristmas eve\b", re.I), "Christmas Eve",
     lambda y: date(y, 12, 24)),
    (re.compile(r"\b(?:christmas|xmas)\b(?! eve)", re.I), "Christmas",
     lambda y: date(y, 12, 25)),
    (re.compile(r"\bboxing day\b", re.I), "Boxing Day", lambda y: date(y, 12, 26)),
    (re.compile(r"\bnew year['’]?s\s+eve\b", re.I), "New Year's Eve",
     lambda y: date(y, 12, 31)),
    (re.compile(r"\bnew year(?!['’]?s?\s+eve\b)", re.I),
     "New Year's Day", lambda y: date(y + 1, 1, 1)),
    (re.compile(r"\bhallowe['’]?en\b", re.I), "Halloween",
     lambda y: date(y, 10, 31)),
    (re.compile(r"\bvalentine['’]?s(?: day)?\b", re.I), "Valentine's Day",
     lambda y: date(y, 2, 14)),
    (re.compile(r"\bcanada day\b", re.I), "Canada Day", lambda y: date(y, 7, 1)),
    (re.compile(r"\bremembrance day\b", re.I), "Remembrance Day",
     lambda y: date(y, 11, 11)),
    (re.compile(r"\bthanksgiving\b", re.I), "Thanksgiving (Canada)",
     lambda y: _nth_weekday(y, 10, 0, 2)),
)


# Which way a day asked about lies: "how many days since friday?", "what
# date was monday?", "what day was the 28th?" ask about one gone by. Read
# forward, "since friday" on Tue Oct 6 was put in <now> as "The coming
# Friday is Friday, October 9, 2026, 3 days from today" — under "do NOT
# recompute" — when it was Fri Oct 2, 4 days ago (review of P3-1).
_TENSE_CUE_RE = re.compile(
    r"(?P<back>\b(?:since|ago|was|were|did|had|been|last|past|went)\b)"
    r"|(?P<ahead>\b(?:until|till|til|before|is|are|will|does|do|away|left|"
    r"to go|from now|(?:what|when|it|that|there|how)['’]s)\b)",
    re.I,
)
_CLAUSE_END_RE = re.compile(r"[?.!;\n]")


def _asks_back(text: str, start: int, end: int) -> bool:
    """Whether the day named at text[start:end] is asked about as past: the
    nearest tense word before it in its sentence decides, else the first one
    after it ("friday was how many days ago?"); with none, it is ahead."""
    clause_start = max((m.end() for m in _CLAUSE_END_RE.finditer(text, 0, start)),
                       default=0)
    before = list(_TENSE_CUE_RE.finditer(text, clause_start, start))
    if before:
        return bool(before[-1].group("back"))
    clause_end = _CLAUSE_END_RE.search(text, end)
    after = _TENSE_CUE_RE.search(
        text, end, clause_end.start() if clause_end else len(text))
    return bool(after and after.group("back"))


def _last_before(today: date, make) -> date:
    """The occasion's most recent date before today."""
    for year in (today.year + 1, today.year, today.year - 1):
        day = make(year)
        if day < today:
            return day
    return make(today.year - 2)


def date_distance(target: date, today: date) -> str:
    """'22 days (3 weeks and 1 day) from today', 'TODAY', '4 days ago'."""
    days = (target - today).days
    if days == 0:
        return "TODAY"
    weeks, spare = divmod(abs(days), 7)
    span = _plural(abs(days), "day")
    if weeks:
        span += (f" ({_plural(weeks, 'week')}"
                 + (f" and {_plural(spare, 'day')}" if spare else "") + ")")
    return span + (" from today" if days > 0 else " ago")


def _next_on_or_after(today: date, make) -> date:
    """The occasion's next date, today included."""
    for year in (today.year - 1, today.year, today.year + 1):
        day = make(year)
        if day >= today:
            return day
    return make(today.year + 1)


def asked_date_lines(text: str, today: Optional[date] = None) -> List[str]:
    """Worked-out distances for the days a message asks about.

    Only when the message asks for day arithmetic ("how many days until…",
    "what day is…", "how long until…"): a weekday ("this Friday", "next
    Friday" — both readings, since people mean either — "last Friday"),
    "in 3 weeks" / "10 days from now", an ISO date, "the 28th", and a few
    holidays. A bare weekday, "the 28th" or a holiday asked about as past
    ("since friday", "what date was monday", "what day was the 28th") is the
    one gone by; otherwise the coming one. Month-name dates ("October 28th")
    are worked out for every message by bluetools._mentioned_date_intervals
    and are not repeated here.
    """
    if not text or not _ASKS_DAY_MATH_RE.search(text):
        return []
    if today is None:
        today = date.today()
    lines: List[str] = []
    seen: set = set()

    def add(line: str, key) -> None:
        if key in seen or len(lines) >= 6:
            return
        seen.add(key)
        lines.append(line)

    for match in _NAMED_WEEKDAY_RE.finditer(text):
        weekday = _WEEKDAYS.index(match.group("weekday").capitalize())
        which = (match.group("which") or "").lower()
        ahead = (weekday - today.weekday()) % 7
        name = _WEEKDAYS[weekday]
        if which in ("last", "this past"):
            day = today - timedelta(days=(today.weekday() - weekday) % 7 or 7)
            add(f"Last {name} was {long_date(day)}, {date_distance(day, today)}.",
                ("weekday", day))
        elif which == "next":
            first = today + timedelta(days=ahead or 7)
            second = first + timedelta(days=7)
            add(f"\"Next {name}\" can mean either: the coming one is "
                f"{long_date(first)} ({date_distance(first, today)}); the one "
                f"after is {long_date(second)} ({date_distance(second, today)}).",
                ("weekday", first))
        elif which == "" and _asks_back(text, match.start(), match.end()):
            day = today - timedelta(days=(today.weekday() - weekday) % 7 or 7)
            if ahead == 0:
                add(f"Today is {long_date(today)}; the {name} before was "
                    f"{long_date(day)}, {date_distance(day, today)}.",
                    ("weekday", day))
            else:
                add(f"The most recent {name} was {long_date(day)}, "
                    f"{date_distance(day, today)}.", ("weekday", day))
        else:
            day = today + timedelta(days=ahead)
            if ahead == 0:
                add(f"Today is {long_date(day)}; the next {name} after "
                    f"today is {long_date(day + timedelta(days=7))} "
                    f"({date_distance(day + timedelta(days=7), today)}).",
                    ("weekday", day))
            else:
                add(f"The coming {name} is {long_date(day)}, "
                    f"{date_distance(day, today)}.", ("weekday", day))

    for match in _OFFSET_RE.finditer(text):
        raw = (match.group("n1") or match.group("n2") or "").lower()
        unit = (match.group("u1") or match.group("u2") or "").lower()
        n = int(raw) if raw.isdigit() else _NUMBER_WORDS.get(raw)
        if not n:
            continue
        days = n * (7 if unit.startswith("week") else 1)
        back = (match.group("dir") or "").lower() == "ago"
        day = today - timedelta(days=days) if back else today + timedelta(days=days)
        said = f"{n} {unit}" + (" ago" if back else " from today")
        add(f"{said[0].upper()}{said[1:]} {'was' if back else 'is'} "
            f"{long_date(day)}.", ("offset", day))

    for match in _ISO_DATE_RE.finditer(text):
        try:
            day = date(int(match.group("year")), int(match.group("month")),
                       int(match.group("day")))
        except ValueError:
            continue
        add(f"{long_date(day)} is {date_distance(day, today)}.", ("date", day))

    for match in _DAY_OF_MONTH_RE.finditer(text):
        n = int(match.group("day"))
        # "December the 28th" / "the 28th of November" name their month;
        # a bare "the 28th" is the next one.
        named = (re.search(rf"\b(?P<month>{_MONTH_ALT})\.?\s*$",
                           text[:match.start()], re.I)
                 or re.match(rf"\s+of\s+(?P<month>{_MONTH_ALT})\b",
                             text[match.end():], re.I))
        if named:
            day = _nearest_date(_month_number(named.group("month")), n, None, today)
            if day is not None:
                add(f"{long_date(day)} is {date_distance(day, today)}.",
                    ("date", day))
            continue
        back = _asks_back(text, match.start(), match.end())
        year, month = today.year, today.month
        for _ in range(3):
            try:
                day = date(year, month, n)
                if (day < today) if back else (day >= today):
                    break
            except ValueError:
                pass
            month += -1 if back else 1
            if month > 12:
                year, month = year + 1, 1
            elif month < 1:
                year, month = year - 1, 12
        else:
            continue
        if back:
            add(f"The most recent {match.group('ordinal')} was "
                f"{long_date(day)}, {date_distance(day, today)}.", ("date", day))
        else:
            add(f"The next {match.group('ordinal')} is {long_date(day)}, "
                f"{date_distance(day, today)}.", ("date", day))

    for pattern, label, make in _OCCASIONS:
        found = pattern.search(text)
        if not found:
            continue
        if _asks_back(text, found.start(), found.end()):
            day = _last_before(today, make)
            add(f"{label} was {long_date(day)}, {date_distance(day, today)}.",
                ("occasion", label))
        else:
            day = _next_on_or_after(today, make)
            add(f"{label} is {long_date(day)}, {date_distance(day, today)}.",
                ("occasion", label))
    return lines
