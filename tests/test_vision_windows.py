"""An image staged in one chat window is seen by that window's next message only.

There was one queue of images waiting to be seen for the whole server. A
photo attached on the phone could be described in a conversation running on
the PC at the same moment, or by Panel, whichever asked the model first
(2026-12-15). The chat page now names its window (X-Blue-Chat-Window) on
every attachment, eye frame and message, and each window has its own queue.
Everything that names no window (Panel, the email thread, an older chat
page) shares one queue, as the whole server used to.

Nothing here reaches the camera, the model or the real camera folder.
"""

import base64
import io
import time

import pytest

import bluetools as bt
from blue.server.pages.chat import CHAT_HTML
from blue.server.static import with_scripts

# The page's script lives in blue/server/static/js/chat.js since 2026-12-15.
CHAT_HTML = with_scripts(CHAT_HTML)

PIXEL = base64.b64decode(
    b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    b"z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


@pytest.fixture
def queues(monkeypatch, tmp_path):
    def refuse(*args, **kwargs):
        raise AssertionError("a tool ran in a test that never asks for one")

    monkeypatch.setattr(bt, "execute_tool", refuse)
    monkeypatch.setattr(bt, "CAMERA_FOLDER", str(tmp_path / "camera"))
    fresh = bt.ChatWindowVisionQueues()
    monkeypatch.setattr(bt, "_vision_queue", fresh)
    # Every global the injector writes, so a run leaves nothing behind.
    monkeypatch.setattr(bt, "_recent_image_paths", [])
    monkeypatch.setattr(bt, "_recent_image_at", 0.0)
    monkeypatch.setattr(bt, "_recent_image_window", "")
    monkeypatch.setattr(bt, "_last_vision_image_paths", [])
    monkeypatch.setattr(bt, "_last_vision_recognition", {})
    return fresh


def _stage(queues, window, path):
    """As /chat/attach stages it: add_image fingerprints the file, and that
    fingerprint is what "already viewed" checks."""
    path.write_bytes(PIXEL)
    queues.for_window(window).add_image(str(path), path.name, is_camera=False)


def _in_window(window):
    headers = {"X-Blue-Chat-Window": window} if window else {}
    return bt.app.test_request_context("/v1/chat/completions", method="POST",
                                       headers=headers)


def _images_shown(messages):
    content = messages[-1]["content"]
    if not isinstance(content, list):
        return 0
    return sum(1 for part in content if part.get("type") == "image_url")


def test_an_attachment_waits_in_its_own_windows_queue(queues):
    client = bt.app.test_client()
    for window, name in (("wPhone", "phone.png"), ("wDesk", "desk.png")):
        res = client.post(
            "/chat/attach", headers={"X-Blue-Chat-Window": window},
            data={"files": (io.BytesIO(PIXEL), name)},
            content_type="multipart/form-data",
            environ_base={"REMOTE_ADDR": "127.0.0.1"})
        assert res.status_code == 200, res.get_data(as_text=True)

    assert [i.filename for i in queues.for_window("wPhone").pending_images] == ["phone.png"]
    assert [i.filename for i in queues.for_window("wDesk").pending_images] == ["desk.png"]
    assert queues.for_window("").pending_images == [], \
        "Panel and email see neither window's photo"


def test_a_message_is_shown_its_own_windows_image_and_no_other(queues, tmp_path):
    _stage(queues, "wPhone", tmp_path / "phone.png")
    _stage(queues, "wDesk", tmp_path / "desk.png")

    messages = [{"role": "user", "content": "what is in this picture?"}]
    with _in_window("wDesk"):
        bt._chat_inject_vision(messages)

    assert _images_shown(messages) == 1
    assert queues.for_window("wDesk").pending_images == []
    assert [i.filename for i in queues.for_window("wPhone").pending_images] == ["phone.png"], \
        "the phone's photo still waits for the phone's next message"


def test_a_window_with_nothing_staged_sees_nothing(queues, tmp_path):
    _stage(queues, "wPhone", tmp_path / "phone.png")

    messages = [{"role": "user", "content": "what do you think?"}]
    with _in_window("wDesk"):
        assert not bt._vision_queue.has_images()
        bt._chat_inject_vision(messages)

    assert messages == [{"role": "user", "content": "what do you think?"}]


def test_a_follow_up_never_brings_back_another_windows_photo(queues, tmp_path):
    """"What colour is it?" may bring back the photo just discussed, in
    the window it was shown in. In another window that photo is unseen, so
    it would have been shown there."""
    photo = tmp_path / "phone.png"
    photo.write_bytes(PIXEL)
    bt._recent_image_paths[:] = [str(photo)]
    bt._recent_image_at = time.time()
    bt._recent_image_window = "wPhone"

    messages = [{"role": "user", "content": "what colour is it?"}]
    with _in_window("wDesk"):
        bt._chat_inject_vision(messages)

    assert _images_shown(messages) == 0


# --- the follow-up, in the window the photo was shown in -----------------------
# It never worked: the photo it brought back was skipped as already viewed,
# every time (2026-05 to 2026-12-15). Its test of "still about the photo"
# took any message of five words or fewer, so "thanks!" would have counted.

def _show_then_ask(queues, tmp_path, question):
    _stage(queues, "wDesk", tmp_path / "desk.png")
    with _in_window("wDesk"):
        first = [{"role": "user", "content": "what is in this picture?"}]
        bt._chat_inject_vision(first)
        assert _images_shown(first) == 1
        follow_up = [{"role": "user", "content": question}]
        bt._chat_inject_vision(follow_up)
    return follow_up


def test_a_question_about_the_photo_just_shown_brings_it_back(queues, tmp_path):
    follow_up = _show_then_ask(queues, tmp_path, "what colour is it?")

    assert _images_shown(follow_up) == 1


def test_small_talk_after_a_photo_does_not_bring_it_back(queues, tmp_path):
    follow_up = _show_then_ask(queues, tmp_path, "thanks!")

    assert _images_shown(follow_up) == 0


def test_an_answer_about_a_photo_brought_back_is_not_a_new_observation(queues, tmp_path):
    """It was logged when first seen; "it's navy blue" is not another
    sighting. A second follow-up still finds the photo."""
    _show_then_ask(queues, tmp_path, "what colour is it?")

    assert bt._last_vision_image_paths == []
    assert bt._recent_image_paths, "a second follow-up can still bring it back"


def test_the_follow_up_window_closes(queues, tmp_path, monkeypatch):
    _stage(queues, "wDesk", tmp_path / "desk.png")
    with _in_window("wDesk"):
        bt._chat_inject_vision([{"role": "user", "content": "what is this?"}])
        bt._recent_image_at -= 6 * 60          # five minutes by default
        follow_up = [{"role": "user", "content": "what colour is it?"}]
        bt._chat_inject_vision(follow_up)

    assert _images_shown(follow_up) == 0


@pytest.mark.parametrize("text", [
    "what colour is it?", "What color is it", "who's that?", "What’s that?",
    "what's in the background?", "how many people are there?",
    "describe it again", "zoom in on the left", "what does the sign say?",
    "can you look again?", "what is he wearing?", "is that a dog?",
    "the photo is blurry", "what breed is it?", "what do you think of it?",
])
def test_still_about_the_photo(text):
    assert bt._refers_to_recent_image(text)


@pytest.mark.parametrize("text", [
    "thanks!", "ok cool", "nice", "lol", "great, thanks", "yes", "good night",
    "what time is it?", "is it raining?", "how's it going?", "is that right?",
    "what does that mean?", "is she coming home tonight?",
    "play some jazz", "remind me to call the dentist tomorrow", "tell me a joke",
    "what's the weather like today?", "who is the president of france?",
    "can you set a timer for ten minutes?", "what's on my calendar tomorrow?",
    "", None,
])
def test_not_about_the_photo(text):
    assert not bt._refers_to_recent_image(text)


def test_whatever_names_no_window_shares_one_queue_as_before(queues, tmp_path):
    _stage(queues, "", tmp_path / "panel.png")

    with _in_window(""):
        assert [i.filename for i in bt._vision_queue.pending_images] == ["panel.png"]
    assert [i.filename for i in bt._vision_queue.pending_images] == ["panel.png"], \
        "outside any request (the email thread) it is the same queue"


@pytest.mark.parametrize("bad", ["../etc", "w" * 65, "a b", "<script>"])
def test_a_malformed_window_is_no_window(bad):
    with _in_window(bad):
        assert bt._chat_window() == ""


def test_an_unused_windows_queue_is_dropped_after_a_day(queues, monkeypatch, tmp_path):
    _stage(queues, "wOld", tmp_path / "old.png")
    later = time.time() + queues.IDLE_SECONDS + 60
    monkeypatch.setattr(bt._time, "time", lambda: later)

    queues.for_window("wNew")

    assert queues.for_window("wOld").pending_images == []


def test_the_chat_page_names_its_window_on_all_three_requests():
    for path in ("'/chat/attach'", "'/chat/eyes'", "'/v1/chat/completions'"):
        start = CHAT_HTML.index("fetch(" + path)
        call = CHAT_HTML[start:start + 300]
        assert "'X-Blue-Chat-Window': CHAT_WINDOW" in call, path
