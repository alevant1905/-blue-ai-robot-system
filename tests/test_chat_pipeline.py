"""Characterization tests for the chat pipeline.

Why these exist: `chat_completions` (1,183 lines) and `process_with_tools`
(1,287 lines) are the two largest functions in the app and, before this file,
were executed by exactly zero tests — the suite ran 522 green while never once
touching the code that answers a message. Refactoring them against that suite
would have been refactoring blind, because almost any breakage would have kept
it green.

These tests pin OBSERVABLE behaviour of the pipeline end to end, not internal
structure, so the pipeline can be restructured underneath them.

SAFETY: this module drives the real Flask app, which controls a real house.
`execute_tool` is stubbed before anything can call it, the model is stubbed at
its single HTTP seam, and every persistence path is redirected — no email is
sent, no head moves, and the real memory database is never written to.
"""

import base64
import datetime
import json
import types

import pytest

import bluetools as bt
from blue.server import mail


# --------------------------------------------------------------------------
# Harness
# --------------------------------------------------------------------------

class ModelStub:
    """Stands in for LM Studio at the one seam every call funnels through."""

    def __init__(self):
        self.replies = []
        self.payloads = []        # every call, either transport
        self.main = []            # the tool-loop transport only
        self.default = "That's an interesting way to put it, Alex."

    def queue(self, *contents):
        self.replies.extend(contents)

    def __call__(self, payload, timeout=120, main=False):
        self.payloads.append(payload)
        if main:
            self.main.append(payload)
        content = self.replies.pop(0) if self.replies else self.default
        if isinstance(content, BaseException):  # LM Studio down, 400, timeout
            raise content
        if isinstance(content, dict):          # a raw tool-call response
            return content
        return {"choices": [{"message": {"role": "assistant", "content": content},
                             "finish_reason": "stop"}]}

    # --- convenience accessors over what the model was actually shown ---
    @property
    def system_prompt(self):
        """From the tool-loop call — the one that carries the built prompt."""
        for message in self.main[-1]["messages"]:
            if message.get("role") == "system":
                return message.get("content") or ""
        return ""

    @property
    def last_user_message(self):
        for message in reversed(self.payloads[-1]["messages"]):
            if message.get("role") == "user":
                return message.get("content") or ""
        return ""

    @property
    def tool_count(self):
        return len(self.main[-1].get("tools") or [])


@pytest.fixture
def chat(monkeypatch):
    """A test client for /v1/chat/completions with every side effect stubbed."""
    model = ModelStub()

    # 1) THE HOUSE. Stubbed first and unconditionally: a stray tool call here
    #    would take a real photo, send real mail, or move a real robot.
    executed = []

    def execute_tool(name, args=None, *rest, **kwargs):
        executed.append({"tool": name, "args": args})
        return f"[stubbed {name}]"

    monkeypatch.setattr(bt, "execute_tool", execute_tool)

    # 2) THE MODEL. Both transports funnel through these two.
    monkeypatch.setattr(bt, "_post_to_model",
                        lambda payload, timeout=120: model(payload, timeout, main=True))

    def stream(payload, on_token, timeout=120, prose_limit=None,
               visible_limit=None):
        result = model(payload, timeout, main=True)
        text = result["choices"][0]["message"].get("content") or ""
        if on_token and text:
            for word in text.split(" "):
                on_token(word + " ")
        return result

    monkeypatch.setattr(bt, "_stream_from_model", stream)

    # There are TWO transports, not one. The tool loop goes through
    # _post_to_model; the guards' regenerations go through call_llm ->
    # LMStudioClient.chat. Leaving this one live sent regenerations to the real
    # LM Studio, which made the guard tests nondeterministic and slow.
    if getattr(bt, "_LM", None) is not None:
        monkeypatch.setattr(
            bt._LM, "chat",
            lambda messages, **kwargs: model({"messages": messages, **kwargs}),
        )
    # Every payload is trimmed to the input budget, read from the loaded model
    # by a GET to LM Studio on a cold cache: one more live request, and the
    # live model's id written into _lm_loaded_model (whole-branch review).
    monkeypatch.setattr(bt, "_lm_input_budget", lambda: 100_000)
    # The model the stub stands in for: whether a turn thinks depends on the
    # loaded model (bt._model_thinks), and one not known yet never thinks.
    monkeypatch.setattr(bt, "_lm_loaded_model", {"id": "qwen/qwen3.8-27b"})

    # 3) PERSISTENCE. The real memory DB and journals must not be touched.
    saved = []
    monkeypatch.setattr(bt, "save_conversation_to_db",
                        lambda *a, **k: saved.append((a, k)))
    monkeypatch.setattr(bt, "extract_and_save_facts", lambda *a, **k: None)
    # The post-reply background thread consolidates, summarises and re-indexes
    # against the real store. Only the WRITERS are stubbed — the read paths
    # stay live, so assertions about <known_facts> still mean something.
    if getattr(bt, "memory_system", None):
        for writer in ("consolidate_if_needed", "summarize_previous_sessions",
                       "backfill_session_memories", "update_rhythms_if_due",
                       "add_memory", "store_memory", "save_fact"):
            if hasattr(bt.memory_system, writer):
                monkeypatch.setattr(bt.memory_system, writer,
                                    lambda *a, **k: None, raising=False)
    if hasattr(bt, "_continuity_routes"):
        monkeypatch.setattr(bt._continuity_routes, "note_exchange",
                            lambda *a, **k: [], raising=False)
        monkeypatch.setattr(bt._continuity_routes, "begin_turn",
                            lambda *a, **k: None, raising=False)
        monkeypatch.setattr(bt._continuity_routes, "cancel_turn",
                            lambda *a, **k: None, raising=False)

    # The replay net reads the robot's last 48 h of replies; tests set it.
    durable = []
    if getattr(bt, "memory_system", None):
        monkeypatch.setattr(bt.memory_system, "recent_assistant_replies",
                            lambda *a, **k: list(durable), raising=False)
    # The daily briefing is once a day and persisted in data/proactive_state.
    # json: a morning test run used to consume Alex's real briefing.
    proactive = {"briefing": "", "alerts": ""}
    if getattr(bt, "blue_proactive", None):
        monkeypatch.setattr(bt.blue_proactive, "daily_briefing_if_due",
                            lambda: proactive["briefing"])
        monkeypatch.setattr(bt.blue_proactive, "drain_for_response",
                            lambda *a, **k: proactive["alerts"])

    # A forced create_reminder with no time reads today's calendar to pick one
    # (_pin_reminder_time): the live one, through data/enhanced.db, with the
    # real clock, unless the test gives its own (review of c21427e).
    monkeypatch.setattr(bt, "_reminder_occurrences", lambda now: [],
                        raising=False)

    # 4) HARDWARE. No head should twitch during a test run, and no camera
    #    open: Blue's own glance (room_glance) calls capture_camera_image
    #    itself, not through execute_tool.
    monkeypatch.setattr(bt, "capture_camera_image", lambda *a, **k: json.dumps(
        {"success": False, "error": "no camera in tests"}))
    monkeypatch.setattr(bt.blue_head, "get_head",
                        lambda *a, **k: types.SimpleNamespace(
                            driver="stub", eye_color=lambda *a: True,
                            nod_yes=lambda *a: True, shake_no=lambda *a: True,
                            lip_sequence=lambda *a, **k: True))

    bt.app.testing = True
    client = bt.app.test_client()

    def ask(text, **body):
        payload = {"messages": [{"role": "user", "content": text}], "robot": "blue"}
        payload.update(body)
        response = client.post("/v1/chat/completions", json=payload)
        return response

    return types.SimpleNamespace(
        ask=ask, model=model, executed=executed, saved=saved, client=client,
        durable=durable, proactive=proactive,
    )


