"""Two conversations at once keep their own robot and library picks.

Waitress serves 8 requests at a time. The robot a chat turn is addressed to
and the Context panel's library picks were plain module globals, set at the
start of process_with_tools: a Panel turn and a phone chat running together
could swap them mid-turn, so an observation was saved as the wrong robot's
or a search scoped to the other conversation's course (2026-12-15).

Every turn here stops right after that set-up, before any model call or
tool: nothing is sent to LM Studio and nothing is done in the house.
"""

import threading

import pytest

import bluetools as bt


class _Stop(Exception):
    """Ends a turn once it has been set up."""


@pytest.fixture
def turn(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a tool ran in a test that never asks for one")

    monkeypatch.setattr(bt, "execute_tool", refuse)
    # Put the module values back afterwards: a turn leaves its own there.
    monkeypatch.setattr(bt, "_ACTIVE_CHAT_ROBOT", "blue")
    monkeypatch.setattr(bt, "_ACTIVE_FOCUS_DOCS", [])
    monkeypatch.setattr(bt, "_ACTIVE_FOCUS_FOLDERS", [])

    # One stand-in for the whole test, calling the hook of whichever thread
    # reached it. Each thread installing its own (as this did until
    # 2026-12-15) let the second replace the first's, so under a slower run
    # (coverage) both turns ran the same hook and one result overwrote the
    # other: a failure of the test, not of the isolation it checks.
    hooks = {}

    def system_message(messages, **kwargs):
        hooks.get(threading.get_ident(), lambda: None)()
        raise _Stop

    monkeypatch.setattr(bt, "_chat_system_message", system_message)

    def run(robot, focus, on_setup=lambda: None):
        hooks[threading.get_ident()] = on_setup
        with pytest.raises(_Stop):
            bt.process_with_tools([{"role": "user", "content": "hi"}],
                                  robot=robot, focus=focus)

    return run


def test_two_conversations_at_once_keep_their_own_robot_and_picks(turn):
    both_set_up = threading.Barrier(2, timeout=10)
    seen = {}

    def conversation(robot, focus):
        def look():
            # Both turns are set up before either looks: as globals, the
            # second one's set-up overwrote the first's.
            both_set_up.wait()
            seen[robot] = (bt._active_chat_robot(), bt._active_focus())
        turn(robot, focus, on_setup=look)

    threads = [
        threading.Thread(target=conversation, args=("hexia", {"docs": ["Reigeluth.pdf"]})),
        threading.Thread(target=conversation, args=("blue", {"folders": ["DH399"]})),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)

    assert seen == {
        "hexia": ("hexia", (["Reigeluth.pdf"], [])),
        "blue": ("blue", ([], ["DH399"])),
    }


def test_a_finished_turn_leaves_nothing_on_its_thread(turn):
    turn("hexia", {"docs": ["Reigeluth.pdf"]})

    assert not vars(bt._CHAT_TURN), "a pooled thread's next request starts clean"


def test_outside_a_turn_the_last_turns_robot_is_still_known(turn):
    """Speech after the reply runs outside the turn, and must still move
    the head of the robot who answered."""
    turn("hexia", {"folders": ["DH201"]})

    assert bt._active_chat_robot() == "hexia"
    assert bt._active_focus() == ([], ["DH201"])


def test_what_a_test_sets_is_what_is_read_outside_a_turn(turn, monkeypatch):
    monkeypatch.setattr(bt, "_ACTIVE_FOCUS_FOLDERS", ["DH399"])
    monkeypatch.setattr(bt, "_ACTIVE_CHAT_ROBOT", "casper")

    assert bt._active_focus() == ([], ["DH399"])
    assert bt._active_chat_robot() == "casper"


# --------------------------------------------------------------------------
# The photo a turn was shown, and the conversation tracker
# --------------------------------------------------------------------------

def test_a_turn_only_sees_the_photo_it_was_shown(turn, monkeypatch):
    """The record of which photo was just shown (and its face matches) was a
    module global: a reply in one window could be saved as the description of
    a photo shown in another, at the same moment (fixed 2026-12-15)."""
    monkeypatch.setattr(bt, "_last_vision_image_paths", [])
    monkeypatch.setattr(bt, "_last_vision_recognition", {})
    both_set_up = threading.Barrier(2, timeout=10)
    shown_both = threading.Barrier(2, timeout=10)
    seen = {}

    def conversation(robot, photo):
        def look():
            both_set_up.wait()
            if photo:
                bt._set_turn_vision("_last_vision_image_paths", [photo])
            shown_both.wait()
            seen[robot] = bt._turn_vision("_last_vision_image_paths")
        turn(robot, {}, on_setup=look)

    threads = [threading.Thread(target=conversation, args=("blue", "phone.jpg")),
               threading.Thread(target=conversation, args=("hexia", None))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    assert seen == {"blue": ["phone.jpg"], "hexia": []}


def test_outside_a_turn_the_module_copy_is_used(monkeypatch):
    """The email thread and the tests read and write the module copies."""
    monkeypatch.setattr(bt, "_last_vision_image_paths", ["x.jpg"])
    assert bt._turn_vision("_last_vision_image_paths") == ["x.jpg"]
    bt._set_turn_vision("_last_vision_image_paths", [])
    assert bt._last_vision_image_paths == []


def test_each_conversation_has_its_own_tracker(monkeypatch):
    """One ConversationState served every window and robot: a correction
    ("no, make it blue") could act on another window's last tool, and the
    no-repeat filter dropped sentences said to somebody else."""
    monkeypatch.setattr(bt, "_CONVERSATION_STATES", None)

    def state_in(window, robot):
        monkeypatch.setattr(bt, "_ACTIVE_CHAT_ROBOT", robot)
        with bt.app.test_request_context(
                "/v1/chat/completions", method="POST",
                headers={"X-Blue-Chat-Window": window}):
            return bt.get_conversation_state()

    phone = state_in("wPhone", "blue")
    phone.record_tool_use("control_lights", success=True)
    phone.recent_phrases.append("The lights are on.")
    desk = state_in("wDesk", "blue")
    assert desk is not phone and desk.last_tool_used is None
    assert desk.recent_phrases == []
    assert state_in("wPhone", "hexia") is not phone
    assert state_in("wPhone", "blue") is phone
    assert bt.latest_conversation_state() is phone


def test_the_trackers_are_bounded(monkeypatch):
    monkeypatch.setattr(bt, "_CONVERSATION_STATES", None)
    for i in range(bt._CONVERSATION_STATES_MAX + 20):
        bt.get_conversation_state(("w%d" % i, "blue"))
    assert len(bt._CONVERSATION_STATES) == bt._CONVERSATION_STATES_MAX
