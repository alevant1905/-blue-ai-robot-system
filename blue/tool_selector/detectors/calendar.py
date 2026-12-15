"""Calendar and events intent detector."""

import re
from typing import Dict, List, Optional
from .base import BaseDetector
from .gmail import asks_blue_to
from ..models import ToolIntent
from ..constants import ToolPriority
from ..utils import is_recall_question

# "Remind me" is two different requests wearing one phrase. "Remind me TO call
# her" schedules something; "remind me OF what we decided" asks to be told
# again. Treating both as scheduling turns a memory question into a calendar
# write — and because the tool is then forced, the model invents arguments to
# fill it. Asked "can you remind me of those ideas?", Blue created a reminder
# whose description listed four ideas it had made up (2026-07-31).
_RECALL_PHRASING_RE = re.compile(
    r"\bremind me\s+(?:of|about)\b"
    r"|\bremind me\s+(?:what|who|which|whose|where|why|how)\b"
    r"|\bremind me,?\s+(?:did|do|does|was|were|is|are|had|have)\b",
    re.I,
)

# A concrete future time turns recall-shaped phrasing back into a real
# scheduling request: "remind me about the dentist tomorrow at 3".
_FUTURE_TIME_RE = re.compile(
    r"\bin \d+\s*(?:minute|min|hour|day|week)"
    r"|\bat \d{1,2}(?::\d{2})?\s*(?:am|pm)?\b"
    r"|\b\d{1,2}\s*(?:am|pm)\b"
    r"|\btomorrow\b|\btonight\b|\blater\b"
    r"|\bthis (?:morning|afternoon|evening)\b"
    r"|\bnext (?:week|month|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
    r"|\bon (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.I,
)

# Past-tense framing means the thing already exists and is being asked about,
# not planned: "remind me what those ideas WERE".
_PAST_FRAMING_RE = re.compile(
    r"\b(?:were|was|had|used to|we discussed|you said|you had|you came up with"
    r"|talked about|last time|earlier|back then)\b",
    re.I,
)


# Saying "no need to set a reminder" must not set a reminder. Negation ahead of
# an imperative is a recurring failure in this codebase — the keyword matches
# and the "don't" in front of it is discarded. The plural too: "No need to set
# reminders for this…" (conversation_log 3177) set one, as "set reminder" was
# still a request inside "set reminders".
_REMINDER_DECLINED_RE = re.compile(
    r"\b(?:no need|don'?t|do not|dont|no|not)\b[^.!?]{0,24}"
    r"\b(?:set|make|create|add|need)\b[^.!?]{0,16}\breminders?\b"
    r"|\bno reminder\b"
    r"|\bwithout (?:a |any )?reminders?\b",
    re.I,
)


# "When is my meeting with X" is a schedule lookup, but the strong-signal list
# below only carried the possessive forms ("when is my", "when's the"), so
# "when is THE meeting with mark Humphries" and "when is OUR meeting" matched
# nothing — and while the library matcher was still claiming his name, they
# became document searches. "What time is my class" went to get_local_time,
# which answers with the clock instead of the timetable.
#
# The event noun is required, so "when is the sun setting" is unaffected, and
# the "is/are/was" must sit close behind the question word, which keeps
# "when in class I will ask you to introduce yourself" out.
_EVENT_NOUN_ALT = (
    r"meeting|meetings|appointment|appointments|call|class|classes|lecture|"
    r"seminar|lunch|dinner|coffee|event|events|reminder|reminders|party|"
    r"practice|rehearsal|recital|game|flight|train|deadline"
)

# Direct question order: "what time IS the meeting", "when DOES the class
# start".
_WHEN_IS_EVENT_RE = re.compile(
    r"\b(?:when|what time)\b[^.?!]{0,12}\b(?:is|are|was|will|does|do|did)\b"
    r"[^.?!]{0,24}\b(?:%s)\b" % _EVENT_NOUN_ALT,
    re.I,
)