def reply_of(response):
    return response.get_json()["choices"][0]["message"]["content"]


# --------------------------------------------------------------------------
# The pipeline answers at all
# --------------------------------------------------------------------------

def test_a_plain_question_gets_the_model_s_answer(chat):
    chat.model.queue("Memory is a strange thing to be made of.")
    response = chat.ask("what do you make of memory?")

    assert response.status_code == 200
    assert reply_of(response) == "Memory is a strange thing to be made of."
    assert chat.executed == [], "a conversational turn must not touch the house"


def test_the_reply_is_persisted(chat):
    chat.ask("what do you make of memory?")
    assert chat.saved, "the exchange was never written to the conversation log"


def test_a_malformed_model_response_does_not_500(chat):
    """Ohbot says "I'm having trouble connecting" on a 500 — never do that."""
    chat.model.queue({"choices": []})
    response = chat.ask("are you there?")

    assert response.status_code == 200
    assert reply_of(response)


def test_leaked_reasoning_is_neither_shown_nor_stored(chat):
    """Everything up to the last "</think>" is the model thinking. On
    2026-10-05 a reply with three of them was shown, spoken and saved."""
    chat.model.queue("He wants a short answer. Keep it warm.\n</think>\n\n"
                     "Memory is a strange thing to be made of.")
    reply = reply_of(chat.ask("what do you make of memory?"))

    assert reply == "Memory is a strange thing to be made of."
    stored = [k.get("content") for _a, k in chat.saved if k.get("role") == "assistant"]
    assert stored == [reply]


def test_a_block_tag_is_never_shown_even_from_a_regeneration(chat):
    """Regenerations run after the first cleanup, so the tag is stripped again
    at the end. A tagged reply in the thread was copied by the next turn in
    3 of 3 samples."""
    chat.model.queue(
        "I don't have any record of your family, Alex.",
        "Athena, Emmy and Vilda [known_facts].",
    )
    reply = reply_of(chat.ask("do you remember our family?"))

    assert "Athena" in reply
    assert "[known_facts]" not in reply


def test_a_self_talk_paragraph_is_cut_before_it_is_shown(chat):
    from test_reply_text import CAMERA_FACE_RAMBLE

    chat.model.queue(CAMERA_FACE_RAMBLE)
    reply = reply_of(chat.ask("what do you make of memory?"))

    assert reply.startswith("I have noted her name and role")
    for later in ("Wait, I should", "One more thing", "10am in SB216"):
        assert later not in reply
    stored = [k.get("content") for _a, k in chat.saved if k.get("role") == "assistant"]
    assert stored == [reply]


def test_a_wait_inside_a_code_fence_is_kept(chat):
    script = ("Here is the demo script:\n\n"
              "```\nROBOT: Hello.\n\nWait, I should introduce myself first.\n```\n\n"
              "Paste it into the slide notes.")
    chat.model.queue(script)
    reply = reply_of(chat.ask("write me a two-line robot demo script"))

    assert "Wait, I should introduce myself first." in reply
    assert "Paste it into the slide notes." in reply


# --------------------------------------------------------------------------
# What the model is actually shown
# --------------------------------------------------------------------------

def test_the_system_prompt_is_not_deleted_by_the_vision_purge(chat):
    """The worst bug this harness found.

    The system prompt carries the line "CAMERA DISCIPLINE:". The vision purge
    scanned every message for the bare substring 'CAMERA', so index 0 matched
    on every turn — and on any turn where the user was not asking about vision
    it deleted that index. Blue lost his persona, his identity rules, his
    <known_facts>, the <family> block and every memory block, and answered
    from the conversation thread alone. It looked exactly like "he doesn't
    remember who we are".
    """
    chat.ask("what do you make of memory?")
    prompt = chat.model.system_prompt

    assert prompt, "the system message never reached the model"
    assert "CAMERA DISCIPLINE" in prompt, "the camera rule itself went missing"
    for block in ("<known_facts>", "<now>", "IDENTITY BOUNDARY"):
        assert block in prompt, f"{block} was stripped from the prompt"


def test_a_real_camera_message_is_still_purged(chat):
    """The purge must keep working for what it was actually for."""
    chat.model.queue("I can see the room.")
    response = chat.client.post("/v1/chat/completions", json={
        "robot": "blue",
        "messages": [
            {"role": "user", "content": "what do you see?"},
            {"role": "assistant", "content": "camera_NEW_1.jpg CAMERA capture shows a kitchen."},
            {"role": "user", "content": "thanks, now tell me about memory"},
        ],
    })

    assert response.status_code == 200
    prompt = chat.model.system_prompt
    assert prompt and "<known_facts>" in prompt, "the system prompt was culled again"
    stale = [m for m in chat.model.payloads[-1]["messages"]
             if "camera_NEW_" in str(m.get("content") or "")]
    assert stale == [], "the stale camera message survived the purge"


def test_the_household_facts_reach_the_prompt(chat):
    # A question that actually reaches the model — see the grounded-reply test
    # below for the questions that never do.
    chat.ask("what do you make of memory?")
    assert "<known_facts>" in chat.model.system_prompt


def test_a_canonical_household_question_never_reaches_the_model(chat):
    """Identity and roster questions are answered deterministically from the
    facts table. No LLM call is made at all — worth pinning, because it means
    prompt-level assertions are meaningless for these questions."""
    response = chat.ask("who is in my family?")

    assert response.status_code == 200
    assert reply_of(response)
    assert chat.model.main == [], "a canonical answer still ran the tool loop"


