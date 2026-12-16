"""Whole replies re-sent on later turns, reminders glued to replies, and how
a guard asks again.

Run with: python -m pytest test_replays.py

The replay nets compared a reply only with the last six assistant turns of
the browser page, which starts empty on every reload. The prompt meanwhile
quotes older replies (<recent_history>, <conversation_memory>, <j_space>), so
2026-08-09's "Enjoy the rest of your lunch!" came back at 7:22 PM, the retreat
agenda reply came back as its quoted clip plus a new ending, and on 09-15 a
wrong camera description came back word for word ten turns later.
"""

import datetime


from test_chat_pipeline import chat, reply_of  # noqa: F401  (fixture)
from blue.server import turn_completion  # noqa: E402  (after bluetools)

LUNCH = ("Got it. If you need me to pull up Laurier's official academic "
         "calendar to double-check term start dates while you work, just say "
         "the word. I know those dates can be tricky to pin down. Enjoy the "
         "rest of your lunch!")
AGENDA = ("It's a dense agenda. The cyclical review and the Dean's visit are "
          "always the heavy lifters, but I'm glad to see \"The Future\" at the "
          "end—hopefully there's some room for breath before the adjournment. "
          "Do you have much to report in your chair items?")


def test_a_reply_from_another_page_is_not_sent_again(chat):
    chat.durable.append(LUNCH)
    chat.model.queue(LUNCH, "Oh — a friend of the family? Who do you mean?")
    response = chat.ask("It's known as a friend of our family.")
    assert reply_of(response) != LUNCH
    assert len(chat.model.payloads) >= 2


def test_a_quoted_clip_with_a_new_ending_is_a_replay(chat):
    chat.durable.append(AGENDA)
    clip = AGENDA[:180] + " you all adjourn."
    chat.model.queue(clip, "Same agenda as this morning — anything new on it?")
    response = chat.ask("here is the agenda for the meeting")
    assert reply_of(response) != clip


def test_a_replay_from_ten_turns_back_on_the_same_page_is_caught(chat):
    described = ("I'm looking up at the corner of the room—mostly white painted "
                 "brick walls and a wooden door with a coat rack holding a blue "
                 "shirt. It's definitely not home.")
    messages = [{"role": "user", "content": "tell us what you see right now"},
                {"role": "assistant", "content": described}]
    for i in range(9):
        messages += [{"role": "user", "content": f"question {i}"},
                     {"role": "assistant", "content": f"A fresh answer number {i}."}]
    messages.append({"role": "user", "content": "how many chairs are there?"})
    chat.model.queue(described, "I count four chairs along the wall.")
    response = chat.client.post("/v1/chat/completions",
                                json={"robot": "blue", "messages": messages})
    assert reply_of(response) != described


def test_hearing_it_again_on_request_is_allowed(chat):
    answer = ("DH201 is Introduction to Generative AI, on Wednesdays in SB107, "
              "and DH399 is AI Agents at Work and in Society.")
    chat.model.queue(answer)
    response = chat.client.post("/v1/chat/completions", json={
        "robot": "blue", "messages": [
            {"role": "user", "content": "which courses am I teaching?"},
            {"role": "assistant", "content": answer},
            {"role": "user", "content": "I didn't hear you, can you repeat that?"},
        ]})
    assert reply_of(response) == answer
    assert len(chat.model.payloads) == 1


def test_dont_repeat_yourself_is_not_a_request_to_repeat(chat):
    answer = ("DH201 is Introduction to Generative AI, on Wednesdays in SB107, "
              "and DH399 is AI Agents at Work and in Society.")
    chat.model.queue(answer, "Fair — I'll leave the course list there.")
    response = chat.client.post("/v1/chat/completions", json={
        "robot": "blue", "messages": [
            {"role": "user", "content": "which courses am I teaching?"},
            {"role": "assistant", "content": answer},
            {"role": "user", "content": "Don't repeat yourself."},
        ]})
    assert reply_of(response) != answer


def test_a_short_repeat_is_left_alone(chat):
    chat.durable.append("Okay, take your time.")
    chat.model.queue("Okay, take your time.")
    response = chat.ask("hang on a second")
    assert reply_of(response) == "Okay, take your time."
    assert len(chat.model.payloads) == 1


def test_a_reminder_follows_the_answer_and_is_not_recorded(chat):
    chat.proactive["alerts"] = "Heads up, Alex — 'DH201' is starting now."
    chat.model.queue("Yes, I can hear you perfectly.")
    response = chat.ask("can you hear me?")

    reply = reply_of(response)
    assert reply.startswith("Yes, I can hear you perfectly.")
    assert reply.endswith("Heads up, Alex — 'DH201' is starting now.")
    rows = [k.get("content", a[2] if len(a) > 2 else "")
            for a, k in chat.saved
            if k.get("role", a[1] if len(a) > 1 else None) == "assistant"]
    assert rows and all("Heads up" not in row for row in rows)
    assert any(row.startswith("Yes, I can hear you perfectly.") for row in rows)


