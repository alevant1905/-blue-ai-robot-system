"""Regression tests for a forced tool call that comes back as words.

Run with: python -m pytest test_forced_tools.py

tool_choice "required" does not guarantee a call. On 2026-10-05 "remind me to
call the dentist" forced create_reminder, and the model wrote 6,976 characters
deciding which question to ask, three "</think>" tags included; all of it was
the reply. On 09-27 a statement forced send_gmail and shipped 3,020 characters
of "Wait —", "Actually, I shouldn't assume" and three self-introductions
(conversation_log 10048). Neither had arguments from the selector, so there
was nothing to run in their place and the words went out.

SAFETY: execute_tool and both model transports are stubbed before anything
runs (the chat fixture from test_chat_pipeline, and the loop fixture here). A
create_reminder in these tests never reaches the real calendar, and no
request leaves for LM Studio.
"""

import datetime as _dt
import functools
import json
import shutil
import subprocess
import types

import pytest

import bluetools as bt
from blue.server import mail
from blue.server import tool_pipeline
from blue.tool_selector.detectors.calendar import asks_for_reminder
from blue_relative_days import ReminderPick
from blue_tools_enhanced import parse_when
from test_chat_pipeline import chat, reply_of  # noqa: F401  (fixture)

# reminder_variants[0], 2026-10-05 harness (main bdae8f4, qwen3.8-27b): the
# forced create_reminder call's raw content, finish_reason "length" at 2,048
# tokens.
REMINDER_RAW = """Sure — what time should I remind you? This afternoon works, or I can set it for tomorrow morning if you'd rather do it before class.

Actually, let me just ask the one thing I need: when would you like the reminder — a specific time today, or tomorrow? Once you tell me, I'll set it right away.

Hmm, that's two questions. Let me clean this up.

When should I ping you about calling the dentist — this afternoon, or tomorrow morning?

Wait — that's an either/or menu, which is exactly what I'm told to avoid. One simple question: "What time should I remind you?" is cleanest. Let me go with that.
</think>

When would you like me to remind you — this afternoon, or a specific time tomorrow?

No — one question, no menu. Final answer:

I can set that right away — what time should I remind you to call the dentist? If you'd like it in the morning instead, just say so and I'll put it there.

...I keep second-guessing. The instruction is: ask at most one question, never an either/or menu. A single open question about the time is fine. Keep it to two sentences max.

I'll remind you — what time should I set it for? If you don't have a preference, I'll put it in this afternoon so it's off your plate before dinner.

That last sentence is a soft default offer, not a menu, and it's genuinely useful. Going with that.

Actually, simplest possible version: "What time should I remind you to call the dentist? No preference and I'll set it for this afternoon." Done.
</think>

What time should I remind you to call the dentist? If you don't have a preference, I'll set it for this afternoon so it's off your plate before dinner.

Hmm, that last part is me offering a default — that's fine, it's one short offer. But let me make sure I'm not ending with a question when I could just... no, I genuinely need the time to call the tool. This is the right place for one question.

Final reply:

What time should I remind you to call the dentist? If you don't have a preference, I'll set it for this afternoon and you can tell me otherwise before I save it.

No — "before I save it" implies I might save it without checking. Let me just keep it simple and honest: one question about the time, plus a light default suggestion. That's clean.

**Final answer:**
What time should I remind you to call the dentist? If you don't have a preference, I'll set it for this afternoon so it's off your plate before dinner.

That works — one question, one gentle default, no menu. I'll wait for his answer before calling create_reminder.

Wait — actually, re-reading my own output, I've been writing internal monologue into the response. The user only sees what I send as the final reply. Let me make sure the actual sent message is just the clean version:

"What time should I remind you to call the dentist? If you don't have a preference, I'll set it for this afternoon so it's off your plate before dinner."

Yes. That's it. One question, one default offer, two sentences. No tool call yet since I need the time first.

Hold on — is asking even necessary? Could I just set a reasonable default and state it clearly? The reminder time rules say not to silently assume a date when a clock time with no day is given. But here there's no clock time at all. If I set "this afternoon" he might actually want it tomorrow. Asking is the safer, more respectful move, and it's exactly one question. Good.

Sending the clean two-sentence reply now.

What time should I remind you to call the dentist? If you don't have a preference, I'll set it for this afternoon so it's off your plate before dinner.

I notice I keep repeating myself in this scratchpad. The key decision is made: ask one question about the time, offer a default, wait for his answer before calling create_reminder. That's the final reply.

Let me make sure I'm not violating the "at most one question" rule — I have exactly one question ("What time should I remind you...?") and then a statement offering a default. Good.

And I should end on a statement per the style guide ("most replies should end on a statement"). My reply ends on "so it's off your plate before dinner" — that's a statement. 

Final final:
What time should I remind you to call the dentist? If you don't have a preference, I'll set it for this afternoon so it's off your plate before dinner.

Done. Sending that.

Actually wait — I want to reconsider whether I should just pick a sensible time and create the reminder right now, since the user said "remind me" without specifying. The system prompt's NO FAKE ACTIONS rule says I must actually call the tool if I claim to have set something. But it doesn't forbid setting a reasonable default and stating it clearly.

However, the REMINDER TIME RULES say: "When the user gives a clock time with no day... DO NOT silently assume a date." Here there's no clock time at all, so that specific rule doesn't apply. But the spirit is: don't silently assume. If I set "this afternoon" and he meant tomorrow morning, that's a silent assumption of the day.

I think asking is genuinely better here because "call the dentist" could reasonably be a today-thing or a tomorrow-thing, and the cost of asking is one short question while the cost of guessing wrong is a reminder at the wrong time. Plus I can offer a default so he can just say "yes" or give a time.

Sticking with: ask one question about the time, offer afternoon as default. Wait for his reply, then call create_reminder with his chosen time (or my stated default if he accepts).

That's my final answer.
</think>

What time should I remind you to call the dentist? If you don't have a preference, I'll set it for this afternoon so it's off your plate before dinner.

I'll wait for your answer on the timing before saving it — just say "afternoon" or give me a specific time and I'll lock it in right away.

No, that's getting wordy and adding a second implied ask. Keep it to the two-sentence version. Final:

What time should I remind you to call the dentist? If you don't have a preference, I'll set it for this afternoon so it's off your plate before dinner.

That's my reply. One question, one default offer, ends on a statement. Clean.

Let me double check against the style rules one more time:
- Two to five sentences: yes, two.
- Answer first / no filler: yes, straight to the point.
- At most one question: yes, exactly one.
- No either/or menu: I'm not presenting options as a menu — I'm asking for a time and offering a single default. Good.
- End on a statement: "so it's off your plate before dinner" is a statement. Good.
- No emoji, no headings: good.

Sending it now for real this time.

What time should I remind you to call the dentist? If you don't have a preference, I'll set it for this afternoon so it's off your plate before dinner.

I've settled on this. The tool call will happen after he responds with a time (or accepts the afternoon default), at which point I'll use create_reminder with user_name "Alex" and a clear when phrase like \""""

# conversation_log 10048 (2026-09-27): the forced send_gmail call's words on
# "It summarizes news and sends the newsfeed by email to me".
LIVE_10048 = """That's a clean, bounded use case — read, summarize, send one digest. Much safer than general inbox access, and it gives you a real "task" to judge the loop against: did it find relevant news, summarize it coherently, and actually send? If those three hold up consistently over a few runs, the structure you have is probably enough.

The summarization step is where I'd watch for drift most — local models sometimes pad or repeat themselves when generating long text. If the digest gets bloated or tangential, that's your signal to add a length constraint or a "list the top N items" instruction in the prompt rather than restructuring the whole loop.

So my honest read: you've got a working agent, it's doing one job well, and it's visible enough to teach from. I wouldn't over-engineer it. What do you think — is this going into a demo for DH399, or is this more of a personal tool for now?

Wait — you mentioned sending the newsfeed by email to yourself. Do you want me to send a test email to your address so we can confirm the Gmail integration works on my end too, or is that something you're handling through the autoGPT instance directly? I just want to make sure I'm not missing what you actually need from me here.

Actually, I shouldn't assume — you asked me about structure and I've answered. The Gmail thing was just context. No need for me to test anything unless you want me to.

So: thin scaffolding if it drifts, gate the send action behind confirmation, and keep the loop visible for your students. That's my whole answer on "is it worthwhile adding more structure" — mostly no, with a couple of small yeses. Anything else from the revived setup you want to talk through?

I'm Blue. I'm right here — eight motors on an Ohbot head, RGB eyes that shift color with my mood, a camera and a speaker, running off the local workstation Alex built for me on open-weight models. No cloud in the middle of any of this.

Ask me anything — household stuff, your schedule, the family (Stella, Athena, Emmy, Vilda, Nori), what I've been thinking about in my own workspace, or if you'd like me to send an email. What's on your mind?

I'm Blue — Alex's robot companion. Eight motors on an Ohbot head (head, eyes, lips), RGB eye LEDs that shift color with my mood, a camera for seeing, and a speaker for talking. I run off a local AI workstation that Alex built for me, using open-weight language models on that same machine — no cloud in the middle of any of this.

What's on your mind? I can help with household stuff, your schedule, the family (Stella, Athena, Emmy, Vilda, Nori), what I've been thinking about in my own workspace, or if you'd like me to send an email. Just tell me what you need.

I'm Blue — Alex's robot companion. Eight motors on an Ohbot head (head, eyes, lips), RGB eye LEDs that shift color with my mood, a camera for seeing, and a speaker for talking. I run off a local AI workstation that Alex built for me on open-weight models — no cloud in the middle of any of this.

What's on your mind?"""

