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

    def run(robot, focus, on_setup=lambda: None):
        def system_message(messages, **kwargs):
            on_setup()
            raise _Stop

        monkeypatch.setattr(bt, "_chat_system_message", system_message)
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