def test_the_stable_prefix_precedes_the_clock(chat):
    """The prompt-cache ordering, pinned end to end rather than by unit."""
    chat.ask("what do you make of memory?")
    prompt = chat.model.system_prompt
    assert "<now>" in prompt
    for marker in ("IDENTITY BOUNDARY:", "LANGUAGES:", "REMINDER TIME RULES:"):
        assert prompt.index(marker) < prompt.index("<now>")


def test_the_clock_precedes_the_schedule(chat):
    chat.ask("what do you make of memory?")
    prompt = chat.model.system_prompt
    for marker in ("Reminders in the next", "<recent_schedule>"):
        if marker in prompt:
            assert prompt.index("<now>") < prompt.index(marker)


def test_a_family_question_gets_the_canonical_block(chat):
    chat.ask("what should I get the girls for their birthdays?")
    assert "<family>" in chat.model.system_prompt


def test_an_unrelated_question_does_not_get_the_family_block(chat):
    chat.ask("what is the capital of Denmark?")
    assert "<family>" not in chat.model.system_prompt


def test_the_robot_persona_follows_the_requested_robot(chat):
    chat.ask("what do you make of memory?", robot="hexia")
    assert "Hexia" in chat.model.system_prompt


# --------------------------------------------------------------------------
# The output guards — the reason streaming had to stay preview-only
# --------------------------------------------------------------------------

def test_a_refusal_about_the_family_is_regenerated(chat):
    """"I don't have any record of your family" is false and must not ship."""
    chat.model.queue(
        "I don't have any record of your family, Alex.",
        "Athena, Emmy and Vilda — and Stella, of course.",
    )
    response = chat.ask("do you remember our family?")

    text = reply_of(response)
    assert "don't have any record" not in text.lower(), (
        "a family-memory refusal reached the user"
    )
    assert len(chat.model.payloads) >= 2, "the guard never regenerated"
    assert len(chat.model.main) == 1, "the regeneration went through the tool loop"


def test_a_verbatim_replay_of_the_previous_reply_is_caught(chat):
    """The classroom-introduction bug: the model re-says its last answer."""
    previous = "I am Blue, a companion robot built by Alex Levant."
    chat.model.queue(previous, "Forgetting is the more interesting half.")
    response = chat.client.post("/v1/chat/completions", json={
        "robot": "blue",
        "messages": [
            {"role": "user", "content": "who are you?"},
            {"role": "assistant", "content": previous},
            {"role": "user", "content": "and what about forgetting?"},
        ],
    })

    assert response.status_code == 200
    assert reply_of(response) != previous, "the model replayed its previous reply"


def test_a_clean_reply_is_not_regenerated(chat):
    """The guards must be quiet on an ordinary good answer."""
    chat.model.queue("Forgetting is the more interesting half of remembering.")
    chat.ask("what about forgetting?")
    assert len(chat.model.payloads) == 1, "an ordinary reply was regenerated"


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------

def test_a_camera_request_runs_the_camera_tool(chat):
    chat.model.queue(
        {"choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [{"id": "c1", "type": "function", "function": {
                "name": "capture_camera", "arguments": "{}"}}]}}]},
        "I can see the kitchen table from here.",
    )
    response = chat.ask("what do you see right now?")

    assert response.status_code == 200
    assert any(call["tool"] == "capture_camera" for call in chat.executed)


def _tool_call(name, arguments, finish_reason="tool_calls"):
    return {"choices": [{"message": {
        "role": "assistant", "content": "",
        "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": name, "arguments": arguments}}]},
        "finish_reason": finish_reason}]}


def test_a_tool_call_cut_off_at_the_length_limit_is_not_run(chat):
    """Half a document is not saved: the arguments stop mid-string."""
    chat.model.queue(_tool_call(
        "create_document", '{"title": "Syllabus", "content": "Week 1: intro',
        finish_reason="length"))
    response = chat.ask("draft my thoughts on memory as a long piece")

    assert response.status_code == 200
    assert response.get_json()["blue_error"] == "length"
    assert reply_of(response).startswith("[System:")
    assert not any(call["tool"] == "create_document" for call in chat.executed)


def test_unreadable_tool_arguments_are_reported_not_a_500(chat):
    chat.model.queue(
        _tool_call("create_document", '{"title": "Notes", "content": "abc'),
        "Sorry, that didn't save. Want me to try again?",
    )
    response = chat.ask("what do you make of memory?")

    assert response.status_code == 200
    assert not any(call["tool"] == "create_document" for call in chat.executed)
    tool_rows = [m for m in chat.model.payloads[-1]["messages"] if m.get("role") == "tool"]
    assert tool_rows and "not valid JSON" in tool_rows[-1]["content"]


def test_the_tool_schema_is_sent_on_an_ordinary_turn(chat):
    """It costs ~9,300 tokens but catches elliptical follow-ups the selector
    cannot see. If this ever changes it should be a decision, not a drift."""
    chat.ask("what do you make of memory?")
    assert chat.model.tool_count > 0


# --------------------------------------------------------------------------
# A tool call written out as text
# --------------------------------------------------------------------------
# longform_reading_report[1] (2026-10-05 harness): the fast path searched the
# library, and the call that was to answer from the result (no tools offered)
# came back as exactly this. It was the reply.

WRITTEN_SEARCH = (
    "<tool_call>\n<function=search_documents>\n<parameter=query>\n"
    "reading report requirements assignment instructions format DH399\n"
    "</parameter>\n</function>\n</tool_call>")
WRITTEN_SEND = (
    "<tool_call>\n<function=send_gmail>\n<parameter=to>\nstella@example.com\n"
    "</parameter>\n<parameter=subject>\nReading report\n</parameter>\n"
    "<parameter=body>\nHere are the requirements.\n</parameter>\n</function>\n"
    "</tool_call>")
SYLLABUS_ASK = "search my documents for the reading report requirements"
ANSWER = "The reading report is 1,000 words on one chapter, due in week 6."


def _runs(chat, tool):
    return [call for call in chat.executed if call["tool"] == tool]


def _stored(chat):
    return [k.get("content") for _a, k in chat.saved if k.get("role") == "assistant"]


def _call_after(chat, marker):
    """The model call whose messages carry `marker` in a tool or user row."""
    return next(p for p in chat.model.payloads if any(
        marker in json.dumps(m) for m in p["messages"]
        if m.get("role") in ("tool", "user")))