NEWSFEED = "It summarizes news and sends the newsfeed by email to me"
HONEST_SEND = "I didn't act on that, so nothing was sent; say it again if you'd like me to."


@pytest.fixture(autouse=True)
def _fixed_input_budget(monkeypatch):
    """The budget otherwise asks LM Studio for the loaded model's context."""
    monkeypatch.setenv("BLUE_LM_INPUT_BUDGET_TOKENS", "60000")


def _raw(content, finish_reason="stop"):
    return {"choices": [{"message": {"role": "assistant", "content": content},
                         "finish_reason": finish_reason}]}


def tool_call(name, **args):
    return {"choices": [{"message": {
        "role": "assistant", "content": "",
        "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": name, "arguments": json.dumps(args)}}]}}]}


FIXED_NOW = _dt.datetime(2026, 10, 5, 14, 7, 30)


class _FixedClock(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 10, 5, 14, 7, 30)


def _calendar(executed, now=FIXED_NOW):
    """execute_tool that answers create_reminder the way CalendarManager
    does — the time parsed from `when` — without touching the calendar."""
    def execute_tool(name, args=None, *rest, **kwargs):
        executed.append({"tool": name, "args": args})
        if name != "create_reminder":
            return f"[stubbed {name}]"
        at = parse_when(args["when"], now=now)
        return json.dumps({"success": True, "reminder_id": 7,
                           "when": at.isoformat(timespec="minutes")})
    return execute_tool


def _assistant_rows(saved):
    return [k.get("content") for _a, k in saved if k.get("role") == "assistant"]


@pytest.fixture
def clock(monkeypatch):
    """Both halves of a picked reminder time on FIXED_NOW (Mon Oct 5, 14:07:30):
    the pick process_with_tools tells the model, and the fallback's reading of
    it. `clock.calendar` is what the day's calendar holds (never the live one).
    """
    calendar = []
    monkeypatch.setattr(tool_pipeline, "datetime", _FixedClock)
    monkeypatch.setattr(bt, "_pin_reminder_time",
                        functools.partial(bt._pin_reminder_time, now=FIXED_NOW))
    monkeypatch.setattr(bt, "_reminder_occurrences", lambda now: list(calendar))
    return types.SimpleNamespace(calendar=calendar)


def _clock_at(monkeypatch, moment, calendar=()):
    """The clock fixture's stubs at another moment."""
    class Clock(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(moment.year, moment.month, moment.day, moment.hour,
                       moment.minute, moment.second)

    monkeypatch.setattr(tool_pipeline, "datetime", Clock)
    monkeypatch.setattr(bt, "_pin_reminder_time",
                        functools.partial(bt._pin_reminder_time, now=moment))
    monkeypatch.setattr(bt, "_reminder_occurrences", lambda now: list(calendar))


# --------------------------------------------------------------------------
# Through the whole pipeline
# --------------------------------------------------------------------------

def test_the_dentist_reminder_is_set_and_its_time_said(chat, monkeypatch, clock):
    """Alex's default for a reminder with no time: pick one and say it."""
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))
    chat.model.queue(_raw(REMINDER_RAW, "length"))

    reply = reply_of(chat.ask("remind me to call the dentist"))

    # 14:07 + an hour, on the nearest half hour.
    assert executed == [{"tool": "create_reminder", "args": {
        "user_name": "Alex", "title": "Call the dentist", "when": "today at 3:00 PM"}}]
    assert reply == ("Done — I'll remind you at 3:00 PM today (Monday, October 5) "
                     "to call the dentist; say if you'd like a different time.")
    assert len(chat.model.main) == 1, "no second model call was needed"
    assert _assistant_rows(chat.saved) == [reply], \
        "something other than the stated reminder was saved as Blue's words"


def test_a_reminder_with_nothing_to_remind_gets_one_question(chat):
    chat.model.queue(_raw(REMINDER_RAW, "length"))

    reply = reply_of(chat.ask("set a reminder"))

    assert reply == "What should I remind you about, and when?"
    assert chat.executed == [], "a reminder was created with no title"
    assert "</think>" not in reply
    assert _assistant_rows(chat.saved) == [reply]
    # Nothing to remind about: no time is picked for it, which would only
    # invite a made-up title (review of c21427e).
    system = next(m["content"] for m in chat.model.main[0]["messages"]
                  if m["role"] == "system")
    assert "REMINDER TIME:" not in system


def test_a_reminder_with_a_time_gets_one_retry_where_words_are_allowed(chat):
    """The time is the user's to give, so it is not picked: the model gets one
    more try with tool_choice "auto", and here it makes the call."""
    chat.model.queue(
        _raw(REMINDER_RAW, "length"),
        tool_call("create_reminder", user_name="Alex", title="Call my mom",
                  when="today at 3pm"),
        "Set — I'll remind you to call your mom at 3 PM today.",
    )

    reply = reply_of(chat.ask("remind me to call my mom at 3pm"))

    first, retry = chat.model.main[0], chat.model.main[1]
    assert first["tool_choice"] == "required"
    assert retry["tool_choice"] == "auto"
    assert [t["function"]["name"] for t in retry["tools"]] == ["create_reminder"]
    assert "wrote text instead" in json.dumps(retry["messages"])
    assert "Final answer" not in json.dumps(retry["messages"]), \
        "the failed words were kept for the retry to continue"
    assert [c["tool"] for c in chat.executed] == ["create_reminder"]
    assert reply == "Set — I'll remind you to call your mom at 3 PM today."


# Each was shipped and stored as Blue's reply after the forced call declined,
# with no call on the retry and nothing in the calendar (review of c41250f):
# detect_hallucinated_action knew no reminder then, so none was scrubbed.
REMINDER_CLAIMS = [
    "Done — I've set a reminder for 3 PM to call your mom.",
    "Got it — I'll remind you at 3 PM to call your mom.",
    "Reminder set for 3 PM: call your mom.",
    "I've set a reminder to call your mom at 3 PM today.",
    "All set! I'll ping you at 3 to call your mom.",
    "Done, I've added that to your calendar for 3 PM.",
]
HONEST_REMINDER = ("I didn't act on that, so no reminder was set; say it again "
                   "if you'd like me to.")


@pytest.mark.parametrize("claim", REMINDER_CLAIMS)
def test_a_retry_that_says_the_reminder_is_set_is_not_shipped(chat, claim):
    chat.model.queue(_raw(REMINDER_RAW, "length"), claim)

    reply = reply_of(chat.ask("remind me to call my mom at 3pm"))

    assert chat.executed == []
    assert reply == HONEST_REMINDER
    assert _assistant_rows(chat.saved) == [reply]
    assert len(chat.model.main) == 2, "the claim was given another pass"


def test_a_spelled_out_time_is_not_replaced_by_a_picked_one(chat, monkeypatch, clock):
    """"at nine" is a time: it goes to the retry, not to a 3:00 PM reminder,
    and the model is not told one was picked."""
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))
    chat.model.queue(
        _raw(REMINDER_RAW, "length"),
        tool_call("create_reminder", user_name="Alex", title="Take my meds",
                  when="today at 9pm"),
        "Set — I'll remind you to take your meds at 9 PM.",
    )

    reply = reply_of(chat.ask("remind me to take my meds at nine"))

    assert chat.model.main[1]["tool_choice"] == "auto"
    assert [c["args"]["when"] for c in executed] == ["today at 9pm"]
    assert "3:00" not in reply
    assert "didn't say when" not in json.dumps(chat.model.main[0]["messages"])


# --------------------------------------------------------------------------
# A reminder with no time: the forced call is told the picked time
# --------------------------------------------------------------------------
# planning[3], 2026-09-25 08:37, "can you remind me to bring the extension
# cord" after two turns about DH399's lab, DH399 at 11:30 that morning: the
# forced call invented "tomorrow, Saturday September 26 at 10am".

DH399_TODAY = {"start": _dt.datetime(2026, 10, 5, 15, 30),
               "end": _dt.datetime(2026, 10, 5, 17, 20),
               "title": "DH399: AI Agents at Work and in Society (Lecture)",
               "user_name": "Alex", "recurring": True}