# Embedded question order, where the verb falls AFTER the noun: "do you
# remember what time the meeting is", "tell me when my class starts". Only
# the direct order was matched, so an embedded one fell past the guard to the
# clock, and "do you remember what time the meeting is" was answered with
# get_local_time — the exact confidently-wrong answer the direct pattern was
# written to stop.
# The event must be the SUBJECT, and a determiner is what marks it: "what
# time THE MEETING is", "when MY CLASS starts". Without that requirement,
# "when in class i will ask you to introduce yourself" matches on
# when . in class . will — the very sentence the direct pattern above was
# written to keep out.
_WHEN_EVENT_IS_RE = re.compile(
    r"\b(?:when|what time)\b[^.?!]{0,24}"
    r"\b(?:the|my|our|your|his|her|their|that|this)\s+(?:\w+\s+){0,1}"
    r"(?:%s)\b[^.?!]{0,16}"
    r"\b(?:is|are|was|will|starts?|begins?|ends?|finishes?)\b" % _EVENT_NOUN_ALT,
    re.I,
)


def is_schedule_time_question(msg_lower: str) -> bool:
    """True for "when is my meeting with X" / "what time is the class", in
    either direct or embedded question order."""
    text = msg_lower or ""
    return bool(_WHEN_IS_EVENT_RE.search(text)
                or _WHEN_EVENT_IS_RE.search(text))


# A bare " at " matched "look AT the syllabus", and with "class schedule" in
# the same message create_reminder tied search_documents (2026-09-24).
_AT_CLOCK_RE = re.compile(
    r"\bat\s+(?:\d{1,2}(?::\d{2}|h\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.|o['\u2019]?clock)?\b"
    r"|\d{3,4}\b|noon\b|midnight\b"
    r"|(?:half|quarter)\s+(?:past|to)\s+\w+"
    # "at three", "at eleven thirty" \u2014 but not "at one of the schedules",
    # "at one point"
    r"|(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b"
    r"(?!\s+(?:of|point|time|another|less|more|least|most|stage|end|side|level|way)\b))",
    re.I)


def _has_time(msg_lower: str) -> bool:
    return (any(t in msg_lower for t in _TIME_INDICATORS)
            or bool(_AT_CLOCK_RE.search(msg_lower)))


_TIME_INDICATORS = (
    'tomorrow', 'today', 'tonight', 'this afternoon',
    'this evening', 'this morning',
    'next week', 'next monday', 'next tuesday', 'next wednesday',
    'next thursday', 'next friday', 'next saturday', 'next sunday',
    'on monday', 'on tuesday', 'on wednesday',
    'on thursday', 'on friday', 'on saturday', 'on sunday',
    'in an hour', 'in a few hours', 'in 30 min', 'in 15 min',
)

_EVENT_NOUNS = (
    'meeting', 'appointment', 'call with', 'event',
    'lunch with', 'dinner with', 'coffee with',
)


# Asking about an event, or talking about one that already happened.
_EVENT_QUESTION_RE = re.compile(
    r"^\s*(?:(?:blue|hey|so|and|ok(?:ay)?|um+)[,\s]+)*"
    r"(?:who|what|when|where|which|why|how|do\s+you|did|was|were|had|"
    r"have\s+(?:i|we)|is\s+there|are\s+there|am\s+i)\b")
_PAST_EVENT_RE = re.compile(
    r"\b(?:was|were)\s+(?:meeting|having|at)\b|\bmet\b|\bdid\s+(?:i|we)\b")


_NEGATORS = ("don't", 'do not', 'dont', "won't", 'will not', 'never',
             "didn't", 'did not', "wouldn't", 'would not')


def _is_negated_at(msg_lower: str, pos: int) -> bool:
    """True if a negation sits immediately in front of the verb at `pos`."""
    window = msg_lower[max(0, pos - 14):pos]
    return any(n in window for n in _NEGATORS)


def is_reminder_declined(msg_lower: str) -> bool:
    """True when the user explicitly said NOT to set a reminder.

    Shared by every detector that can produce create_reminder. Keeping a
    private copy in each is how "can you remind me of those ideas?" survived a
    fix to only one of them."""
    return bool(_REMINDER_DECLINED_RE.search(msg_lower or ""))