def test_a_lookup_written_after_the_fast_path_is_run_once_and_answered(chat):
    harness_ask = ("follow the specific requirements of the assignment as "
                   "stated in the syllabus")
    chat.model.queue(WRITTEN_SEARCH, ANSWER)
    reply = reply_of(chat.ask(harness_ask))

    assert reply == ANSWER
    assert _stored(chat) == [ANSWER]
    searches = _runs(chat, "search_documents")
    assert searches[0]["args"] == {"query": harness_ask}, "the fast path ran"
    assert len(searches) == 2, "the fast path's search, and the written one once"
    assert searches[1]["args"] == {
        "query": "reading report requirements assignment instructions format DH399"}
    follow = _call_after(chat, '"tool_call_id": "written"')
    assert not follow.get("tools"), "the answer to it is asked with no tools"
    assert follow.get("reasoning_effort") == "none"


def test_a_lookup_written_twice_is_cut_out_not_shown(chat):
    chat.model.queue(WRITTEN_SEARCH, "Let me look again.\n" + WRITTEN_SEARCH)
    reply = reply_of(chat.ask(SYLLABUS_ASK))

    assert "<tool_call>" not in reply and "<function=" not in reply
    assert reply == "I couldn't finish looking that up — want me to try again?"
    assert len(_runs(chat, "search_documents")) == 2
    assert _stored(chat) == [reply]


def test_the_same_lookup_written_again_is_not_rerun(chat):
    """The fast path already searched for these words: answer from that."""
    chat.model.queue(WRITTEN_SEARCH.replace(
        "reading report requirements assignment instructions format DH399",
        SYLLABUS_ASK), ANSWER)
    reply = reply_of(chat.ask(SYLLABUS_ASK))

    assert reply == ANSWER
    assert len(_runs(chat, "search_documents")) == 1
    assert "nothing new was looked up" in chat.model.last_user_message


def test_a_lookup_written_in_the_loop_s_last_call_is_run_once(chat):
    """The loop's last call offers no tools either."""
    chat.model.queue(_tool_call("search_documents", '{"query": "memory"}'),
                     WRITTEN_SEARCH, ANSWER)
    reply = reply_of(chat.ask("what do you make of memory?"))

    assert reply == ANSWER
    assert [c["args"]["query"] for c in _runs(chat, "search_documents")] == [
        "memory",
        "reading report requirements assignment instructions format DH399"]


def test_the_answer_to_a_written_lookup_the_loop_ran_does_not_think(chat):
    """The loop's own repair runs a written lookup; the call that answers
    from it is asked at "none", as settle_written_call's is (review of
    1c44491: it kept the turn's thinking)."""
    chat.model.queue(WRITTEN_SEARCH, ANSWER)
    reply = reply_of(chat.ask("what do you make of memory?"))

    assert reply == ANSWER
    assert chat.model.payloads[0].get("reasoning_effort") not in (None, "none"), (
        "this turn must think, or the check below proves nothing")
    follow = _call_after(chat, '"tool_call_id": "leaked"')
    assert not follow.get("tools") and follow.get("reasoning_effort") == "none"


def test_a_second_written_call_in_one_turn_is_not_run(chat):
    """The loop ran the first one (its own repair); the second is answered
    from what is there."""
    chat.model.queue(WRITTEN_SEARCH, WRITTEN_SEARCH, ANSWER)
    reply = reply_of(chat.ask("what do you make of memory?"))

    assert reply == ANSWER
    assert len(_runs(chat, "search_documents")) == 1


def test_a_send_written_after_the_fast_path_is_never_run(chat):
    chat.model.queue(WRITTEN_SEND, ANSWER)
    reply = reply_of(chat.ask(SYLLABUS_ASK))

    assert not _runs(chat, "send_gmail")
    assert reply == ANSWER
    regen = chat.model.payloads[-1]
    assert not regen.get("tools") and regen.get("reasoning_effort") == "none"
    assert "nothing was sent" in chat.model.last_user_message


def test_a_send_written_on_an_ordinary_turn_is_never_run(chat):
    """The loop's own repair ran any known tool written as text: on a turn
    that offered tools, a written send_gmail nobody asked for went out."""
    chat.model.queue(WRITTEN_SEND, "Memory is less a store than a practice.")
    reply = reply_of(chat.ask("what do you make of memory?"))

    assert not _runs(chat, "send_gmail")
    assert reply == "Memory is less a store than a practice."


def _written(name, **params):
    """A call in the Qwen form, every value written as text."""
    body = "".join(f"<parameter={key}>\n{value}\n</parameter>\n"
                   for key, value in params.items())
    return f"<tool_call>\n<function={name}>\n{body}</function>\n</tool_call>"


@pytest.mark.parametrize("name,params", [
    ("control_lights", {"action": "off"}),
    ("auto_reply_emails", {"max_emails": "5"}),
    ("write_file", {"filepath": "notes.txt", "content": "hi"}),
    ("create_document", {"title": "Report", "content": "A reading report."}),
    ("play_music", {"query": "jazz"}),
    # "book" is one of create_reminder's request words.
    ("create_reminder", {"title": "Read the book", "time": "tomorrow 9am"}),
])
def test_no_write_written_on_an_ordinary_turn_is_run(chat, name, params):
    """Review of 1c44491: the loop's repair still ran any write that
    bt._user_requested_action let through, and that takes a tool it has no
    words for as asked. Each of these ran on a remark about a book."""
    chat.model.queue(_written(name, **params),
                     "Memory is less a store than a practice.")
    reply = reply_of(chat.ask("what do you make of this book about memory?"))

    assert chat.executed == []
    assert "<tool_call>" not in reply and "<function=" not in reply


def test_a_lookup_written_on_a_question_about_blue_is_not_run(chat):
    """A question about Blue himself is answered without tools; the loop's
    repair still ran a written web_search on it."""
    chat.model.queue(_written("web_search", query="Blue robot Ohbot"),
                     "I'm Blue, Alex's robot.")
    reply = reply_of(chat.ask("who are you really?"))

    assert chat.executed == []
    assert "<tool_call>" not in reply


def test_a_written_lookup_runs_with_its_schema_types(chat):
    """The Qwen form writes "false" for a flag, which the tool's bool() reads
    as true, and read_paper's save files the article into the library."""
    chat.model.queue(_written("read_paper", doi="10.1/x", max_chars="4000",
                              save="false"), ANSWER)
    reply = reply_of(chat.ask(SYLLABUS_ASK))

    assert reply == ANSWER
    assert _runs(chat, "read_paper")[0]["args"] == {"doi": "10.1/x",
                                                   "max_chars": 4000}


def test_a_regeneration_that_claims_the_send_gets_the_honest_line(chat):
    chat.model.queue(WRITTEN_SEND, "I've sent the email to Stella with the details.")
    reply = reply_of(chat.ask(SYLLABUS_ASK))

    assert not _runs(chat, "send_gmail")
    assert reply == ("I didn't act on that, so nothing was sent; "
                     "say it again if you'd like me to.")