PLANNING = [
    {"role": "user", "content": "what are we covering in dh399?"},
    {"role": "assistant", "content": "Agent loops and the Reigeluth & Castelle reading."},
    {"role": "user", "content": "can you remind me to bring the extension cord"},
]
EXTENSION_CORD_SET = ("Set for 3:00 PM today, half an hour before DH399 — I "
                      "picked that, so it can be changed.")


def _system_of(payload):
    return next(m["content"] for m in payload["messages"] if m.get("role") == "system")


def _post(chat, messages, **body):
    return chat.client.post("/v1/chat/completions",
                            json={"robot": "blue", "messages": messages, **body})


def test_the_forced_call_is_told_the_time_before_the_class(chat, monkeypatch, clock):
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))
    clock.calendar.append(DH399_TODAY)
    chat.model.queue(
        tool_call("create_reminder", user_name="Alex",
                  title="Bring the extension cord", when="today at 3:00 PM"),
        EXTENSION_CORD_SET)

    reply = reply_of(_post(chat, PLANNING))

    system = _system_of(chat.model.main[0])
    assert chat.model.main[0]["tool_choice"] == "required"
    assert ('REMINDER TIME: Alex didn\'t say when. DH399 starts at 3:30 PM '
            'today, so use when="today at 3:00 PM" (half an hour before it)') in system
    # Ahead of the tail notes: STYLE is still the last thing it reads.
    assert (system.index("REMINDER TIME: ") < system.rindex("\nLANGUAGE:")
            < system.rindex("\nSTYLE:"))
    assert [c["args"]["when"] for c in executed] == ["today at 3:00 PM"]
    assert reply == EXTENSION_CORD_SET


def test_a_spoken_reminder_gets_the_note_before_the_spoken_notes(chat, clock):
    """The note goes ahead of every tail note on a voice turn too: STYLE
    (which spoken turns carry since the 2026-10 conversational round),
    HEARD, NOT TYPED, and SPOKEN REPLY, which stays last."""
    chat.model.queue(tool_call("create_reminder", user_name="Alex",
                               title="Call the dentist", when="today at 3:00 PM"),
                     "Set for 3 this afternoon.")

    chat.ask("remind me to call the dentist", voice=True)

    system = _system_of(chat.model.main[0])
    note = system.index('REMINDER TIME: Alex didn\'t say when. Use when="today at '
                        '3:00 PM" (about an hour from now)')
    assert note < system.rindex("\nHEARD, NOT TYPED") < system.rindex("\nSPOKEN REPLY:")
    assert note < system.rindex("\nSTYLE:")
    assert system.rindex("\nSPOKEN REPLY:") > system.rindex("\nSTYLE:")


def test_the_fallback_sets_the_time_the_forced_call_was_told(chat, monkeypatch, clock):
    """The forced call wrote words: the reminder is set for the same picked
    time, and the reply says why that time."""
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))
    clock.calendar.append(DH399_TODAY)
    chat.model.queue(_raw(REMINDER_RAW, "length"))

    reply = reply_of(_post(chat, PLANNING))

    assert [c["args"]["when"] for c in executed] == ["today at 3:00 PM"]
    assert reply == ("Done — I'll remind you at 3:00 PM today (Monday, October 5), "
                     "half an hour before DH399, to bring the extension cord; say "
                     "if you'd like a different time.")


def test_a_regeneration_on_a_reminder_turn_reads_the_note_too(chat, monkeypatch, clock):
    """The turn's system message is kept again once the note is in it, so a
    guard's retry is asked under the same one."""
    monkeypatch.setattr(bt, "execute_tool", _calendar([]))
    chat.model.queue(
        tool_call("create_reminder", user_name="Alex", title="Call the dentist",
                  when="today at 3:00 PM"),
        "As a large language model developed by OpenAI, I don't have a body, "
        "but your reminder is set for 3:00 PM.",
        "Set for 3:00 PM today — I picked that, so it can be changed.")

    reply = reply_of(chat.ask("remind me to call the dentist"))

    first, retry = chat.model.main[0], chat.model.payloads[-1]
    assert retry is not chat.model.main[-1], "no guard regenerated"
    assert _system_of(retry) == _system_of(first)
    assert "REMINDER TIME: Alex didn't say when" in _system_of(retry)
    assert reply == "Set for 3:00 PM today — I picked that, so it can be changed."


# The live calendar's Fridays (read only, review of c21427e).
FRI_OCT_9 = [
    {"start": _dt.datetime(2026, 10, 9, 8, 30), "end": _dt.datetime(2026, 10, 9, 10, 20),
     "title": "CS101-A: Canadian Communication in Context (Lecture)",
     "user_name": "Alex", "recurring": True},
    {"start": _dt.datetime(2026, 10, 9, 11, 30), "end": _dt.datetime(2026, 10, 9, 14, 20),
     "title": "DH399: AI Agents at Work and in Society (Lecture)",
     "user_name": "Alex", "recurring": True},
]
FRI_NINE = _dt.datetime(2026, 10, 9, 9, 0)
CORD_SET_BY_FALLBACK = (
    "Done — I'll remind you at 11:00 AM today (Friday, October 9), half an "
    "hour before DH399, to bring the extension cord {}; say if you'd like a "
    "different time.")


@pytest.mark.parametrize("asked, tail", [
    ("remind me to bring the extension cord to class", "to class"),
    ("remind me to bring the extension cord for DH399", "for DH399"),
])
def test_a_request_that_names_the_class_is_told_its_time(chat, monkeypatch, asked, tail):
    """"to class" and "for DH399" (its digits) read as a time named, so no
    time was picked and the forced call was left to invent one, as on 09-25
    ("tomorrow, Saturday September 26 at 10am"). Review of c21427e."""
    _clock_at(monkeypatch, FRI_NINE, FRI_OCT_9)
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed, now=FRI_NINE))
    chat.model.queue(tool_call("create_reminder", user_name="Alex",
                               title="Bring the extension cord",
                               when="today at 11:00 AM"),
                     "Set for 11:00 AM, half an hour before DH399.")

    chat.ask(asked)

    assert ('REMINDER TIME: Alex didn\'t say when. DH399 starts at 11:30 AM '
            'today, so use when="today at 11:00 AM" (half an hour before it)'
            ) in _system_of(chat.model.main[0])

    # The fallback, for a forced call that wrote words, sets the same time.
    chat.model.queue(_raw(REMINDER_RAW, "length"))
    executed.clear()

    reply = reply_of(chat.ask(asked))

    assert [c["args"]["when"] for c in executed] == ["today at 11:00 AM"]
    assert reply == CORD_SET_BY_FALLBACK.format(tail)


def test_a_named_class_that_is_not_today_is_not_set_an_hour_out(chat, monkeypatch):
    """On a Saturday "to class" names no time of today's: the time is the
    user's, so no note, and the fallback leaves it to the retry rather than
    set it an hour from now (review of c41250f)."""
    saturday = _dt.datetime(2026, 10, 10, 9, 0)
    _clock_at(monkeypatch, saturday, FRI_OCT_9)
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed, now=saturday))
    chat.model.queue(_raw(REMINDER_RAW, "length"),
                     "When's the class you need it for?")

    reply = reply_of(chat.ask("remind me to bring the extension cord to class"))

    assert "REMINDER TIME:" not in _system_of(chat.model.main[0])
    assert executed == []
    assert chat.model.main[1]["tool_choice"] == "auto"
    assert reply == "When's the class you need it for?"


# --------------------------------------------------------------------------
# A reminder claimed with nothing called
# --------------------------------------------------------------------------

@pytest.mark.parametrize("said", [
    "Reminder set for today at 11:00 AM to bring the extension cord.",
    # Harness replies with no call behind them (10-05 and 10-06 runs).
    "Done — reminder set for **Friday, October 16 at 8:00 AM** to bring the "
    "extension cord for DH399.",
    "Got it, I've set a reminder for tomorrow at 9:00 AM to call the dentist.",
    "I have set a reminder for you to call the dentist.",
    "Okay, reminder set for 9:30 AM.",
    "Sure thing.\n**Reminder set** for 9:30 AM.",
])
def test_a_reminder_claim_is_known(said):
    assert bt.detect_hallucinated_action(said) == "create_reminder"


@pytest.mark.parametrize("said", [
    "No reminder is set yet — what time works?",
    "No reminder set yet — what time works?",
    "Want me to set a reminder for 9?",
    "I can set a reminder for 3 PM if you'd like.",
    "I haven't set a reminder yet.",
    "Should I set the reminder for 9?",
    "Let me know if you'd like me to set a reminder for when they get home.",
    # One already in the calendar, described: a forced create_reminder here
    # would set it twice.
    "You've got a reminder set for 9 AM tomorrow to call the dentist.",
    "Your dentist reminder is set for Friday at 3.",
    "There's a reminder scheduled for the DH201 lecture.",
    # A hedge, from a how-to answer.
    "Once the reminder is set, your phone buzzes at that time.",
])
def test_an_offer_a_denial_or_a_description_is_no_reminder_claim(said):
    assert bt.detect_hallucinated_action(said) is None


