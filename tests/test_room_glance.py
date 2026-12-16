"""Blue glancing at the room on his own: the "notice the room" habit.

Run with: python -m pytest tests/test_room_glance.py

Blue asked for it on 2026-12-15 ("glance at the camera unprompted when the
conversation shifts in a way that suggests visual context matters, like
someone walking in or holding something up. With a hard cap on frequency").
Alex decided: conversation cues only, any of his own devices (never Vilda's
iPad, never email), at most one glance in ten minutes, and the photo is seen
for that one reply and then deleted, never logged in visual memory.

No camera is opened here: the live-preview hub is stubbed to hand back a
blank frame, and every photo is written to a temporary folder.
"""

import datetime
import os
import time

import numpy as np
import pytest

import bluetools as bt  # before blue.server.*: the package imports it

from blue.server import mail, room_glance
from test_chat_pipeline import chat, reply_of  # noqa: F401  (fixture)

# The chat fixture stubs the camera out; the glance tests take their photo
# through the real capture, with only the live-preview hub stubbed.
_REAL_CAPTURE = bt.capture_camera_image


@pytest.fixture(autouse=True)
def fresh_cap():
    room_glance.reset()
    yield
    room_glance.reset()


# --------------------------------------------------------------- the cues

ARRIVALS = [
    "Stella just came in",
    "oh look who's here",
    "guess who is back!",
    "Emmy just got home from school",
    "say hi to Sam",
    "meet my friend Dana",
    "this is my colleague Priya",
    "we have guests",
    "someone is here",
    "Stella’s here now",
    "she just walked in, say hello",
]
SHOWINGS = [
    "check this out",
    "look at this",
    "look at what I made",
    "I'm holding up my drawing",
    "how do I look?",
    "can you see this?",
    "what do you think of my new haircut",
    "I am wearing the hat you picked",
]
NOT_CUES = [
    "Emmy just got an A on her test",          # got, with no where
    "I just got home",                          # the speaker is no one new
    "we just came back from the store",
    "say hi to Emmy for me",                    # a message passed on
    "we have guests tomorrow",                  # expected, not here
    "my friend came by yesterday",
    "if someone walks in say hi",
    "check this out https://example.com",       # on a screen
    "look at this article",
    "look at this code",
    "this is my daughter's homework",
    "say hi to the students",                   # a class introduction
    "why don't you say hi to the class?",
    "say hello to everyone",
    "meet my students",
    "don't look, Stella just came in",          # told not to
    "what do you think of my new job",
    "how does this look",                       # a draft, as often as not
    "check it out sometime",
    "who is your creator",
    "read your own files",
    "what do you think of this idea",
    "",
]


@pytest.mark.parametrize("text", ARRIVALS)
def test_someone_arriving_is_an_arrival(text):
    assert room_glance.glance_cue(text) == room_glance.ARRIVAL


@pytest.mark.parametrize("text", SHOWINGS)
def test_something_held_up_is_a_showing(text):
    assert room_glance.glance_cue(text) == room_glance.SHOWING


@pytest.mark.parametrize("text", NOT_CUES)
def test_no_cue(text):
    assert room_glance.glance_cue(text) is None


def test_who_may_glance():
    cue = "Stella just came in"
    assert room_glance.should_glance(cue, owner=True) == room_glance.ARRIVAL
    assert room_glance.should_glance(cue, owner=False) is None
    assert room_glance.should_glance(cue, owner=True, explicit_camera=True) is None
    assert room_glance.should_glance(cue, owner=True, images_pending=True) is None
    assert room_glance.should_glance(cue, owner=True, no_model=True) is None


def test_an_attached_document_is_what_check_this_out_means():
    assert room_glance.should_glance("check this out", owner=True,
                                     outside_text=True) is None
    # Someone arriving is still someone arriving.
    assert room_glance.should_glance("Stella just came in", owner=True,
                                     outside_text=True) == room_glance.ARRIVAL


# ---------------------------------------------------------------- the cap

def test_one_glance_in_ten_minutes():
    assert room_glance.claim(now=1000.0)
    assert not room_glance.claim(now=1000.0 + 599)
    assert room_glance.claim(now=1000.0 + 600)
    assert room_glance.seconds_since(now=1000.0 + 660) == 60


# --------------------------------------------------------------- the files