def test_a_json_form_written_lookup_is_run_and_answered(chat):
    chat.model.queue(
        '<tool_call>{"name": "web_search", "arguments": '
        '{"query": "DH399 reading report rubric"}}</tool_call>', ANSWER)
    reply = reply_of(chat.ask(SYLLABUS_ASK))

    assert reply == ANSWER
    assert [c["args"] for c in _runs(chat, "web_search")] == [
        {"query": "DH399 reading report rubric"}]


def test_a_greeting_answered_with_a_written_call_runs_nothing(chat):
    """The greeting fast path offers no tools, so the turn may not use one."""
    chat.model.queue(
        '<tool_call>{"name": "get_weather", "arguments": '
        '{"location": "Kitchener"}}</tool_call>', "Hello, Alex!")
    reply = bt.process_with_tools(
        [{"role": "user", "content": "hello"}], user_name="Alex")

    assert reply["choices"][0]["message"]["content"] == "Hello, Alex!"
    assert chat.executed == []


def test_a_reply_about_tool_calls_is_left_alone(chat):
    prose = ("Qwen wraps each call in <tool_call> tags, and the server turns "
             "the tags into a real call before anything is shown.")
    chat.model.queue(prose)
    reply = reply_of(chat.ask("how does a local model call a tool?"))

    assert reply == prose
    assert len(chat.model.main) == 1, "nothing was regenerated"


def test_a_written_call_from_any_path_is_never_shown_or_stored(chat, monkeypatch):
    """turn_completion.finish is the backstop, as for "</think>"."""
    monkeypatch.setattr(bt, "process_with_tools", lambda *a, **k: {"choices": [{
        "message": {"role": "assistant", "content": (
            "The syllabus has a reading report due in week 6.\n\n"
            "Let me pull up the rubric.\n" + WRITTEN_SEARCH)}}]})
    reply = reply_of(chat.ask("what does the syllabus say about the report?"))

    assert reply == "The syllabus has a reading report due in week 6."
    assert _stored(chat) == [reply]
    assert chat.executed == []


def test_an_owner_composition_by_email_never_mails_a_written_call(chat, monkeypatch):
    """The email auto-reply strips a written call, but the owner-composition
    branch returned before it: a piece that was only a call went out as the
    markup signed "Blue" (review of 1c44491)."""
    monkeypatch.setattr(bt, "_infer_expertise_folders", lambda body: ["Publications"])
    monkeypatch.setattr(mail, "_gather_owner_work_sources", lambda body, folders: (
        "[1] [memory.pdf]\nMemory is a practice.", ["memory.pdf"]))
    drafts = []
    monkeypatch.setattr(bt, "call_llm", lambda *a, **k: {"choices": [{
        "message": {"content": drafts.pop(0)}}]})
    ask = "write a critical assessment of my work on memory"

    drafts.append(WRITTEN_SEARCH)
    assert bt._maybe_handle_owner_composition(ask) is None
    drafts.append("Your work treats memory as a practice [memory.pdf].\n\n"
                  "Let me search for more.\n" + WRITTEN_SEARCH)
    assert bt._maybe_handle_owner_composition(ask) == (
        "Your work treats memory as a practice [memory.pdf].\n\nBlue")
    assert chat.executed == []


# --------------------------------------------------------------------------
# The live preview
# --------------------------------------------------------------------------

def test_a_stream_id_makes_the_turn_emit_tokens(chat):
    from blue.server.routes import stream as stream_routes

    stream_routes.open_stream("chartest")
    chat.model.queue("Words arriving one at a time.")
    response = chat.ask("say something", stream_id="chartest")

    assert response.status_code == 200
    body = chat.client.get("/chat/stream/chartest").get_data(as_text=True)
    deltas = "".join(
        json.loads(line[6:]).get("delta", "")
        for line in body.splitlines()
        if line.startswith("data: ")
    )
    assert deltas.strip() == "Words arriving one at a time."


def test_the_guarded_reply_is_what_the_post_returns(chat):
    """The preview is advisory; the POST is authoritative."""
    from blue.server.routes import stream as stream_routes

    stream_routes.open_stream("chartest2")
    chat.model.queue(
        "I don't have any record of your family, Alex.",
        "Athena, Emmy and Vilda.",
    )
    response = chat.ask("do you remember our family?", stream_id="chartest2")

    assert "don't have any record" not in reply_of(response).lower()


def test_a_clock_denial_is_regenerated_end_to_end(chat):
    """Proves the wiring, not just the pattern: a recorded denial goes in, the
    guard fires inside the real pipeline, and the corrected reply comes out."""
    chat.model.queue(
        "I don't actually have direct access to your device's clock or "
        "timezone settings, so I can't tell you.",
        "It's Tuesday, and just gone lunchtime.",
    )
    # NOT "what time is it?" — that is confidently routed to the get_local_time
    # tool and the model never gets to deny anything. The recorded denials all
    # happened when the clock came up incidentally, which is this shape.
    response = chat.ask("how has your morning been so far?")

    text = reply_of(response)
    assert "device's clock" not in text, "the clock denial reached the user"
    assert len(chat.model.payloads) >= 2, "the guard never regenerated"


def test_a_denial_naming_someone_on_record_is_regenerated(chat, monkeypatch):
    """The Felix case, through the whole pipeline. No pattern can enumerate
    people, so this one is checked against the facts table."""
    live = bt.memory_system.load_facts
    monkeypatch.setattr(bt.memory_system, "load_facts", lambda *a, **k: {
        **(live(*a, **k) or {}), "brother_name": "Felix", "brother_spouse": "Svetlana"})
    chat.model.queue(
        "I don't have any record of a Felix in our shared history.",
        "Felix is your brother — I don't know his plans for the weekend.",
    )
    # "do you remember Felix?" is now answered from the facts table without
    # the model (see test_family_followups.py), so the guard is exercised on
    # a question that still reaches it.
    response = chat.ask("is Felix coming over this weekend?")

    assert "don't have any record" not in reply_of(response).lower()
    assert len(chat.model.payloads) >= 2, "the guard never regenerated"


def test_a_question_about_a_relative_on_record_never_reaches_the_model(chat, monkeypatch):
    """2026-08-19: "wht about my brother" reached the model, which said Alex
    has no brother. brother_name has been Felix since July."""
    live = bt.memory_system.load_facts
    monkeypatch.setattr(bt.memory_system, "load_facts", lambda *a, **k: {
        **(live(*a, **k) or {}), "brother_name": "Felix", "brother_spouse": "Svetlana"})
    response = chat.ask("wht about my brother")

    assert "Felix" in reply_of(response)
    assert chat.model.payloads == []