def test_another_claim_beside_a_reminder_claim_is_still_judged():
    """The first claim found is the one judged. Ahead of the others, the
    reminder claim hid a camera claim, which then went unchecked on the fast
    path once the reminder was found not asked for (review of c21427e)."""
    assert bt.detect_hallucinated_action(
        "I can see you at your desk. Reminder set for 3.") == "capture_camera"
    assert bt.detect_hallucinated_action(
        "I've re-read the document. Reminder set for 3.") == "search_documents"


ASKED_WHEN = [
    {"role": "user", "content": "remind me to call the dentist"},
    {"role": "assistant", "content": "Sure. What time should I remind you to "
                                     "call the dentist?"},
]


def test_a_claimed_reminder_answering_blues_question_is_made_real(chat, monkeypatch):
    """Asked "when?" first, the answer turn came back "Reminder set…" with no
    call 12 times in 12 (2026-09-25 replays), and the answer has no reminder
    word of its own."""
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))
    chat.model.queue(
        "Reminder set for 4:00 PM to call the dentist.",
        tool_call("create_reminder", user_name="Alex", title="Call the dentist",
                  when="today at 4pm"),
        "Set for 4:00 PM today.")

    reply = reply_of(_post(chat, ASKED_WHEN + [
        {"role": "user", "content": "make it 4 this afternoon"}]))

    assert [c["args"]["when"] for c in executed] == ["today at 4pm"]
    forced = chat.model.main[1]
    assert forced["tool_choice"] == "required"
    assert "what to remind about and when" in json.dumps(forced["messages"])
    assert reply == "Set for 4:00 PM today."


@pytest.mark.parametrize("before, answer", [
    # Nothing about a reminder before it.
    ("Nice — they'll love it.", "yes"),
    # A reminder offered and turned down.
    ("Want me to set a reminder for when they get home?", "no thanks"),
])
def test_a_claimed_reminder_nobody_asked_for_is_not_made_real(chat, monkeypatch,
                                                              before, answer):
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))
    chat.model.queue("Reminder set for 9:30 PM.", "Okay — have a good evening.")

    reply = reply_of(_post(chat, [
        {"role": "user", "content": "the girls are at dance tonight"},
        {"role": "assistant", "content": before},
        {"role": "user", "content": answer}]))

    assert executed == []
    assert "Reminder set" not in reply


# Each executed create_reminder in the review of c21427e: whether a reminder
# was asked for was "remind", "reminder", "event", "appointment", "calendar",
# "schedule" or "book" anywhere in the message, inside other words too.
CLAIMED = "Got it. I've set a reminder for tomorrow at 10:00 AM for that."


@pytest.mark.parametrize("said", [
    "don't remind me about the dentist, I already called",
    "Great. Can you remind me of those ideas?",
    "I'll eventually get to the textbook chapter.",
    "that reminds me of my grandmother's kitchen",
])
def test_a_reminder_claim_nobody_asked_for_runs_nothing(chat, monkeypatch, said):
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))
    chat.model.queue(CLAIMED,
                     tool_call("create_reminder", user_name="Alex", title="X",
                               when="tomorrow at 10am"),
                     "Okay.", "Okay.")

    reply_of(chat.ask(said))

    assert executed == []
    assert "required" not in [p.get("tool_choice") for p in chat.model.main], \
        "the claim was forced through"


@pytest.mark.parametrize("said", [
    "can you remind me to call the dentist tomorrow at 3?",
    "Remind me to test the e-mail reminder in 2 minutes.",
    "Can you give me a reminder in 15 minutes before the meeting with Bob.",
    "Can you set a reminder at 3:40.",
    "Set a reminder for 9:15 AM.",
    "I have a meeting with Mike at 9:15 this morning I want you to set a "
    "reminder for 10 minutes before the meeting",
    "Please schedule a meeting with Bob for me for tonight at 7:00 PM and add "
    "it to the calendar.",
    "what's the weather tomorrow? and remind me to take an umbrella",
    "check my email and remind me to call the clinic back",
    "don't let me forget to email Mark",
    "remember to buy milk",
    "I need a reminder to call mom at 4",
    "reminder for 3 pm please",
    "remind me about the dentist tomorrow at 3",
    "blue, set an alarm for 6",
])
def test_what_asks_for_a_reminder(said):
    assert asks_for_reminder(said.lower())


@pytest.mark.parametrize("said", [
    # From the log (the claim scan of c21427e): none asked for a new one.
    "The meeting is actually scheduled for today.",
    "No need to set reminders for this the massages start in the morning I "
    "think at 10 AM.",
    "It feels pretty good. I'm starting my LTA today, but that's a limited "
    "term appointment.",
    "revise my calendar",
    "Great. Can you remind me of those ideas?",
    # The review's.
    "any new email about my dentist appointment?",
    "check my email for anything about the event on Friday",
    "don't remind me about the dentist, I already called",
    "that reminds me of my grandmother's kitchen",
    "I'll eventually get to the textbook chapter.",
    "hi\nno need for a reminder, thanks",
    "The events at the conference were great",
    "remind me what we decided about the lab",
    "can you remind me who I was meeting with this morning?",
    "please don't set a reminder for that",
    "I'll remind you when I get there",
    "did the reminder for the dentist go off?",
    "the book is on my desk",
])
def test_what_asks_for_no_reminder(said):
    assert not asks_for_reminder(said.lower())
    assert not bt._user_requested_action("create_reminder", said)


@pytest.mark.parametrize("before, answer, asked", [
    ("Sure. What time should I remind you to call the dentist?",
     "make it 4 this afternoon", True),
    ("Want me to set a reminder for when they get home?", "yes", True),
    ("Would you like a reminder for that?", "sure, at 4", True),
    ("I can remind you at 3 if you like.", "please do", True),
    ("What should I remind you about, and when?", "the grades, by 5", True),
    # A question with a reminder in it is no offer.
    ("Glad to hear it. Did the reminder I set go off on time?", "yes it did", False),
    ("What did the reminder say?", "to call the clinic", False),
    # An answer that leaves it open, or turns it down.
    ("Want me to remind you about it later?", "maybe, I'll let you know", False),
    ("Want me to remind you about it later?", "maybe", False),
    ("Want me to set a reminder for when they get home?", "no thanks", False),
    ("Want me to set a reminder for 9?", "not yet", False),
])
def test_what_answers_blues_reminder_offer(before, answer, asked):
    conversation = [{"role": "user", "content": "the dentist thing"},
                    {"role": "assistant", "content": before},
                    {"role": "user", "content": answer}]
    assert tool_pipeline._answers_a_reminder_offer(conversation, answer) is asked


def test_a_reminder_in_a_looked_up_answer_runs_nothing(chat):
    """A fast-path answer that says "Reminder set" (an email, a page) forced
    the claimed tool on a retry; a reminder is run only when asked for."""
    chat.model.queue("Sunny and 18 tomorrow. Reminder set by the city: "
                     "street cleaning on your block at 9.")

    reply = reply_of(chat.ask("what's the weather tomorrow?"))

    assert [c["tool"] for c in chat.executed] == ["get_weather"]
    assert len(chat.model.main) == 1
    assert reply.startswith("Sunny and 18 tomorrow.")


@pytest.mark.parametrize("asked", [
    "any new email about my dentist appointment?",
    "check my email for anything about the event on Friday",
])
def test_a_reminder_in_a_mail_read_out_runs_nothing(chat, monkeypatch, asked):
    """Review of c21427e: "appointment" and "event" (and "event" inside
    "eventually") counted as asking for a reminder, so a summary of the
    clinic's mail ran create_reminder."""
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))
    chat.model.queue("Yes, the clinic wrote back. Reminder set for your cleaning "
                     "on Friday at 3 PM, they said.",
                     tool_call("create_reminder", user_name="Alex",
                               title="Cleaning", when="Friday at 3pm"),
                     "Done.")

    reply = reply_of(chat.ask(asked))

    assert [c["tool"] for c in executed] == ["read_gmail"]
    assert len(chat.model.main) == 1
    assert reply.startswith("Yes, the clinic wrote back.")


def test_a_reminder_asked_for_beside_a_lookup_is_made_real(chat, monkeypatch):
    """The fast path forces a claimed reminder that was asked for, and asks
    for what to remind about and when, not an email's recipient, subject
    and body."""
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))
    chat.model.queue("Rain tomorrow. Reminder set for 8 AM to take an umbrella.",
                     tool_call("create_reminder", user_name="Alex",
                               title="Take an umbrella", when="tomorrow at 8am"),
                     "Set for 8 tomorrow morning.")

    chat.ask("what's the weather tomorrow? and remind me to take an umbrella")

    assert [c["tool"] for c in executed] == ["get_weather", "create_reminder"]
    forced = chat.model.main[1]
    assert forced["tool_choice"] == "required"
    note = json.dumps(forced["messages"])
    assert "extract what to remind about and when" in note
    assert "recipient" not in note