def is_reminder_recall_request(msg_lower: str) -> bool:
    """True when "remind me ..." asks to be TOLD something, not reminded later.

    Recall phrasing wins unless the message also names a concrete future time
    and is not framed in the past tense — so "remind me about the dentist
    tomorrow at 3" still schedules, while "remind me what we agreed" does not.
    """
    text = msg_lower or ""
    if not _RECALL_PHRASING_RE.search(text):
        return False
    if _PAST_FRAMING_RE.search(text):
        return True
    return not _FUTURE_TIME_RE.search(text)


# A reminder asked of Blue, as the request must be worded for a reply that
# CLAIMS one to be turned into a real create_reminder (bluetools.
# _user_requested_action). It used to be enough for "remind", "reminder",
# "event", "appointment", "calendar", "schedule" or "book" to sit anywhere in
# the message, inside other words too, with no "don't" read: "any new email
# about my dentist appointment?" answered "…Reminder set for your cleaning on
# Friday at 3 PM" ran create_reminder, and so did "don't remind me about the
# dentist", "that reminds me of my grandmother's kitchen", "Can you remind me
# of those ideas?" (the 07-31 recall request that became an invented
# reminder), "I'll eventually get to the textbook chapter" and a mail saying
# "no need for a reminder" (review of c21427e). Now the verb must be asked of
# Blue, read as a mail request is (gmail.asks_blue_to): it opens its clause
# after "can you", "please", "I want you to"…, follows "and" after another
# instruction, or comes straight after "can you" or "I want you to" in a
# run-on ("I have a meeting at 9:15 I want you to set a reminder…").
# "don't remind me", "no need to set reminders" and "I'll remind you" are not
# asked, and "remind me of/what/who…" asks to be told
# (is_reminder_recall_request).
_SET_REMINDER_ASK_RE = re.compile(
    r"\b(?:set|add|make|create|give|send|put|start)\s+"
    r"(?:(?:me|us|him|her|them|up|a|an|another|the|that|this|it|quick|new"
    r"|little)\s+){0,3}(?:reminders?|timers?|alarms?)\b"
    # "add it to my calendar", "put the dentist on the schedule"
    r"|\b(?:add|put)\s+(?:[\w'-]+\s+){0,5}?(?:to|on|in|into)\s+(?:my|the|our)\s+"
    r"(?:calendar|schedule|agenda)\b"
    r"|\bschedule\s+(?:me\s+)?(?:a|an|the|my|our|that|this|it)\b"
    r"|\b(?:wake|ping|nudge)\s+(?:me|us)\b"
    r"|\bremember\s+to\b"
    r"|\b(?:don't|dont|do not|never)\s+let\s+(?:me|us)\s+forget\b"
    r"|\b(?:don't|dont|do not|never)\s+forget\s+to\s+remind\b"
    # "I need a reminder to…", "I'd like an alarm at 6"
    r"|\bi\s+(?:need|want|would like|'d like)\s+(?:a|an|another)\s+(?:quick\s+)?"
    r"(?:reminder|timer|alarm)\b"
    # "Reminder for 3 PM please", "a reminder to call mom at 4"
    r"|(?<![\w'])(?:(?:an?|another)\s+)?(?:quick\s+)?reminders?\s+"
    r"(?:for|to|at|about|in|on|tomorrow|tonight|this|next)\b")
_REMIND_ASK_RE = re.compile(r"\bremind\s+(?:me|us|him|her|them)\b")
_REMIND_SOMEONE_RE = re.compile(r"\bremind\s+(?:us|him|her|them)\b")
# A request frame right before the verb, mid-sentence.
_FRAME_BEFORE_RE = re.compile(
    r"(?:\b(?:can|could|would|will)\s+you(?:\s+please)?|\bplease"
    r"|\bi\s+(?:want|need|would like)\s+you\s+to|\bi'd like you to)\s*$")


def _asked_mid_clause(text: str, pattern) -> bool:
    return any(_FRAME_BEFORE_RE.search(text[:m.start()])
               for m in pattern.finditer(text))