def test_a_voice_denial_is_regenerated_end_to_end(chat):
    """Proves the wiring: Blue claiming he cannot speak, through the real
    pipeline, comes out corrected."""
    chat.model.queue(
        "I can't speak to her directly since I don't have a voice output.",
        "I can say it out loud when she's in the room — want me to?",
    )
    response = chat.ask("could you tell Stella dinner is ready?")

    text = reply_of(response)
    assert "voice output" not in text, "the voice denial reached the user"
    assert len(chat.model.payloads) >= 2, "the guard never regenerated"


@pytest.fixture
def collecting(monkeypatch):
    """This turn's tool record, which the fixture's stubbed begin_turn leaves
    uncollected (None: the claim checks judge nothing). A remember_person in
    the last half hour, as on 09-23; Felix has a reference photo."""
    monkeypatch.setattr(bt._continuity_routes, "turn_tool_outcomes",
                        lambda: [], raising=False)
    monkeypatch.setattr(bt._continuity_routes, "recent_successful_tools",
                        lambda *a, **k: {"remember_person"}, raising=False)
    from blue.server import turn_completion
    monkeypatch.setattr(turn_completion, "_enrolled_face_names", lambda: {"Felix"})


def test_an_unbacked_location_update_is_removed_end_to_end(chat, collecting):
    """09-24 02:03, after a plain statement: nothing had been written."""
    chat.model.queue(
        "Got it. I’ve updated my location context: I'm currently based in your "
        "office at Laurier. It’s a strange feeling, being anchored to a desk "
        "there rather than our usual home setup.")
    text = reply_of(chat.ask("You’re in my office at Laurier"))
    assert "location context" not in text
    assert text.startswith("Got it. It’s a strange feeling")


def test_a_face_claim_is_removed_unless_the_person_has_a_photo_end_to_end(
        chat, collecting):
    chat.model.queue(
        "She is. I've saved her features to my visual memory, so I should be "
        "able to recognize Clover next time she's in view. And I've kept "
        "Felix's photo, so I'll recognize Felix next time too.")
    text = reply_of(chat.ask("clover is great with the students"))
    assert "saved her features" not in text
    assert "recognize Felix next time" in text


def test_photo_advice_and_a_stored_description_survive_end_to_end(chat, collecting):
    """What the prompt asks Blue to say about a face is not itself a claim."""
    reply = ("She is. I've stored her appearance as short dark hair with bangs. "
             "Add a reference photo on my Visual Memory page so I can recognize "
             "her next time.")
    chat.model.queue(reply)
    assert reply_of(chat.ask("clover is great with the students")) == reply


# --------------------------------------------------------------------------
# The transport the pipeline actually uses
# --------------------------------------------------------------------------

def test_the_live_client_accepts_a_cancel_callback_without_sending_it(monkeypatch):
    """There were two LMStudioClient classes; this is the one chat calls (the
    other, in blue/llm.py, was removed 2026-12-15).

    Adding ``should_cancel`` to the copy in blue/llm.py alone was not enough:
    on the live path the callback fell through **kwargs into the request body
    and every reflection died with "Object of type function is not JSON
    serializable" — silently, since _call swallows the error and returns "".
    Unit tests against the other copy all passed.
    """
    seen = {}

    def stream_abandonable(url, payload, timeout, should_cancel):
        seen["payload"] = payload
        seen["should_cancel"] = should_cancel
        return {"cancelled": True, "partial_chars": 7}

    monkeypatch.setattr(bt._blue_llm, "stream_abandonable", stream_abandonable)

    result = bt._LM.chat([{"role": "user", "content": "reflect"}],
                         max_tokens=1900, should_cancel=lambda: True)

    assert result == {"cancelled": True, "partial_chars": 7}
    assert "should_cancel" not in seen["payload"], \
        "a python callable must never reach the request body"
    assert callable(seen["should_cancel"])
    assert seen["payload"]["max_tokens"] == 1900


def test_call_llm_carries_the_cancel_callback_through_to_the_client(monkeypatch):
    """call_llm is wrapped twice; the kwarg has to survive both layers."""
    seen = {}
    monkeypatch.setattr(
        bt._LM, "chat",
        lambda messages, **kwargs: seen.update(kwargs) or {"cancelled": True})

    result = bt.call_llm([{"role": "user", "content": "reflect"}],
                         include_tools=False, should_cancel=lambda: True)

    assert callable(seen.get("should_cancel"))
    assert result == {"cancelled": True}, \
        "a cancelled result must pass through the response polisher untouched"


# --------------------------------------------------------------------------
# What the model is offered on an ordinary turn
# --------------------------------------------------------------------------

def _tool_names(payload):
    return {t["function"]["name"] for t in (payload.get("tools") or [])}


def test_a_conversational_turn_is_offered_the_reflex_set_only(chat):
    """53 schemas re-prefill on every turn because they render after the
    system message: ~8.3k tokens to answer "I'm working on DH201"."""
    chat.ask("I'm working on DH201 right now.")

    offered = _tool_names(chat.model.main[-1])
    assert offered, "some tools must remain — the detector is not always right"
    assert offered <= bt._REFLEX_TOOL_NAMES
    assert "capture_camera" in offered, \
        "the one tool measurably wanted on a turn the selector called chat"
    assert "auto_reply_emails" not in offered


def test_a_turn_the_selector_has_an_opinion_about_still_acts(chat):
    """Trimming must not touch a turn with detected intent."""
    chat.ask("search my documents for the reading list")

    assert any(call["tool"] == "search_documents" for call in chat.executed), \
        f"the detected tool never ran: {[c['tool'] for c in chat.executed]}"
    for payload in chat.model.main:
        offered = _tool_names(payload)
        assert not (offered and offered <= bt._REFLEX_TOOL_NAMES), \
            "a turn with detected intent was handed the conversational subset"


def test_a_greeting_to_the_class_is_offered_the_reflex_set_only(chat):
    """class_demo_voice[1] was offered all 54 schemas: ~19.7k prompt tokens
    against ~13k on reflex-set turns (2026-10-05 harness). A greeting is
    offered the reflex set; the class greeting is an introduction since
    P2-4, and like "introduce yourself to the class" is offered none."""
    bt.process_with_tools([{"role": "user", "content": (
        "good morning! it's a busy day here, we're packing for the cottage")}],
        user_name="Alex")
    offered = _tool_names(chat.model.main[-1])
    assert offered, "the device tools stay available"
    assert offered <= bt._REFLEX_TOOL_NAMES

    bt.process_with_tools([{"role": "user", "content": (
        "we're in front of the DH399 class right now. do you want to say "
        "hello to everyone?")}], user_name="Alex")
    assert not _tool_names(chat.model.main[-1])