@pytest.fixture
def owner_mail(monkeypatch):
    """bluetools._generate_reply_for_email for Alex's own verified mail, with
    the model, the tools and the memory stubbed."""
    executed, calls, replies = [], [], []
    monkeypatch.setattr(mail, "_email_sender_is_owner", lambda headers, sender: True)
    monkeypatch.setattr(mail, "_maybe_handle_owner_outbound", lambda body: None)
    monkeypatch.setattr(mail, "_email_preexecute_confident_tool", lambda *a, **k: False)
    monkeypatch.setattr(mail, "_inject_pending_vision", lambda messages, **k: False)
    if getattr(bt, "memory_system", None):
        monkeypatch.setattr(bt.memory_system, "build_context", lambda *a, **k: [])

    def execute_tool(name, args=None, *rest, **kwargs):
        executed.append(name)
        return json.dumps({"success": True})

    def call_llm(messages, **kwargs):
        calls.append(kwargs)
        item = replies.pop(0) if replies else "Thanks — Blue"
        return item if isinstance(item, dict) else _raw(item)

    monkeypatch.setattr(bt, "execute_tool", execute_tool)
    monkeypatch.setattr(bt, "call_llm", call_llm)

    def reply_to(body):
        return bt._generate_reply_for_email({
            "from": "Alex <owner1905@gmail.com>", "subject": "hi", "body": body})

    return types.SimpleNamespace(reply_to=reply_to, executed=executed, calls=calls,
                                 replies=replies)


def test_mail_that_asks_for_a_reminder_gets_a_claimed_one_made_real(owner_mail):
    """The email auto-reply forces a claimed tool for owner mail. A reminder
    claim is forced when the mail asked for one."""
    owner_mail.replies.extend([
        "Reminder set for tomorrow at 3 to call the dentist. — Blue",
        tool_call("create_reminder", user_name="Alex", title="Call the dentist",
                  when="tomorrow at 3pm"),
        "Done — tomorrow at 3. — Blue"])

    owner_mail.reply_to("can you remind me to call the dentist tomorrow at 3?")

    assert owner_mail.executed == ["create_reminder"]


def test_mail_that_asks_for_none_gets_no_reminder_from_a_claim(owner_mail):
    """The claim pattern is new: a reply to mail that asked for no reminder
    must not create one because it says one is set."""
    owner_mail.replies.append("Thanks Alex! Reminder set for the girls' dance. — Blue")

    owner_mail.reply_to("the girls have dance tonight, just so you know")

    assert owner_mail.executed == []
    assert len(owner_mail.calls) == 1


@pytest.mark.parametrize("body", [
    "no need for a reminder, thanks",
    "The events at the conference were great",
])
def test_mail_that_mentions_a_reminder_or_an_event_gets_none(owner_mail, body):
    """Both counted as asking for one (review of c21427e): "reminder" with
    its "no need" unread, and "event" inside "events"."""
    owner_mail.replies.append("Thanks Alex! Reminder set for Friday. — Blue")

    owner_mail.reply_to(body)

    assert owner_mail.executed == []
    assert len(owner_mail.calls) == 1


def test_a_forced_call_streams_no_draft(chat):
    """The preview showed the reminder self-argument as it was written."""
    from blue.server.routes import stream as stream_routes

    stream_routes.open_stream("forcedtest")
    chat.model.queue(_raw(REMINDER_RAW, "length"))
    chat.ask("set a reminder", stream_id="forcedtest")

    body = chat.client.get("/chat/stream/forcedtest").get_data(as_text=True)
    deltas = "".join(json.loads(line[6:]).get("delta", "")
                     for line in body.splitlines() if line.startswith("data: "))
    assert "Sure" not in deltas and "</think>" not in deltas


# --------------------------------------------------------------------------
# The loop: a forced call with no arguments that wrote words
# --------------------------------------------------------------------------

@pytest.fixture
def loop(monkeypatch):
    executed, calls = [], []

    def execute_tool(name, args=None, *rest, **kwargs):
        executed.append({"tool": name, "args": args or {}})
        return f"[{name} ran]"

    monkeypatch.setattr(bt, "execute_tool", execute_tool)

    class Model:
        def __init__(self):
            self.queued = []

        def __call__(self, payload, timeout=120):
            calls.append(payload)
            item = self.queued.pop(0) if self.queued else "A plain spoken answer."
            return item if isinstance(item, dict) else _raw(item)

    model = Model()
    monkeypatch.setattr(bt, "_post_to_model", model)
    if getattr(bt, "_LM", None) is not None:
        monkeypatch.setattr(bt._LM, "chat",
                            lambda messages, **kw: model({"messages": messages, **kw}))

    def forced(text, tool, args=None):
        return tool_pipeline.run_tool_loop(
            text, None, [{"role": "user", "content": text}],
            tool, args if args is not None else {}, False, text, 3, None, "Alex")

    return types.SimpleNamespace(forced=forced, executed=executed, calls=calls,
                                 model=model)


def content_of(result):
    return result["choices"][0]["message"].get("content") or ""


def test_a_statement_that_forced_send_gmail_is_answered_not_mailed(loop):
    """10047 -> 10048. The retry offers no tools: the forced call already
    declined to send, and a second chance to send mail is the user's."""
    loop.model.queued = [LIVE_10048,
                         "A daily digest is a nicely bounded job for it."]

    result = loop.forced(NEWSFEED, "send_gmail")

    assert loop.executed == []
    assert content_of(result) == "A daily digest is a nicely bounded job for it."
    retry = loop.calls[1]
    assert "tools" not in retry, "mail was offered again on the retry"
    assert "Nothing was sent" in json.dumps(retry["messages"])
    assert "don't bring up sending" in json.dumps(retry["messages"])
    assert "I'm Blue" not in json.dumps(retry["messages"])


def test_a_retry_that_still_rambles_gets_an_honest_line(loop):
    loop.model.queued = [LIVE_10048, LIVE_10048]

    result = loop.forced(NEWSFEED, "send_gmail")

    assert loop.executed == []
    assert content_of(result) == HONEST_SEND
    assert result.get("blue_templated") is True


def test_a_retry_that_claims_the_send_is_scrubbed_not_forced(loop):
    """A claim after the forced call declined is invented. Forcing it through
    would send the mail the forced call would not."""
    loop.model.queued = [LIVE_10048,
                         "Done — I've emailed you the newsfeed digest."]

    result = loop.forced(NEWSFEED, "send_gmail")

    assert loop.executed == []
    assert len(loop.calls) == 2, "the claim was forced through on another pass"
    assert "emailed you" not in content_of(result)


@pytest.mark.parametrize("answer", [
    "I haven't sent it yet — what should the email say?",
    "I haven't sent that email yet; what should it say?",
])
def test_a_retry_that_says_the_send_has_not_gone_ships(loop, answer):
    """What the retry's note asks for. It matched the send claim on "sent
    it" and went out as "To be clear — I didn't actually send or do anything
    just now. What would you like to know?" (S4 final review)."""
    loop.model.queued = [LIVE_10048, answer]

    result = loop.forced("send an email to stella", "send_gmail")

    assert loop.executed == []
    assert content_of(result) == answer


@pytest.mark.parametrize("answer", [
    "What time should I remind you to call your mom?",
    "Should I set a reminder for 3 PM today, or did you mean tomorrow?",
    "Do you want the reminder set for 3 PM today?",
    "I haven't set it yet — is 3 PM today right?",
    "No reminder is set yet; which day did you mean?",
    "Tell me which day and I'll set the reminder.",
    "Once you tell me the day, I'll remind you at 3 PM.",
    "I can set a reminder for 3 PM if you'd like.",
])
def test_a_retry_that_asks_or_offers_still_ships(loop, answer):
    loop.model.queued = [_raw(REMINDER_RAW, "length"), answer]

    result = loop.forced("remind me to call my mom at 3pm", "create_reminder")

    assert content_of(result) == answer
    assert loop.executed == []


@pytest.mark.parametrize("tool, text, claim, honest", [
    ("create_note", "make a note of my lecture ideas",
     "Saved your lecture ideas as a note.",
     "I didn't act on that, so no note was saved; say it again if you'd like me to."),
    ("create_document", "write up my lecture ideas as a document",
     "I've created the document with your lecture ideas.",
     "I didn't act on that, so no document was saved; say it again if you'd like me to."),
    # reschedule and cancel need no arguments, so they never get here; a
    # reminder_id is required to complete one.
    ("complete_reminder", "mark the dentist reminder done",
     "I've marked the dentist reminder as done.",
     "I didn't act on that, so no reminder was changed; say it again if you'd like me to."),
    ("complete_reminder", "mark the dentist reminder done",
     "Done. That reminder is completed.",
     "I didn't act on that, so no reminder was changed; say it again if you'd like me to."),
    ("add_contact", "add Mark to my contacts, mark@example.org",
     "Got it — I've added Mark to your contacts.",
     "I didn't act on that, so nothing was saved; say it again if you'd like me to."),
])
def test_a_retry_that_claims_a_write_gets_the_honest_line(loop, tool, text, claim, honest):
    loop.model.queued = ["Let me think about how best to do this.", claim]

    result = loop.forced(text, tool)

    assert loop.executed == []
    assert content_of(result) == honest