# --------------------------------------------------------------------------
# A guard's regeneration: the rejected draft is not a turn the user saw
# --------------------------------------------------------------------------
# 2026-10-06 harness, class_demo_voice[3] "tell us more about yourself": the
# identity check rejected a draft ending "It's a bit like being a mirror…
# That reflection is where the real thinking happens for me", sent back as an
# assistant turn with the note after it, and the retry that shipped opened
# "That reflection changes based on what Alex and I are working on".

MIRROR_DRAFT = ("As a large language model developed by OpenAI, I don't have a "
                "body. It's a bit like being a mirror that reflects the room. "
                "That reflection is where the real thinking happens for me.")
FRESH = "Alex and I spend most days on how agents learn from the people around them."


def _system_messages(payload):
    return [i for i, m in enumerate(payload["messages"]) if m.get("role") == "system"]


def test_a_regeneration_never_sends_the_rejected_draft_as_a_turn(chat):
    chat.model.queue(MIRROR_DRAFT, FRESH)
    response = chat.client.post("/v1/chat/completions", json={
        "robot": "blue", "messages": [
            {"role": "user", "content": "can you tell the students a bit about yourself?"},
            {"role": "assistant", "content": "I'm Blue, Alex's robot. I help him "
                                             "think through how agents change work."},
            {"role": "user", "content": "tell us more about yourself"},
        ]})

    assert reply_of(response) == FRESH
    first, retry = chat.model.payloads[0], chat.model.payloads[1]
    # One system message, at position 0: the main call's, STYLE last.
    assert _system_messages(retry) == [0]
    system = retry["messages"][0]["content"]
    assert system == first["messages"][0]["content"]
    for part in ("EMBODIMENT", "<location>", "\nSTYLE:"):
        assert part in system
    # No assistant turn carries the draft: the conversation ends on the
    # user's own turn, with the note inside it, framed as a check on a draft
    # that was never sent.
    assert not any("mirror" in str(m.get("content")) for m in retry["messages"]
                   if m.get("role") == "assistant")
    assert [m["role"] for m in retry["messages"][-2:]] == ["assistant", "user"]
    live = retry["messages"][-1]["content"]
    assert live.startswith("tell us more about yourself")
    assert "the user has not seen it" in live
    assert "don't apologise for the draft" in live
    assert "Your previous reply failed this grounding" in live


def test_a_spoken_regeneration_keeps_spoken_reply_last(chat):
    chat.model.queue(MIRROR_DRAFT, FRESH)
    chat.ask("tell us more about yourself", voice=True)

    retry = chat.model.payloads[1]
    assert _system_messages(retry) == [0]
    system = retry["messages"][0]["content"]
    assert system.rindex("\nSPOKEN REPLY:") > system.rindex("\nHEARD, NOT TYPED")
    assert "unsent draft" in retry["messages"][-1]["content"]
    assert retry["messages"][-1]["role"] == "user"


def test_the_note_rides_inside_a_turn_with_a_picture():
    """A second user turn after one holding an image would be merged away by
    _normalize_message_alternation, which keeps only the newer of two turns
    that are not both text: the picture would be lost."""
    picture = [{"type": "text", "text": "what is this?"},
               {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
    messages = [{"role": "system", "content": "S"},
                {"role": "user", "content": picture}]

    turn_completion._pin_regen_note(messages, "[You stated a wrong age.]")

    assert len(messages) == 2
    content = messages[1]["content"]
    assert content[:2] == picture
    assert "You stated a wrong age." in content[2]["text"]
    assert len(picture) == 2, "the caller's turn was changed in place"


def test_after_a_tools_results_the_note_goes_last():
    """A retry asked from a tool turn's last call: the note is read after
    what the tools returned, not pinned to the question before them."""
    messages = [{"role": "system", "content": "S"},
                {"role": "user", "content": "read your head.py"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "c1"}]},
                {"role": "tool", "tool_call_id": "c1", "content": "def head(): ..."}]

    turn_completion._pin_regen_note(messages, "[You stated a wrong age.]")

    assert len(messages) == 5
    assert messages[1]["content"] == "read your head.py"
    assert messages[-1]["role"] == "user"
    assert "You stated a wrong age." in messages[-1]["content"]


def test_the_frame_names_every_way_a_guard_note_says_the_draft():
    """The guards' notes say "your last reply" ("…your last reply acknowledged
    a correction…") and "You just told the user…" too. With the draft gone,
    "your last reply" could be read as the reply before it, which the user
    did see (review of c21427e)."""
    messages = [{"role": "user", "content": "it's Tuesday, not Monday"}]

    turn_completion._pin_regen_note(
        messages, "[Nobody corrected you — your last reply acknowledged a "
                  "correction that was never made.]")

    live = messages[0]["content"]
    for said in ('"your previous reply"', '"your last reply"', '"your draft"',
                 '"that reply"', '"you just said"', '"you just told the user"'):
        assert said in live
    assert "mean that unsent draft, not anything the user saw" in live