@pytest.mark.parametrize("text,greeting", [
    ("they live in waterloo", False),
    ("these are first year students. they might not follow your jargon.", False),
    ("hey blue", True),
    ("good morning", True),
    ("do you want to say hello to everyone?", True),
])
def test_a_greeting_is_matched_as_whole_words(text, greeting):
    assert bool(bt._GREETING_WORDS_RE.search(text)) is greeting


def test_a_plan_about_an_email_agent_reads_no_inbox(chat):
    """topic_development[0] fast-executed read_gmail with max_results 10;
    live, that is Alex's real inbox."""
    chat.ask("i'm thinking of having my DH399 students build an agent that "
             "reads the news and emails them a digest")

    ran = {call["tool"] for call in chat.executed}
    assert not ran & {"read_gmail", "send_gmail", "reply_gmail"}, ran


@pytest.mark.parametrize("remark,draft", [
    ("i'm thinking of having my DH399 students build an agent that reads the "
     "news and emails them a digest",
     "That's a nicely bounded project — reading the headlines and sending the "
     "digest every morning gives them one clear job."),
    ("It summarizes news and sends the newsfeed by email to me",   # 10047
     "Nice — so the agent ends up sending you the newsfeed each morning. "
     "That's a clean bounded loop."),
])
def test_a_reply_that_paraphrases_a_mailing_agent_sends_no_mail(chat, remark, draft):
    """The draft reads as a send claim. The recovery forced send_gmail on
    the next pass ("get the recipient … from the recent conversation"), and
    the model's call was run (S4 final review)."""
    chat.model.queue(draft, "A daily digest is a nicely bounded job for it.")
    chat.ask(remark)

    assert not any(p.get("tool_choice") == "required" for p in chat.model.main), \
        "a remark had a tool forced on it"
    assert not any(call["tool"] == "send_gmail" for call in chat.executed)
    assert "did not ask for any such action" in json.dumps(chat.model.main[-1]["messages"])


def test_a_science_question_on_the_kids_page_leaves_the_lights_alone(
        chat, monkeypatch):
    """It ran control_lights color blue on the zero-LLM path (S2 review)."""
    monkeypatch.setattr(bt, "_identify_user_from_request", lambda: "Vilda")
    chat.ask("why is the sky blue? explain how light scatters")

    assert not any(call["tool"] == "control_lights" for call in chat.executed)
    assert chat.model.main, "the question reaches the model"


def test_a_command_beside_a_question_still_drives_the_lights(chat):
    """It ran on the zero-LLM path at a37bce1, then went to the model with
    the reflex set and ran nothing (S4 review)."""
    chat.ask("lights off. how was your day?")

    assert any(call["tool"] == "control_lights" for call in chat.executed)


def test_a_reply_asked_for_with_the_noun_is_a_threaded_reply(chat):
    """It forced send_gmail: Felix would have got a new email (S4 review)."""
    chat.ask("compose a reply to the email from felix")

    assert chat.model.main[0].get("tool_choice") == "required"
    assert _tool_names(chat.model.main[0]) == {"reply_gmail"}


def test_a_forced_tool_survives_reflex_scope(chat):
    """force_tool wins. The retry that turns a phantom claim into a real
    action passes through here, and must still see the tool it forces —
    send_gmail is not in the reflex set."""
    bt.call_lm_studio(
        [{"role": "user", "content": "send that email"}],
        force_tool="send_gmail", tool_scope="reflex",
    )

    payload = chat.model.main[-1]
    assert _tool_names(payload) == {"send_gmail"}
    assert payload["tool_choice"] == "required"


# --------------------------------------------------------------------------
# Turns that are answered before the model is consulted
# --------------------------------------------------------------------------
# These three paths used to be bare `return`s buried in the middle of
# process_with_tools. They now come back as `_ChatToolChoice.reply` and are
# unwrapped by the caller, so they are worth pinning: a mistake there would
# not fail loudly, it would just start calling the model.

def test_a_blocked_tool_gets_a_decline_and_never_reaches_the_house(chat):
    reply = bt.process_with_tools(
        [{"role": "user", "content": "play some music"}], user_name="Vilda")

    content = reply["choices"][0]["message"]["content"]
    assert "not something I can do here" in content
    assert chat.executed == [], "a blocked tool must not run"


def test_a_device_command_is_answered_without_asking_the_model(chat):
    reply = bt.process_with_tools(
        [{"role": "user", "content": "turn off the lights"}], user_name="Alex")

    assert any(call["tool"] == "control_lights" for call in chat.executed), \
        f"the lights tool never ran: {[c['tool'] for c in chat.executed]}"
    assert chat.model.main == [], "the zero-LLM path must not call the model"
    assert reply["choices"][0]["message"]["content"]


def test_a_bare_greeting_skips_the_pipeline(chat):
    reply = bt.process_with_tools(
        [{"role": "user", "content": "hello"}], user_name="Alex")

    assert reply["choices"][0]["message"]["content"]
    assert chat.executed == [], "a greeting must not touch the house"


# --------------------------------------------------------------------------
# Queued images reaching the model
# --------------------------------------------------------------------------
# _chat_inject_vision is 297 lines that nothing in this suite reached until
# now: it was inline in call_lm_studio, below the seam where the model is
# stubbed. These do not pin its face-recognition prose - that is the model's
# job - only that a queued image actually arrives in the user message, because
# when this path fails Blue describes a photo he was never shown.

def _one_pixel_png(path):
    path.write_bytes(base64.b64decode(
        b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
        b"z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="))
    return path


@pytest.fixture
def queued_camera_image(monkeypatch, tmp_path):
    """One camera capture waiting to be shown, and no lingering global state."""
    image = _one_pixel_png(tmp_path / "camera_NEW_probe.png")
    queue = bt.VisionImageQueue()
    queue.pending_images = [bt.ImageInfo(
        filename=image.name, filepath=str(image), hash="deadbeef",
        is_camera_capture=True,
        added_at=datetime.datetime.now().isoformat(), is_ambient=False)]
    monkeypatch.setattr(bt, "_vision_queue", queue)
    # every global this path writes, so the run leaves nothing behind
    monkeypatch.setattr(bt, "_recent_image_paths", [], raising=False)
    monkeypatch.setattr(bt, "_recent_image_at", 0.0, raising=False)
    monkeypatch.setattr(bt, "_last_vision_image_paths", [], raising=False)
    monkeypatch.setattr(bt, "_last_vision_recognition", {}, raising=False)
    return queue