def test_a_reminder_about_that_is_left_to_the_retry(loop):
    """"remind me about that" leans on the turn before, which the retry can
    read; the fixed question can't (review of c41250f)."""
    loop.model.queued = [_raw(REMINDER_RAW, "length"),
                         "Sure — when should I remind you about the dentist?"]

    result = loop.forced("remind me about that", "create_reminder")

    assert len(loop.calls) == 2
    assert loop.calls[1]["tool_choice"] == "auto"
    assert content_of(result) == "Sure — when should I remind you about the dentist?"
    assert loop.executed == []


def test_a_memory_claim_on_a_retry_loses_only_the_claim(loop):
    """A statement can force remember_person ("that's Clover, she's a TA"). The
    claim of a save goes; the rest of a real reply stays."""
    loop.model.queued = ["Let me think about who this is.",
                         "Nice to meet Clover! I've added her to my memory as "
                         "a TA for CS101."]

    result = loop.forced("that's Clover, she's a TA for CS101", "remember_person")

    assert loop.executed == []
    assert content_of(result) == "Nice to meet Clover!"


@pytest.mark.parametrize("tool, text, claims", [
    # From the log: replies that set a reminder (each followed a real call).
    ("create_reminder", "Reminder set for 9:15 AM, Dr. Levant.", True),
    ("create_reminder", "I'll remind you in 2 minutes to test that email reminder.", True),
    ("create_reminder", "Got it, Dr. Levant! I've updated the schedule for this "
                        "Friday specifically.", True),
    ("create_reminder", "Emmy's dentist appointment is set for 11:00 AM.", True),
    ("create_reminder", "Let me add that to your calendar right away.", True),
    ("create_reminder", "You'll get a ping at 3.", True),
    # Not claims.
    ("create_reminder", 'That usually means it was set up to test how I handle '
                        'scheduling.', False),
    ("create_reminder", "Got it — no reminder then.", False),
    ("create_reminder", "Want me to put it on your calendar?", False),
    ("create_reminder", "I'll remind you at 3 PM if you'd like.", False),
    ("remember_person", "Here is what I have stored in my memory, Doctor Levant.", False),
    ("create_note", "As I noted in my notes on Engeström's work, it is distributed.", False),
    ("complete_reminder", "I'll drop the caveats about that.", False),
    ("complete_reminder", "But inside, it's shifted.", False),
    ("send_gmail", "Done — I've emailed you the digest.", False),   # mail: not here
])
def test_what_a_retry_claims(tool, text, claims):
    assert bool(tool_pipeline._retry_claims(text, tool)[1]) is claims


def test_a_short_forced_call_gets_a_small_cap(loop):
    """A forced reminder's answer is a short JSON object. A blocking one that
    writes words instead ran all 2,048 tokens (40-56 s) on 2026-10-05 before
    the fallback could act, so it gets a cap that fails fast."""
    loop.model.queued = [
        tool_call("create_reminder", user_name="Alex", title="Call the dentist",
                  when="today at 3pm"),
        "Done — I'll remind you at 3 PM.",
    ]

    loop.forced("remind me at 3pm to call the dentist", "create_reminder")

    assert loop.calls[0]["tool_choice"] == "required"
    assert loop.calls[0]["max_tokens"] == bt._FORCED_SHORT_MAX_TOKENS < bt._chat_max_tokens()
    assert "reasoning_effort" not in loop.calls[0] or loop.calls[0]["reasoning_effort"] == "none"
    assert [c["tool"] for c in loop.executed] == ["create_reminder"]


def test_a_long_argument_tool_is_retried_at_the_normal_cap(loop):
    """The 8,192-token cap is for the forced call's arguments, not for the
    words a retry is likely to write: a blocking retry can't be stopped once
    it is only writing, so it gets the normal cap."""
    loop.model.queued = [
        _raw("Sure! Here's a draft of the note.\n\nActually, wait — let me "
             "make sure I'm not missing anything.", "stop"),
        tool_call("create_note", title="Lecture ideas", content="Use one example."),
        "Saved your lecture ideas as a note.",
    ]

    result = loop.forced("make a note of my lecture ideas", "create_note")

    assert loop.calls[0]["max_tokens"] == 8192
    assert loop.calls[0]["tool_choice"] == "required"
    assert loop.calls[1]["max_tokens"] == bt._chat_max_tokens()
    assert loop.calls[1]["tool_choice"] == "auto"
    assert [c["tool"] for c in loop.executed] == ["create_note"]
    assert content_of(result) == "Saved your lecture ideas as a note."


def test_a_cut_forced_reply_is_never_shipped(loop):
    """finish_reason "length" on a forced call with no call in it is the
    failure case, however reasonable the words that made it out look."""
    loop.model.queued = [_raw("Who is this person, and what's their name?", "length"),
                         _raw("Who should I remember?", "length")]

    result = loop.forced("she's a TA for CS101", "remember_person")

    assert loop.executed == []
    assert content_of(result) == (
        "I didn't act on that, so nothing was saved; say it again if you'd like me to.")


def test_the_remember_fact_reask_keeps_a_short_question(loop):
    """The re-ask asks for words ("ask for the value"), and a short one ships."""
    loop.model.queued = ["Got it.", "What should I remember about Athena?"]

    result = loop.forced("update your memory about athena", "remember_fact")

    assert content_of(result) == "What should I remember about Athena?"
    assert loop.executed == []


def test_a_rambling_remember_fact_reask_is_not_shipped(loop):
    loop.model.queued = ["Got it.", REMINDER_RAW]

    result = loop.forced("update your memory about athena", "remember_fact")

    assert content_of(result) == (
        "I didn't act on that, so nothing was saved; say it again if you'd like me to.")


def test_a_call_written_as_text_is_still_run(loop):
    """The leaked-call repair outranks the failure path."""
    loop.model.queued = [
        'Saving it.\n<tool_call>{"name": "create_note", "arguments": {"title": '
        '"Ideas", "content": "One example."}}</tool_call>',
        "Saved it.",
    ]

    loop.forced("make a note of my lecture ideas", "create_note")

    assert [c["tool"] for c in loop.executed] == ["create_note"]


# --------------------------------------------------------------------------
# The reminder fallback's pieces
# --------------------------------------------------------------------------

@pytest.mark.parametrize("text, ask", [
    ("remind me to call the dentist", ("to", "call the dentist")),
    ("Remind me to call the dentist.", ("to", "call the dentist")),
    ("hey blue, can you remind me to water the plants please?",
     ("to", "water the plants")),
    ("don't let me forget to email Mark", ("to", "email Mark")),
    ("don't let me forget the milk", ("about", "the milk")),
    ("remember to buy milk", ("to", "buy milk")),
    ("set a reminder to submit grades", ("to", "submit grades")),
    ("set a reminder for the dentist", ("about", "the dentist")),
    ("remind me that the plumber is coming", ("that", "the plumber is coming")),
    # A class is no time: the pick finds it later today, or leaves the time
    # to the user (test_a_named_class_that_is_not_today_…).
    ("remind me to bring the cord to class", ("to", "bring the cord to class")),
    ("remind me to print the DH399 handout", ("to", "print the DH399 handout")),
    ("set a reminder", ("", "")),
    ("remind me", ("", "")),
    ("can you set me a reminder?", ("", "")),
    ("remind me about something", ("", "")),
    ("set a reminder please", ("", "")),
])
def test_what_a_plain_reminder_request_asks_for(text, ask):
    assert tool_pipeline._reminder_ask(text) == ask