def asks_for_reminder(msg_lower: str) -> bool:
    """True if this message asks Blue to set a reminder (or a timer, an
    alarm, a calendar entry). Not a reminder declined or asked about, and not
    "remind me of…", which asks to be told."""
    text = (msg_lower or "").lower().replace("’", "'")
    if not text.strip() or is_reminder_declined(text):
        return False
    if (asks_blue_to(text, _SET_REMINDER_ASK_RE)
            or _asked_mid_clause(text, _SET_REMINDER_ASK_RE)):
        return True
    return ((asks_blue_to(text, _REMIND_ASK_RE)
             or _asked_mid_clause(text, _REMIND_ASK_RE))
            and not is_reminder_recall_request(
                _REMIND_SOMEONE_RE.sub("remind me", text)))


class CalendarDetector(BaseDetector):
    """Detects calendar and event-related intents."""

    def detect(self, message: str, msg_lower: str, context: Dict) -> List[ToolIntent]:
        intents = []

        # Cancel runs first — phrases like "cancel my dentist reminder"
        # contain the word "reminder" and would otherwise also match the
        # list/create paths. Returning early here avoids that ambiguity.
        cancel = self._detect_cancel(msg_lower)
        if cancel:
            return [cancel]

        reschedule = self._detect_reschedule(msg_lower)
        if reschedule:
            return [reschedule]

        create_event = self._detect_create_event(msg_lower)
        if create_event:
            intents.append(create_event)

        list_events = self._detect_list_events(msg_lower)
        if list_events:
            intents.append(list_events)

        return intents

    def _detect_cancel(self, msg_lower: str) -> Optional[ToolIntent]:
        # Cancellation = a cancel verb appearing before a schedule noun.
        # Substring-only matching ("cancel ... reminder") is too rigid for
        # phrases like "cancel my dentist reminder" or "delete the 5pm
        # reminder", so we check both: a verb position and a noun position,
        # and require verb-before-noun (avoids matching "I have a reminder
        # to cancel my subscription").
        cancel_verbs = (
            'cancel ', 'delete ', 'remove ', 'scratch ', 'drop ',
            'nevermind ', 'never mind ', 'forget ', 'call off',
        )
        schedule_nouns = (
            'reminder', 'appointment', 'meeting', 'event',
        )

        verb_pos = -1
        for v in cancel_verbs:
            i = msg_lower.find(v)
            # "don't forget that I have a dentist appointment tomorrow" is
            # the OPPOSITE of a cancellation, and was cancelling one: the
            # negation sitting in front of the verb was never read. Same
            # shape as the two negation bugs already fixed in this file.
            while i != -1 and _is_negated_at(msg_lower, i):
                i = msg_lower.find(v, i + 1)
            if i != -1 and (verb_pos == -1 or i < verb_pos):
                verb_pos = i
        if verb_pos == -1:
            return None

        noun_pos = -1
        for n in schedule_nouns:
            i = msg_lower.find(n, verb_pos)
            if i != -1 and (noun_pos == -1 or i < noun_pos):
                noun_pos = i
        if noun_pos == -1 or noun_pos <= verb_pos:
            return None

        # Only fire if the noun is close-ish to the verb (within ~50 chars).
        # Prevents long compound sentences from accidentally triggering.
        if noun_pos - verb_pos > 50:
            return None

        return ToolIntent(
            tool_name='cancel_reminder',
            confidence=0.88,
            priority=ToolPriority.MEDIUM,
            reason='explicit cancellation request',
            extracted_params={},
        )

    def _detect_reschedule(self, msg_lower: str) -> Optional[ToolIntent]:
        # "move my 3pm to 4pm", "reschedule the meeting", "push the dentist to
        # next week", "revise my calendar to end CMDS4740 on August 4", "update
        # my schedule". Needs an edit verb near a schedule/calendar noun.
        # reschedule_reminder now self-resolves the reminder by title_query
        # (like cancel_reminder), so forcing it directly is safe — the model no
        # longer has to look up the numeric id first.
        verbs = (
            'reschedule', 'move my', 'move the', 'move that', 'push back',
            'push the', 'push my', 'postpone', 'bump ', 'shift my',
            'shift the', 'change the time', 'change my', 'change the',
            'rename the', 'revise', 'edit my', 'edit the', 'update my',
            'update the', 'end my ', 'end the ', 'set the end', 'change the end',
        )
        nouns = (
            'reminder', 'appointment', 'meeting', 'event', 'reservation',
            'calendar', 'schedule', 'class', 'course',
        )
        if any(v in msg_lower for v in verbs) and any(n in msg_lower for n in nouns):
            return ToolIntent(
                tool_name='reschedule_reminder',
                confidence=0.85,
                priority=ToolPriority.MEDIUM,
                reason='reschedule/edit request',
                extracted_params={},
            )
        return None

    def _detect_create_event(self, msg_lower: str) -> Optional[ToolIntent]:
        # Past-tense gate — never fire on retrospective statements like
        # "yesterday's meeting" or "I had a call at 3". Without this, the
        # rest of the detector would treat "I had a meeting at 3pm" as a
        # request to create a reminder.
        past_markers = (
            'yesterday', ' ago ', ' ago.', 'last week', 'last month',
            'last monday', 'last tuesday', 'last wednesday',
            'last thursday', 'last friday', 'last saturday', 'last sunday',
            'i had a ', 'we had a ', 'there was a ',
            'how was', "how'd", 'how did',
        )
        if any(p in msg_lower for p in past_markers):
            return None

        # Explicit refusal. "No need to set a reminder, but are you excited to
        # meet my students?" was creating one anyway — the word "reminder" was
        # enough, and the negation in front of it was never read.
        if _REMINDER_DECLINED_RE.search(msg_lower):
            return None

        # "Remind me of/what ..." asks to be told, not to be reminded. Firing
        # create_reminder here forces a write tool onto a memory question.
        if is_reminder_recall_request(msg_lower):
            return None

        # Strong signals — explicit reminder or event creation request.
        # Order doesn't matter; the first match decides confidence.
        strong_signals = (
            # Direct creation verbs (legacy)
            'create event', 'add event', 'schedule event',
            'create appointment', 'schedule meeting',
            'add to calendar', 'create reminder',
            # Natural English: verb + (article) + reminder
            'set a reminder', 'set reminder', 'set me a reminder',
            'make a reminder', 'make me a reminder',
            'add a reminder', 'create a reminder',
            'give me a reminder', 'give a reminder',
            # "Remind me" variants (trailing space avoids "remind men")
            'remind me ',
            # An action to perform later is a reminder even with no time on
            # it: "remember to call the dentist".
            'remember to ',
            "don't let me forget",
        )
        if any(s in msg_lower for s in strong_signals):
            return ToolIntent(
                tool_name='create_reminder',
                confidence=0.92,
                priority=ToolPriority.MEDIUM,
                reason='explicit reminder request',
                extracted_params={},
            )

        # Memory-aid framings. These are NOT scheduling language on their own
        # — they are how you ask Blue to retain a fact. "Can you remember her
        # email is stella@..." was scheduling a reminder at 0.92, outbidding
        # add_contact; "please remember Athena is eleven" would have done the
        # same to remember_fact. A reminder needs something to happen AT, so
        # these fire only alongside a time or an event; otherwise the turn
        # belongs to whichever detector stores facts.
        memory_aid_signals = (
            "don't forget that", 'can you remember', 'could you remember',
            'please remember', 'remember that i have',
            'remember that we have', 'remember that the',
            'remember that my',
        )
        if any(s in msg_lower for s in memory_aid_signals):
            if _has_time(msg_lower) or any(
                    n in msg_lower for n in _EVENT_NOUNS):
                return ToolIntent(
                    tool_name='create_reminder',
                    confidence=0.92,
                    priority=ToolPriority.MEDIUM,
                    reason='memory aid for a scheduled thing',
                    extracted_params={},
                )
            return None

        # Medium signal — declarative future-event statements like "I have
        # a meeting with Bob at 4pm". Requires a time indicator AND a
        # declarative pattern AND an event noun, so it doesn't fire on
        # ambiguous prose.
        # Below here nothing asked for a reminder; the message only mentions
        # a meeting and a time. A question about one is never a request to
        # create one: "do you remember who I was meeting with this morning?"
        # set a reminder to "check meeting notes" (2026-08-12).
        if (_EVENT_QUESTION_RE.search(msg_lower)
                or _PAST_EVENT_RE.search(msg_lower)
                or is_recall_question(msg_lower)):
            return None

        declarative_starts = (
            'i have a ', 'i have an ', 'we have a ', 'we have an ',
            "i've got a ", "we've got a ",
            'the meeting is', 'the call is', 'the appointment is',
        )
        has_time = _has_time(msg_lower)
        event_nouns = _EVENT_NOUNS
        if has_time:
            if (any(d in msg_lower for d in declarative_starts)
                    and any(n in msg_lower for n in event_nouns)):
                return ToolIntent(
                    tool_name='create_reminder',
                    confidence=0.78,
                    priority=ToolPriority.MEDIUM,
                    reason='declarative future event',
                    extracted_params={},
                )
            # Legacy fallback: time + schedule/meet/appointment keyword
            if any(v in msg_lower for v in ('schedule', 'meeting', 'appointment')):
                return ToolIntent(
                    tool_name='create_reminder',
                    confidence=0.75,
                    priority=ToolPriority.MEDIUM,
                    reason='time + schedule keyword',
                    extracted_params={},
                )

        return None

    def _detect_list_events(self, msg_lower: str) -> Optional[ToolIntent]:
        # Past-tense gate — "what did I have yesterday" is a retrospective
        # question, not a schedule lookup.
        past_markers = (
            'yesterday', 'last week', 'last month',
            'how was', "how'd", 'how did',
        )
        if any(p in msg_lower for p in past_markers):
            return None

        # Strong explicit phrasings — schedule / calendar / reminders /
        # agenda. Covers the natural ways a user asks "what's coming up?".
        strong_signals = (
            # Legacy explicit
            'show my calendar', 'list events', "what's on my calendar",
            'my schedule', 'show schedule', 'upcoming events',
            # Calendar/agenda variants
            "what's on my agenda", 'my agenda', 'on my agenda',
            "what's on today", "what's on tomorrow",
            "what's on this week", "what's on this weekend",
            # "what do I have …"
            'what do i have today', 'what do i have tomorrow',
            'what do i have this', 'what do i have on',
            'what do i have coming up', 'what i have today',
            # "anything …"
            'anything today', 'anything tomorrow', 'anything scheduled',
            'anything coming up', 'anything on my', 'anything planned',
            # "coming up"
            "what's coming up", 'what is coming up',
            'coming up today', 'coming up tomorrow', 'coming up this',
            # "what's next"
            "what's next", 'what is next', 'whats next',
            # Reminders
            'any reminders', 'my reminders', 'list reminders',
            'list my reminders', 'show reminders', 'show my reminders',
            'what reminders', 'what are my reminders', "what's my reminder",
            'pending reminders', 'upcoming reminders',
            # Plans
            'any plans', 'do i have plans', 'do i have any plans',
            'my plans for', 'plans for today', 'plans for tomorrow',
            # "when is my X" / "what time is my X"
            "when's my", 'when is my', 'what time is my',
            'when do i have', "when's the",
        )

        if any(s in msg_lower for s in strong_signals):
            return ToolIntent(
                tool_name='get_upcoming_reminders',
                confidence=0.90,
                priority=ToolPriority.MEDIUM,
                reason='explicit schedule/calendar query',
                extracted_params={'user_name': 'Alex'},
            )

        # "When is the/our meeting with X", "what time is my class" — asking
        # for the time OF a known event. Ranked above the clock and the
        # library, both of which used to take these.
        if is_schedule_time_question(msg_lower):
            return ToolIntent(
                tool_name='get_upcoming_reminders',
                confidence=0.92,
                priority=ToolPriority.HIGH,
                reason='asks the time of a scheduled event',
                extracted_params={'user_name': 'Alex'},
            )

        return None