def test_a_queued_image_is_merged_into_the_last_user_message(
        queued_camera_image):
    messages = [{"role": "system", "content": "you are blue"},
                {"role": "user", "content": "what do you see?"}]

    bt._chat_inject_vision(messages)

    content = messages[-1]["content"]
    assert isinstance(content, list), "the user turn must become multipart"
    assert "image_url" in [part.get("type") for part in content], \
        "no image part reached the model"
    assert messages[0]["content"] == "you are blue", "system turn untouched"


def test_a_shown_image_is_cleared_and_remembered(queued_camera_image):
    bt._chat_inject_vision([{"role": "user", "content": "what is this?"}])

    assert queued_camera_image.pending_images == [], "queue must be drained"
    assert bt._last_vision_image_paths, "what was shown must be recorded"
    # ...and armed for "what colour is it?" without a re-upload.
    assert bt._recent_image_paths


def test_nothing_queued_leaves_the_conversation_alone(monkeypatch):
    queue = bt.VisionImageQueue()
    queue.pending_images = []
    monkeypatch.setattr(bt, "_vision_queue", queue)
    monkeypatch.setattr(bt, "_recent_image_paths", [], raising=False)

    messages = [{"role": "user", "content": "hello"}]
    bt._chat_inject_vision(messages)

    assert messages == [{"role": "user", "content": "hello"}]


def test_an_attached_image_takes_the_non_camera_path(monkeypatch, tmp_path):
    """The path where the camera-capture branch never runs.

    Nothing in the suite covered attached images as opposed to camera frames,
    and they take a visibly different route through the injector.
    """
    image = _one_pixel_png(tmp_path / "attached.png")
    queue = bt.VisionImageQueue()
    queue.pending_images = [bt.ImageInfo(
        filename=image.name, filepath=str(image), hash="cafe",
        is_camera_capture=False,          # <- attached, not a camera frame
        added_at=datetime.datetime.now().isoformat(), is_ambient=False)]
    monkeypatch.setattr(bt, "_vision_queue", queue)
    monkeypatch.setattr(bt, "_recent_image_paths", [], raising=False)
    monkeypatch.setattr(bt, "_recent_image_at", 0.0, raising=False)
    monkeypatch.setattr(bt, "_last_vision_image_paths", [], raising=False)
    monkeypatch.setattr(bt, "_last_vision_recognition", {}, raising=False)

    messages = [{"role": "user", "content": "what is in this picture?"}]
    bt._chat_inject_vision(messages)

    assert "image_url" in [p.get("type") for p in messages[-1]["content"]]


# --------------------------------------------------------------------------
# The home page
# --------------------------------------------------------------------------
# Its 13KB of HTML moved to blue/server/pages/system.py and became a Jinja
# template. Nothing exercised "/" before, so a broken placeholder or an
# unbalanced tag would have reached the browser rather than the suite.

def test_the_home_page_renders(chat):
    response = chat.client.get("/")

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert body.lstrip().startswith("<!DOCTYPE html>")
    assert "Blue AI Robot System" in body


def test_the_home_page_leaves_no_placeholder_unfilled(chat):
    """A renamed template variable renders empty rather than failing."""
    body = chat.client.get("/").get_data(as_text=True)

    assert "{{" not in body and "}}" not in body
    for label in ("Music", "Documents", "Hue Lights"):
        assert label in body, f"the {label} status chip vanished"


def test_the_home_page_reports_the_document_count(chat, monkeypatch):
    monkeypatch.setattr(bt, "load_document_index",
                        lambda: {"documents": [{"filename": f"{i}.pdf"}
                                               for i in range(7)]})
    body = chat.client.get("/").get_data(as_text=True)
    assert "Documents <b>7</b>" in body, "the document chip did not get the count"


@pytest.mark.parametrize("body", [
    {}, {"messages": []},
    {"messages": [{"role": "system", "content": "x"}]},
    {"messages": [{"role": "user", "content": "   "}]},
])
def test_a_turn_with_no_user_message_is_refused(chat, body):
    """2026-08-19: a script POSTed {} four times; each ran the live model and
    logged "I'm still here, Alex…" as if Blue had spoken unprompted."""
    response = chat.client.post("/v1/chat/completions", json=body)
    assert response.status_code == 400
    assert chat.model.payloads == []


def test_the_draft_restarts_for_each_model_call_and_ends_checking(chat):
    """After a tool, the preview shows the answer, not the lead-in plus it."""
    from blue.server.routes import stream as stream_routes

    stream_routes.open_stream("resettest")
    chat.model.queue(
        {"choices": [{"message": {
            "role": "assistant", "content": "Let me check your library.",
            "tool_calls": [{"id": "c1", "type": "function", "function": {
                "name": "search_documents", "arguments": '{"query": "memory"}'}}]}}]},
        "Memory is less a store than a practice, in your notes.",
    )
    chat.ask("what do you make of memory?", stream_id="resettest")
    body = chat.client.get("/chat/stream/resettest").get_data(as_text=True)
    events = [e for e in (json.loads(line[6:]) for line in body.splitlines()
                          if line.startswith("data: ")) if e]
    resets = [i for i, e in enumerate(events) if e.get("reset")]
    assert len(resets) >= 2, "each model call begins with a reset"
    after_last = "".join(e.get("delta", "") for e in events[resets[-1]:])
    assert after_last.strip() == "Memory is less a store than a practice, in your notes."
    assert events[-1] == {"phase": "checking"}


# --------------------------------------------------------------------------
# The suite never writes to the live memory DB, reads included
# --------------------------------------------------------------------------

def test_reading_the_live_memory_db_writes_nothing_to_it(monkeypatch):
    """search_memories and <known_facts> bump access counts on what they
    read. A run of these tests stamped two of Alex's session memories and
    all 25 facts three hours after his last turn (whole-branch review):
    conftest's _no_live_memory_touches keeps them off the live DB."""
    if not getattr(bt, "memory_system", None):
        pytest.skip("no memory system")
    opened = []

    def no_connection():
        opened.append(1)
        raise AssertionError("the live memory DB was opened for a write")

    monkeypatch.setattr(bt.memory_system, "_conn", no_connection)
    bt.memory_system._touch_memories(["ece762e9fe4b"])
    bt.memory_system._touch_facts_used(["user_name"])
    assert opened == []


def test_a_temporary_memory_db_still_counts_what_was_read(tmp_path):
    import blue_memory_improved as bmi

    memory = bmi.EnhancedMemorySystem(db_path=str(tmp_path / "m.db"))
    opened = []
    real = memory._conn
    memory._conn = lambda: opened.append(1) or real()
    memory._touch_facts_used(["user_name"])
    memory._touch_memories(["x"])
    assert opened == [1, 1]