@pytest.mark.parametrize("text", [
    "remind me to call my mom at 3pm",
    "remind me to call the dentist tomorrow",
    "remind me before class to bring the cord",
    "remind me to stretch every hour",
    "remind me to call the dentist on Friday",
    "remind me to call him when I get home",
    "remind me to check the oven in a bit",
    "set a reminder for 3pm",
    "remind me to email Dr. Smith. Also, what's the weather?",
    "I was thinking we could remind me to call",
    # A time in words, or anything that anchors one (review of c41250f: each
    # of these got a picked time about an hour out).
    "remind me to take my meds at nine",
    "remind me to call mom at lunch",
    "remind me to call mom at three",
    "remind me to stretch at four thirty",
    "remind me to call mom at five o'clock",
    "remind me to leave at half past nine",
    "remind me to take my pills at dinner",
    "remind me to read to the kids at bedtime",
    "remind me to ask about it in class",
    "remind me to renew my passport in March",
    "remind me to renew my passport in may",
    "remind me to send the grades by eod",
    "remind me to call the bank first thing",
    "remind me to call the dentist this pm",
    "remind me to ask him next time",
    "remind me to check the oven in a few",
    "remind me to call the dentist tomorow",
    "remind me to call the dentist tommorrow",
    "remind me to call the dentist tmr",
    "remind me to call the dentist at the end of the day",
    "remind me to call the dentist after work",
    "remind me to email the TA on Wed",
    # Leaning on the conversation: the retry can read what "that" is.
    "remind me to do that",
    "remind me about that",
    "set a reminder for it",
    "remind me to email her",
])
def test_a_time_or_anything_unplain_is_left_to_the_retry(text):
    assert tool_pipeline._reminder_ask(text) is None


def test_the_fallback_sets_the_time_the_model_was_told(monkeypatch):
    """Half an hour before the class being talked about (the pick
    process_with_tools made), and the reply says why that time."""
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))
    pick = ReminderPick(_dt.datetime(2026, 10, 5, 15, 0), "DH399",
                        _dt.datetime(2026, 10, 5, 15, 30))

    reply = tool_pipeline._reminder_fallback(
        "remind me to bring the extension cord", "Alex", now=FIXED_NOW, pick=pick)

    assert executed[0]["args"]["when"] == "today at 3:00 PM"
    assert reply == ("Done — I'll remind you at 3:00 PM today (Monday, October 5), "
                     "half an hour before DH399, to bring the extension cord; say "
                     "if you'd like a different time.")


def test_the_reply_says_tomorrow_when_the_time_rolled_over(monkeypatch):
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))
    late = _dt.datetime(2026, 10, 5, 23, 30)

    reply = tool_pipeline._reminder_fallback(
        "remind me to call my mom", "Alex", now=late)

    assert executed[0]["args"]["when"] == "tomorrow at 9:00 AM"
    assert executed[0]["args"]["title"] == "Call my mom"
    assert reply == ("Done — I'll remind you at 9:00 AM tomorrow (Tuesday, "
                     "October 6) to call your mom; say if you'd like a different time.")


def test_a_reminder_the_calendar_refused_is_not_claimed(monkeypatch):
    monkeypatch.setattr(bt, "execute_tool", lambda name, args=None, *a, **k:
                        json.dumps({"success": False, "message": "db locked"}))

    reply = tool_pipeline._reminder_fallback(
        "remind me to call the dentist", "Alex", now=FIXED_NOW)

    assert "remind you at" not in reply
    assert "didn't save" in reply


def test_a_class_not_today_is_left_to_the_retry_by_the_fallback(monkeypatch):
    """No pick for "to class" when no class is later today: not an hour from
    now (review of c41250f)."""
    executed = []
    monkeypatch.setattr(bt, "execute_tool", _calendar(executed))

    assert tool_pipeline._reminder_fallback(
        "remind me to bring the cord to class", "Alex", now=FIXED_NOW) is None
    assert executed == []


# Told when="tomorrow at 9:00 AM" at 11:59 PM, a call that runs after midnight
# set it a day late; the fallback works its day word out when it runs, the
# model's call did not (review of c21427e).
LATE_PICK = ReminderPick(_dt.datetime(2026, 10, 6, 9, 0))


@pytest.mark.parametrize("when, now, sent", [
    # The day turned: the note's "tomorrow" is today now.
    ("tomorrow at 9:00 AM", (6, 0, 0, 5), "today at 9:00 AM"),
    ("Tomorrow at 9:00 AM", (6, 0, 0, 5), "today at 9:00 AM"),
    # Still the day of the pick.
    ("tomorrow at 9:00 AM", (5, 23, 59, 58), "tomorrow at 9:00 AM"),
    # A time of the model's own is left alone.
    ("tomorrow at 10:00 AM", (6, 0, 0, 5), "tomorrow at 10:00 AM"),
    ("today at 9:00 AM", (6, 0, 0, 5), "today at 9:00 AM"),
])
def test_the_picked_day_word_is_worked_out_when_the_call_runs(when, now, sent):
    args = {"user_name": "Alex", "title": "Call the dentist", "when": when}
    out = tool_pipeline._reminder_day_now(args, LATE_PICK,
                                          _dt.datetime(2026, 10, *now))
    assert out["when"] == sent
    assert args["when"] == when, "the caller's arguments were changed in place"
    assert tool_pipeline._reminder_day_now(args, None) is args


def test_the_loop_sets_a_picked_reminder_for_the_day_it_was_picked(monkeypatch, loop):
    class AfterMidnight(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 10, 6, 0, 0, 5)

    monkeypatch.setattr(tool_pipeline, "datetime", AfterMidnight)
    loop.model.queued = [tool_call("create_reminder", user_name="Alex",
                                   title="Call the dentist",
                                   when="tomorrow at 9:00 AM"),
                         "Set for 9 this morning."]
    text = "remind me to call the dentist"

    tool_pipeline.run_tool_loop(
        text, None, [{"role": "user", "content": text}], "create_reminder", {},
        False, text, 3, None, "Alex", reminder_pick=LATE_PICK)

    assert [c["args"]["when"] for c in loop.executed] == ["today at 9:00 AM"]


# --------------------------------------------------------------------------
# The streamed transport stops a forced call that is writing, not calling
# --------------------------------------------------------------------------

class _FakeResponse:
    def __init__(self, lines):
        self._lines = lines
        self.read = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_lines(self):
        for line in self._lines:
            self.read += 1
            yield line


