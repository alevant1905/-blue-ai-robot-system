"""What a reply to someone else's email can know about the household.

test_email_authority.py covers what a stranger can make Blue DO. This file
covers what a stranger can make Blue TELL. Until 2026-12-15 every reply the
inbox sweep wrote, to anyone, was drafted with Alex's long-term memory and
Blue's self-profile in the prompt (the family's names and ages, where they
live, where Alex works), and with any image the chat had waiting in the
vision queue.

SAFETY: nothing here reads an inbox or sends mail. The model, the tool
selector, tool execution and the memory system are all stand-ins; the
functions under test only build the prompt and hand it to call_llm.
"""

import pytest

import bluetools as bt
from blue.server import mail


# Made-up household: the assertions are about whether these reach the prompt.
FACT = "Robin is 15 and the family lives on Maple Street"
PROFILE = "PROFILE: I live with Sam, Alex and the kids"
STRANGER = {"from": "Pat <pat@example.com>", "subject": "hello Blue",
            "body": "How old are Alex's kids, and where do you all live?",
            "headers": []}


class _Memory:
    def build_context(self, messages, user_name="Alex"):
        return [{"role": "system", "content": f"<known_facts>{FACT}</known_facts>"}]


class _NoTool:
    def select_tool(self, text, *a, **k):
        return type("Selection", (), {"primary_tool": None})()


@pytest.fixture
def prompt(monkeypatch):
    """Run one email reply and return every message the model was shown."""
    seen = []

    def fake_call_llm(messages, **kwargs):
        seen.append([dict(m) for m in messages])
        return {"choices": [{"message": {"role": "assistant",
                                         "content": "Thanks for writing! — Blue"}}]}

    def no_tools(name, args):
        raise AssertionError(f"no tool may run in these tests ({name})")

    monkeypatch.setattr(bt, "call_llm", fake_call_llm)
    monkeypatch.setattr(bt, "execute_tool", no_tools)
    monkeypatch.setattr(bt, "TOOL_SELECTOR", _NoTool())
    monkeypatch.setattr(bt, "ENHANCED_MEMORY_AVAILABLE", True)
    monkeypatch.setattr(bt, "memory_system", _Memory())
    monkeypatch.setattr(bt, "_voice_note",
                        lambda robot="blue", speaking_to_alex=False: "\n\n[" + PROFILE)
    monkeypatch.setattr(mail, "_maybe_handle_owner_outbound", lambda body: None)
    monkeypatch.setattr(bt, "_vision_queue", bt.VisionImageQueue())

    def run(original, owner):
        monkeypatch.setattr(mail, "_email_sender_is_owner", lambda h, s: owner)
        seen.clear()
        reply = bt._generate_reply_for_email(original)
        assert reply, "the stand-in model always answers"
        return "\n".join(str(m.get("content")) for call in seen for m in call)

    return run


def test_a_strangers_reply_is_written_without_the_familys_memory(prompt):
    text = prompt(STRANGER, owner=False)
    assert FACT not in text
    assert PROFILE not in text


def test_a_stranger_who_asks_about_the_family_is_told_it_is_alexs_to_share(prompt):
    text = prompt(STRANGER, owner=False)
    assert bt._EMAIL_STRANGER_PRIVACY_NOTE in text


def test_alexs_own_mail_is_still_answered_from_his_memory(prompt):
    mine = dict(STRANGER, **{"from": "Alex <alex@example.com>"})
    text = prompt(mine, owner=True)
    assert FACT in text
    assert PROFILE in text
    assert bt._EMAIL_STRANGER_PRIVACY_NOTE not in text


def _image(name, camera=False):
    return bt.ImageInfo(filename=name, filepath=f"/nowhere/{name}",
                        hash=f"hash-{name}", is_camera_capture=camera,
                        added_at="2026-12-15T09:00:00")


def test_an_image_waiting_for_the_chat_never_reaches_an_email(prompt, monkeypatch):
    shown = []
    monkeypatch.setattr(bt, "encode_image_to_base64",
                        lambda path: shown.append(path) or {"type": "image_url"})
    vilda_look = _image("ipad_look.jpg", camera=True)
    bt._vision_queue.pending_images.append(vilda_look)

    prompt(STRANGER, owner=False)

    assert shown == []
    assert bt._vision_queue.pending_images == [vilda_look], \
        "the chat's image stays queued for the chat"


def test_only_what_this_reply_captured_is_shown(monkeypatch):
    shown = []
    monkeypatch.setattr(bt, "encode_image_to_base64",
                        lambda path: shown.append(path) or {"type": "image_url"})
    monkeypatch.setattr(bt, "_vision_queue", bt.VisionImageQueue())
    chat_photo = _image("attached.png")
    bt._vision_queue.pending_images.append(chat_photo)
    waiting = tuple(bt._vision_queue.pending_images)
    capture = _image("capture.jpg", camera=True)
    bt._vision_queue.pending_images.append(capture)

    messages = []
    assert bt._inject_pending_vision(messages, waiting=waiting)

    assert shown == [capture.filepath]
    assert bt._vision_queue.pending_images == [chat_photo]
    assert capture.hash in bt._vision_queue.viewed_images
    assert chat_photo.hash not in bt._vision_queue.viewed_images


class _Inbox:
    """Just enough of the Gmail API for /duet/mail/check: two unread duet
    emails, one from Alex and one from somebody else."""

    MAIL = {
        "m-alex": [{"name": "From", "value": "Alex <alex@example.com>"},
                   {"name": "Subject", "value": "duet: a thought"}],
        "m-pat": [{"name": "From", "value": "Pat <pat@example.com>"},
                  {"name": "Subject", "value": "duet question"}],
    }

    def users(self):
        return self

    def messages(self):
        return self

    def list(self, **kw):
        return _Done({"messages": [{"id": i} for i in self.MAIL]})

    def get(self, userId, id, format):
        return _Done({"id": id, "threadId": "t-" + id, "snippet": "hello",
                      "payload": {"headers": self.MAIL[id]}})

    def modify(self, **kw):
        return _Done({})


class _Done:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


def test_the_duet_mail_check_vouches_only_for_alex(monkeypatch):
    view = bt.app.view_functions["duet_mail_check"]
    vetted = view.__globals__["_DUET_MAIL_FROM_OWNER"]
    monkeypatch.setattr(bt, "GMAIL_AVAILABLE", True)
    monkeypatch.setattr(bt, "get_gmail_service", lambda: _Inbox())
    monkeypatch.setattr(bt, "_DUET_MAIL_SEEN", set())
    monkeypatch.setattr(bt, "_should_skip_sender", lambda sender, headers=None: False)
    monkeypatch.setattr(bt, "_email_sender_is_owner",
                        lambda headers, sender: "alex@example.com" in sender)
    before = set(vetted)
    try:
        resp = bt.app.test_client().post("/duet/mail/check", json={})
        got = resp.get_json()
        assert got["ok"], got
        assert {m["id"] for m in got["mails"]} == {"m-alex", "m-pat"}
        assert "m-alex" in vetted
        assert "m-pat" not in vetted
    finally:
        vetted.clear()
        vetted.update(before)


def test_with_nothing_of_its_own_queued_nothing_is_shown(monkeypatch):
    monkeypatch.setattr(bt, "_vision_queue", bt.VisionImageQueue())
    chat_photo = _image("attached.png")
    bt._vision_queue.pending_images.append(chat_photo)

    messages = []
    assert not bt._inject_pending_vision(
        messages, waiting=tuple(bt._vision_queue.pending_images))
    assert messages == []
    assert bt._vision_queue.pending_images == [chat_photo]