def test_sweep_deletes_only_old_glance_photos(tmp_path):
    old = tmp_path / "glance_old.jpg"
    new = tmp_path / "glance_new.jpg"
    photo = tmp_path / "camera_NEW_20261215.jpg"
    for path in (old, new, photo):
        path.write_bytes(b"x")
    long_ago = time.time() - 3600
    os.utime(old, (long_ago, long_ago))
    os.utime(photo, (long_ago, long_ago))

    assert room_glance.sweep(str(tmp_path)) == 1
    assert not old.exists() and new.exists() and photo.exists()


def test_discard_never_deletes_another_photo(tmp_path):
    photo = tmp_path / "camera_NEW_1.jpg"
    photo.write_bytes(b"x")
    assert room_glance.discard([str(photo)]) == 0
    assert photo.exists()


# ------------------------------------------------- shown once, kept nowhere

def _blank_jpeg(path):
    import cv2
    cv2.imwrite(str(path), np.zeros((24, 32, 3), dtype=np.uint8))
    return path


def _queue_glance(monkeypatch, path, added_at=None):
    queue = bt.VisionImageQueue()
    queue.pending_images = [bt.ImageInfo(
        filename=path.name, filepath=str(path), hash="g1a2c3e4",
        is_camera_capture=True,
        added_at=(added_at or datetime.datetime.now()).isoformat(),
        glance=room_glance.ARRIVAL)]
    monkeypatch.setattr(bt, "_vision_queue", queue)
    for name, value in (("_recent_image_paths", []), ("_recent_image_at", 0.0),
                        ("_last_vision_image_paths", []),
                        ("_last_vision_recognition", {})):
        monkeypatch.setattr(bt, name, value, raising=False)
    return queue


class FakeVisualMemory:
    """Records any observation; answers every read with nothing."""

    def __init__(self):
        self.logged = []

    def get_recognition_context(self, **kwargs):
        return ""

    def get_all_people(self):
        return []

    def get_recognition_people(self):
        return []

    def get_visual_history_context(self, **kwargs):
        return "[RECENT VISUAL HISTORY: the desk, an hour ago]"

    def detect_scene_changes(self, *args, **kwargs):
        return {"has_previous": True, "time_since": "an hour"}

    def entities_with_images(self, *args):
        return []

    def canonicalize_people(self, people):
        return people

    def get_all_places(self):
        return []

    def log_observation(self, **kwargs):
        self.logged.append(kwargs)
        return 1


def test_a_glance_is_shown_once_then_deleted_and_never_logged(monkeypatch, tmp_path):
    photo = _blank_jpeg(tmp_path / "glance_20261215_204800_000001.jpg")
    queue = _queue_glance(monkeypatch, photo)
    vm = FakeVisualMemory()
    monkeypatch.setattr(bt, "VISUAL_MEMORY_AVAILABLE", True)
    monkeypatch.setattr(bt, "FACE_RECOGNITION_AVAILABLE", False)
    monkeypatch.setattr(bt, "get_visual_memory", lambda: vm)
    monkeypatch.setenv("BLUE_RECOGNITION_REFS", "0")
    messages = [{"role": "user", "content": "Stella just came in"}]

    bt._chat_inject_vision(messages)

    content = messages[-1]["content"]
    text = "\n".join(p.get("text", "") for p in content if p.get("type") == "text")
    assert "[A GLANCE" in text and room_glance.LABEL in text
    assert "image_url" in [p.get("type") for p in content]
    # Not asked to describe the room or compare it with an earlier look.
    assert "Describe what you ACTUALLY see" not in text
    assert "RECENT VISUAL HISTORY" not in text and "SCENE CONTEXT" not in text
    assert queue.pending_images == []
    assert not photo.exists(), "the glance photo was kept"
    assert bt._recent_image_paths == [], "kept for a follow-up"
    bt._save_visual_observation("Stella is by the door.")
    assert vm.logged == [], "logged in visual memory"


def test_a_glance_from_a_turn_that_never_asked_is_dropped(monkeypatch, tmp_path):
    photo = _blank_jpeg(tmp_path / "glance_old.jpg")
    _queue_glance(monkeypatch, photo,
                  added_at=datetime.datetime.now() - datetime.timedelta(minutes=10))
    monkeypatch.setattr(bt, "VISUAL_MEMORY_AVAILABLE", False)
    messages = [{"role": "user", "content": "what's for dinner?"}]

    bt._chat_inject_vision(messages)

    assert messages == [{"role": "user", "content": "what's for dinner?"}]
    assert not photo.exists()