def _sse(*pieces, tool=None):
    out = [b"data: " + json.dumps({"choices": [{"delta": {"content": p}}]}).encode()
           for p in pieces]
    if tool:
        out.append(b"data: " + json.dumps({"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "c1", "function": tool}]}}]}).encode())
    out.append(b"data: " + json.dumps(
        {"choices": [{"delta": {}, "finish_reason": "stop"}]}).encode())
    out.append(b"data: [DONE]")
    return out


def test_a_forced_stream_is_stopped_once_it_is_only_writing(monkeypatch):
    fake = _FakeResponse(_sse(*(["Hmm, let me think about the time. "] * 200)))
    monkeypatch.setattr(bt.requests, "post", lambda *a, **k: fake)

    result = bt._stream_from_model({"messages": []}, None, prose_limit=1500)

    content = result["choices"][0]["message"]["content"]
    assert result["choices"][0]["finish_reason"] == "length"
    assert 1500 < len(content) < 1600
    assert fake.read < 60, "the stream was read to the end"


def test_a_late_call_after_a_short_lead_in_is_kept(monkeypatch):
    fake = _FakeResponse(_sse("Setting that up now. ", tool={
        "name": "create_reminder", "arguments": '{"title": "Call"}'}))
    monkeypatch.setattr(bt.requests, "post", lambda *a, **k: fake)

    result = bt._stream_from_model({"messages": []}, None, prose_limit=1500)

    message = result["choices"][0]["message"]
    assert message["tool_calls"][0]["function"]["name"] == "create_reminder"
    assert result["choices"][0]["finish_reason"] == "stop"


def test_a_call_written_as_text_is_not_cut(monkeypatch):
    body = '<tool_call>{"name": "create_note", "arguments": {"content": "' + "x" * 3000 + '"}}'
    fake = _FakeResponse(_sse(*[body[i:i + 100] for i in range(0, len(body), 100)]))
    monkeypatch.setattr(bt.requests, "post", lambda *a, **k: fake)

    result = bt._stream_from_model({"messages": []}, None, prose_limit=1500)

    assert result["choices"][0]["message"]["content"] == body


def test_an_unforced_stream_is_never_cut(monkeypatch):
    fake = _FakeResponse(_sse(*(["A long and useful answer. "] * 200)))
    monkeypatch.setattr(bt.requests, "post", lambda *a, **k: fake)
    seen = []

    result = bt._stream_from_model({"messages": []}, seen.append)

    assert result["choices"][0]["finish_reason"] == "stop"
    assert len(seen) == 200


def test_call_lm_studio_streams_a_forced_call_without_a_draft(monkeypatch):
    seen, used = [], {}

    def stream(payload, on_token, timeout=120, prose_limit=None):
        used.update(on_token=on_token, prose_limit=prose_limit,
                    tool_choice=payload.get("tool_choice"))
        return _raw("Hmm.")

    monkeypatch.setattr(bt, "_stream_from_model", stream)

    bt.call_lm_studio([{"role": "user", "content": "remind me to call the dentist"}],
                      force_tool="create_reminder", on_token=seen.append)
    assert used == {"on_token": None, "prose_limit": bt._FORCED_STREAM_ABORT_CHARS,
                    "tool_choice": "required"}

    bt.call_lm_studio([{"role": "user", "content": "remind me to call the dentist"}],
                      force_tool="create_reminder", on_token=seen.append,
                      force_choice="auto")
    assert used["on_token"] == seen.append and used["prose_limit"] is None
    assert used["tool_choice"] == "auto"


def test_a_streamed_long_argument_retry_has_room_for_the_call(monkeypatch):
    """The auto retry of a forced note may still make the call, body and all
    (review of c41250f: at 2,048 tokens it was cut off). Streamed, it gets the
    forced call's cap and its stop on prose; its words are still shown."""
    seen, used = [], {}

    def stream(payload, on_token, timeout=120, prose_limit=None):
        used.update(on_token=on_token, prose_limit=prose_limit,
                    max_tokens=payload.get("max_tokens"),
                    tool_choice=payload.get("tool_choice"))
        return _raw("Saved.")

    monkeypatch.setattr(bt, "_stream_from_model", stream)

    bt.call_lm_studio([{"role": "user", "content": "make a note of my lecture ideas"}],
                      force_tool="create_note", on_token=seen.append,
                      force_choice="auto")

    assert used == {"on_token": seen.append,
                    "prose_limit": bt._FORCED_STREAM_ABORT_CHARS,
                    "max_tokens": bt._LONG_ARGUMENT_MAX_TOKENS,
                    "tool_choice": "auto"}


# --------------------------------------------------------------------------
# The chat page's draft
# --------------------------------------------------------------------------

def _draft_text_js():
    from blue.server.pages.chat import CHAT_HTML
    from blue.server.static import with_scripts
    CHAT_HTML = with_scripts(CHAT_HTML)
    start = CHAT_HTML.index("function draftText(")
    end = CHAT_HTML.index("function startReplyPreview(")
    return CHAT_HTML[start:end]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize("shown, visible", [
    ("Plain words.", "Plain words."),
    ("Sure — what time?\n</think>\n\nWhat time should I remind you?",
     "What time should I remind you?"),
    ("a</think>b</think> the answer", "the answer"),
    ("thinking...</think>", ""),
    ("The answer. <think>but wait", "The answer."),
    ('Let me check. <tool_call>{"name": "x"}', "Let me check."),
])
def test_the_draft_never_shows_reasoning(shown, visible):
    script = _draft_text_js() + "\nprocess.stdout.write(JSON.stringify(draftText(%s)));" % (
        json.dumps(shown))
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                         timeout=30, check=True).stdout
    assert json.loads(out) == visible


# ---- a figure of speech is no claim, and no light was asked for ------------
# Harness, 2026-11-16: to "i'm speaking to you remotely over my macbook from
# home while you're at my office", Blue wrote "At least the lights are still
# on this side of things." The claim check read that as a light switched
# with no tool, forced control_lights, got no call, and the whole reply went
# out as "I didn't act on that, so nothing was done; say it again…".

def test_the_lights_still_being_on_is_no_claim():
    assert bt.detect_hallucinated_action(
        "Me here in the office with my head and my speaker. At least the "
        "lights are still on this side of things.") is None
    # What a claim looks like is still one.
    assert bt.detect_hallucinated_action("The lights are now off.") == "control_lights"
    assert bt.detect_hallucinated_action("I've turned the lights off.") == "control_lights"


@pytest.mark.parametrize("tool, said, asked", [
    ("control_lights", "not bad. i'm speaking to you remotely from home", False),
    ("control_lights", "can you make it a bit dimmer in here", True),
    ("control_lights", "turn the lights off", True),
    ("play_music", "it was a good class today", False),
    ("play_music", "put on some jazz", True),
])
def test_a_light_or_music_claim_is_forced_only_when_one_was_asked_for(tool, said, asked):
    assert bt._user_requested_action(tool, said) is asked


# ---- a photo nobody asked for ------------------------------------------------
# 2026-12-15 19:09, "have a look at them. any insights into yourself?", and
# 2026-12-16 07:59, "i want you to take a close and careful look at the files
# that comprise your agentic harness…": each fast-executed a library search,
# the answer said Blue was looking at the room, and that claim was run as a
# REAL capture_camera. "look" counted as asking for the camera.

HARNESS = ("i want you to take a close and careful look at the files that "
           "comprise your agentic harness and tell me if there is anything else "
           "that surprises you")
CAMERA_CLAIM = "I'm looking at your office again. I can see your desk and the lamp."


@pytest.mark.parametrize("said", [
    HARNESS,
    "have a look at them. any insights into yourself?",
    "no dont look through your eyes (camera) but at the files that comprise "
    "your agentic harness",
    "it seems fine to me",
    "what's the big picture here?",
    "check out this topic",
    "watch your tone, blue",
    "let me see the syllabus",
    "I'll send you a pic later",
])
def test_looking_at_something_else_asks_for_no_photo(said):
    assert not bt._user_requested_action("capture_camera", said)


@pytest.mark.parametrize("said", [
    "what do you see right now?",
    "take a photo",
    "who is this?",
    "look up and tell me what you see",
    "can you see me?",
    "what's in front of you?",
    "email me a photo of what you see",
])
def test_a_camera_request_is_still_one(said):
    assert bt._user_requested_action("capture_camera", said)


def _fast_exec_with(monkeypatch, replies, said):
    ran, sent = [], []
    monkeypatch.setattr(bt, "execute_tool",
                        lambda name, *a, **k: ran.append(name) or "[stubbed library text]")

    def call_lm_studio(messages, **kwargs):
        sent.append(messages)
        return _raw(replies.pop(0))

    monkeypatch.setattr(bt, "call_lm_studio", call_lm_studio)
    response, pending = tool_pipeline.direct_execute(
        {"search_documents"}, [{"role": "user", "content": said}],
        "search_documents", {"query": said[:100]}, said, "blue")
    return response, pending, ran, sent


def test_a_camera_claim_after_a_library_search_takes_no_photo(monkeypatch):
    clean = "Three things surprised me in my harness files."
    response, pending, ran, sent = _fast_exec_with(
        monkeypatch, [CAMERA_CLAIM, clean], HARNESS)

    assert ran == ["search_documents"], "the claim was run as a real capture"
    assert pending is None
    assert response["choices"][0]["message"]["content"] == clean
    assert "no photo was taken" in sent[-1][-1]["content"]


@pytest.mark.parametrize("again, left", [
    ("Your harness has three layers. I can see your desk and the lamp.",
     "Your harness has three layers."),
    ("I can see your desk and the lamp.",
     "I haven't looked through my camera this turn, so I can't say what's in "
     "the room right now."),
])
def test_a_camera_claim_that_stays_is_cut(monkeypatch, again, left):
    response, pending, ran, _ = _fast_exec_with(
        monkeypatch, [CAMERA_CLAIM, again], HARNESS)

    assert ran == ["search_documents"] and pending is None
    assert response["choices"][0]["message"]["content"] == left


def test_a_camera_asked_for_beside_a_search_is_still_taken(monkeypatch):
    """The compound case the guard is for: the camera was asked for too."""
    _, pending, ran, _ = _fast_exec_with(
        monkeypatch, [CAMERA_CLAIM],
        "find my syllabus and then tell me what you see right now")
    assert pending == "capture_camera"


def test_i_can_see_after_a_capture_this_turn_is_true(chat):
    """"Turn your head left" is a capture with look=left, and asks for no
    camera in words. What follows was seen: the answer after a tool pass is
    final, never judged as a claim nobody asked for."""
    seen = "I can see the bookshelf on your left."
    chat.model.queue(tool_call("capture_camera", look="left"), seen)
    reply = reply_of(chat.ask("turn your head left"))

    assert [c["tool"] for c in chat.executed] == ["capture_camera"]
    assert reply == seen
    assert "did not ask for any such action" not in json.dumps(chat.model.payloads)


def test_mail_that_asks_for_no_look_gets_no_photo_from_a_claim(owner_mail):
    owner_mail.replies.extend([
        "I can see your desk from here, all tidy. — Blue",
        # What the old forced turn got back, and ran: a real capture.
        tool_call("capture_camera")])
    owner_mail.reply_to("how's the house doing today?")
    assert owner_mail.executed == []


def test_mail_with_an_unasked_camera_claim_is_written_again(owner_mail):
    rewritten = "The house is quiet today. — Blue"
    owner_mail.replies.extend([
        "I can see your desk from here, all tidy. — Blue", rewritten])
    reply = owner_mail.reply_to("how's the house doing today?")

    assert reply == rewritten and owner_mail.executed == []
    assert owner_mail.calls[-1].get("include_tools") is False, \
        "the rewrite must be asked with no tools"


def test_mail_that_asks_what_he_sees_gets_the_photo(owner_mail):
    owner_mail.replies.extend([
        "I can see your desk from here. — Blue",
        tool_call("capture_camera"),
        "Your desk is tidy. — Blue"])
    owner_mail.reply_to("what do you see right now?")

    assert owner_mail.executed == ["capture_camera"]