def test_an_email_reply_never_shows_a_glance(monkeypatch, tmp_path):
    photo = _blank_jpeg(tmp_path / "glance_now.jpg")
    queue = _queue_glance(monkeypatch, photo)
    messages = [{"role": "user", "content": "hi Blue"}]

    assert mail._inject_pending_vision(messages, waiting=()) is False
    assert messages == [{"role": "user", "content": "hi Blue"}]
    assert len(queue.pending_images) == 1, "the chat turn's glance was taken"


# ------------------------------------------------------------ end to end

@pytest.fixture
def glance_chat(chat, monkeypatch, tmp_path):
    """The chat fixture with the camera stubbed at the live-preview hub: a
    capture runs for real, but takes a blank frame and saves it to tmp."""
    shots = []

    def hub_capture(zoom, zoom_region):
        shots.append((zoom, zoom_region))
        return np.zeros((24, 32, 3), dtype=np.uint8), 1.0

    monkeypatch.setenv("BLUE_ROOM_GLANCE", "1")
    monkeypatch.setattr(bt, "capture_camera_image", _REAL_CAPTURE)
    monkeypatch.setattr(bt, "_cam_hub_active", lambda: True)
    monkeypatch.setattr(bt, "_cam_hub_capture", hub_capture)
    monkeypatch.setattr(bt, "CAMERA_FOLDER", str(tmp_path))
    monkeypatch.setattr(bt, "_vision_queue", bt.ChatWindowVisionQueues())
    monkeypatch.setattr(bt, "VISUAL_MEMORY_AVAILABLE", False)
    for name, value in (("_recent_image_paths", []), ("_recent_image_at", 0.0),
                        ("_last_vision_image_paths", []),
                        ("_last_vision_recognition", {})):
        monkeypatch.setattr(bt, name, value, raising=False)
    chat.shots = shots
    chat.folder = tmp_path
    return chat


def _shown_glance(payload):
    for message in payload["messages"]:
        content = message.get("content")
        if message.get("role") == "user" and isinstance(content, list):
            texts = " ".join(p.get("text", "") for p in content if p.get("type") == "text")
            if "[A GLANCE" in texts and any(p.get("type") == "image_url" for p in content):
                return True
    return False


def test_alex_says_someone_came_in_and_blue_glances(glance_chat):
    glance_chat.model.queue("Hi Stella!")
    response = glance_chat.ask("Stella just came in")
    assert response.status_code == 200
    assert len(glance_chat.shots) == 1
    assert _shown_glance(glance_chat.model.main[0]), "the glance never reached the model"
    assert list(glance_chat.folder.glob("glance_*")) == [], "the photo was kept"
    assert list(glance_chat.folder.iterdir()) == []


def test_not_again_within_ten_minutes(glance_chat):
    glance_chat.ask("Stella just came in")
    glance_chat.ask("oh and look who's here, Emmy too")
    assert len(glance_chat.shots) == 1
    assert not _shown_glance(glance_chat.model.main[-1])


def test_vildas_ipad_never_glances(glance_chat):
    glance_chat.client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "look at this! I'm holding up my drawing"}],
              "robot": "blue"},
        headers={"X-Blue-Device": "ipad"})
    assert glance_chat.shots == []


def test_the_switch_turns_it_off(glance_chat, monkeypatch):
    monkeypatch.setenv("BLUE_ROOM_GLANCE", "0")
    glance_chat.ask("Stella just came in")
    assert glance_chat.shots == []


def test_the_suite_never_glances_unless_a_test_asks():
    """conftest forces it off: a cue in any other test's chat must not open
    the real camera (two class-greeting tests did, 2026-12-15)."""
    assert os.environ.get("BLUE_ROOM_GLANCE") == "0"


def test_no_cue_no_glance(glance_chat):
    glance_chat.ask("how was your afternoon?")
    assert glance_chat.shots == []


def test_an_explicit_look_is_the_camera_tools_not_a_glance(glance_chat):
    """The selector's capture_camera takes that photo (stubbed here); a glance
    besides would open the camera twice."""
    glance_chat.ask("what do you see right now? Stella just came in")
    assert glance_chat.shots == []
    assert room_glance.seconds_since() is None, "the cap was spent anyway"


def test_check_this_out_with_a_document_is_the_document(glance_chat):
    glance_chat.ask('check this out\n[Attached document: notes.txt]\n"""\n'
                    'Notes from the meeting.\n"""')
    assert glance_chat.shots == []
