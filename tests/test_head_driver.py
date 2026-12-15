"""The Ohbot head driver (blue/head.py RobotHead): Blue's and Hexia's heads.

A fake board stands in for the serial one, the board registry lives in a
dict instead of data/heads.json, and each head's calibration goes to
tmp_path. Nothing here opens a port or moves a real head.
"""

import json
import threading
import time as _time

import pytest

from blue import head
from blue.head import (BOTTOMLIP, EYETURN, HEADNOD, HEADTURN, LIDBLINK,
                       TOPLIP)


class FakeSerial:
    closed = False

    def close(self):
        self.closed = True


class FakeOhbot:
    def __init__(self, connected=True):
        self.connected = connected
        self.moves, self.detached, self.colours, self.said = [], [], [], []
        self.resets = 0
        self.closed = False
        self.isAttached = {m: True for m in range(8)}
        self.attached_at_move = []
        self.ser = FakeSerial()

    def move(self, motor, pos, speed):
        self.attached_at_move.append(self.isAttached[motor])
        self.isAttached[motor] = True
        self.moves.append((motor, pos, speed))

    def detach(self, motor):
        self.detached.append(motor)

    def reset(self):
        self.resets += 1

    def eyeColour(self, r, g, b):
        self.colours.append((r, g, b))

    def say(self, text, untilDone=True, lipSync=True):
        self.said.append((text, lipSync))

    def close(self):
        self.closed = True

    def last(self, motor):
        return [p for m, p, _ in self.moves if m == motor][-1]


@pytest.fixture
def board(monkeypatch):
    """One Ohbot board on COM7 with serial SN1, and an empty registry."""
    registry = {}
    fake = FakeOhbot()
    monkeypatch.setattr(head, "_OHBOT_LIB", True)
    monkeypatch.setattr(head, "_load_registry", lambda: json.loads(json.dumps(registry)))
    monkeypatch.setattr(head, "_save_registry",
                        lambda reg: (registry.clear(), registry.update(reg)))
    monkeypatch.setattr(head, "_list_boards",
                        lambda: [{"device": "COM7", "serial_number": "SN1"}])
    monkeypatch.setattr(head, "_serial_for_port", lambda device: "SN1")
    monkeypatch.setattr(head, "_load_private_ohbot", lambda tag, port: fake)
    monkeypatch.setattr(head.time, "sleep", lambda s: None)
    fake.registry = registry
    return fake


def make(name, tmp_path, monkeypatch, connect=True):
    h = head.RobotHead(name, str(tmp_path / f"{name}_calibration.json"))
    monkeypatch.setattr(h, "_start_auto_thread", lambda: None)
    if connect:
        assert h.init() is True
    return h


# --- connecting ---------------------------------------------------------------

def test_a_pinned_board_connects_and_parks_at_the_calibrated_centres(board, tmp_path, monkeypatch):
    board.registry["hexia"] = {"serial_number": "SN1"}
    h = make("hexia", tmp_path, monkeypatch)
    assert h.is_available() and h._port == "COM7" and board.resets == 1
    parked = {m: p for m, p, _ in board.moves}
    assert parked == {m: h.center(m) for m in h.supported_motors}
    assert parked[LIDBLINK] == 8.0


def test_blue_claims_a_lone_board_and_pins_it(board, tmp_path, monkeypatch):
    make("blue", tmp_path, monkeypatch)
    assert board.registry["blue"] == {"serial_number": "SN1", "port_hint": "COM7",
                                      "driver": "ohbot"}


def test_a_second_robot_never_grabs_an_unassigned_board(board, tmp_path, monkeypatch):
    h = make("hexia", tmp_path, monkeypatch, connect=False)
    assert h.init() is False and board.moves == [] and board.registry == {}
    assert h.look("left") is False


def test_a_pinned_board_that_is_unplugged_leaves_the_head_off(board, tmp_path, monkeypatch):
    board.registry["hexia"] = {"serial_number": "GONE"}
    h = make("hexia", tmp_path, monkeypatch, connect=False)
    assert h.init() is False and board.resets == 0


def test_a_board_that_does_not_answer_is_not_used(board, tmp_path, monkeypatch):
    board.connected = False
    h = make("blue", tmp_path, monkeypatch, connect=False)
    assert h.init() is False and board.moves == []


def test_without_the_ohbot_library_the_head_is_a_quiet_no_op(board, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(head, "_OHBOT_LIB", False)
    h = make("blue", tmp_path, monkeypatch, connect=False)
    assert h.init() is False and h.init() is False
    assert capsys.readouterr().out.count("ohbot library not installed") == 1


def test_close_frees_the_port_and_reconnect_opens_it_again(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    h.close()
    assert board.closed and board.ser.closed and not h.is_available()
    assert h.reconnect() is True and board.resets == 3      # init, close, init


def test_a_board_moves_between_robots_rather_than_driving_two(board):
    head.assign_board("blue", "SN1", "COM7")
    reg = head.assign_board("Casper", "SN1", "COM7")
    assert set(reg) == {"pico"} and reg["pico"]["driver"] == "picoh"


# --- moving -------------------------------------------------------------------

def test_moves_are_clipped_and_reattach_the_servo_first(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    board.moves.clear()
    assert h.move_raw(HEADTURN, 14, speed=30)
    assert board.moves == [(HEADTURN, 10.0, 10.0)]
    assert board.attached_at_move[-1] is False     # the lib's flag was cleared
    assert h.current_pose()[HEADTURN] == 10.0
    assert h.move_raw(99, 5) is False


def test_looking_and_coming_back(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    assert h.look("left") and board.last(HEADTURN) == h.center(HEADTURN) + 3.0
    assert h.look("down") and board.last(HEADNOD) == h.center(HEADNOD) - 2.5
    assert h.look("ahead")
    assert board.last(HEADTURN) == h.center(HEADTURN) and board.last(HEADNOD) == h.center(HEADNOD)
    assert h.look("sideways") is False


def test_a_nod_ends_at_rest_and_is_capped_at_five(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    board.moves.clear()
    assert h.nod_yes(times=40)
    nods = [p for m, p, _ in board.moves if m == HEADNOD]
    assert len(nods) == 11 and nods[-1] == h.center(HEADNOD)


def test_expressions_are_relative_to_the_calibrated_centres(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    h.set_center(HEADNOD, 6.0)
    assert h.expression("happy")
    assert board.last(HEADNOD) == 7.0
    assert h.expression("wink") and board.last(LIDBLINK) == h.center(LIDBLINK)
    assert h.expression("furious") is False


def test_a_saved_pose_is_kept_absolute_and_cannot_take_a_builtin_name(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    h.move_raw(EYETURN, 2.0)
    assert h.save_expression("side-eye")
    assert h.save_expression("Happy") is False
    assert "side-eye" in h.list_expressions()["custom"]
    h.move_raw(EYETURN, 9.0)
    assert h.apply_expression("side-eye") and board.last(EYETURN) == 2.0
    assert h.delete_expression("side-eye") and h.apply_expression("side-eye") is False


def test_red_and_green_are_swapped_for_these_eyes(board, tmp_path, monkeypatch):
    """The LEDs take G,R,B: asking for red lit them green (2026-07-12)."""
    h = make("blue", tmp_path, monkeypatch)
    assert h.eye_color(10, 0, 3)
    assert board.colours[-1] == (0, 10, 3)
    h._calibration["eye_swap_rg"] = False
    h.eye_color(12, -1, 3)
    assert board.colours[-1] == (10, 0, 3)


def test_speaking_through_the_board(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    assert h.say("  hello  ") and board.said == [("hello", True)]
    assert h.say("   ") is False


# --- the mouth --------------------------------------------------------------------

def test_the_mouth_opens_by_each_lips_own_travel(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    h.set_lip_ranges(top=1.0, bottom=2.0)
    h._set_mouth(1.0)
    assert board.last(TOPLIP) == h.center(TOPLIP) + 1.0
    assert board.last(BOTTOMLIP) == h.center(BOTTOMLIP) + 2.0
    h.set_lip_invert(top=True)
    h._set_mouth(1.0)
    assert board.last(TOPLIP) == h.center(TOPLIP) - 1.0


def test_the_flap_never_presses_the_lips_into_their_end_stops(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    h.set_center(BOTTOMLIP, 9.0)
    h.set_lip_ranges(bottom=5.0)
    h._set_mouth(1.0)
    assert board.last(BOTTOMLIP) == 9.75


def test_jaw_only_leaves_the_top_lip_detached(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    assert h.set_lip_drive("jaw") and h.get_calibration()["lip_drive"] == "bottom"
    assert TOPLIP in board.detached
    board.moves.clear()
    h._set_mouth(1.0)
    assert {m for m, _, _ in board.moves} == {BOTTOMLIP}
    assert h.set_lip_drive("sideways") is False


def test_a_lip_sequence_plays_and_closes_the_mouth(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    monkeypatch.setattr(head.time, "sleep", _time.sleep)
    assert h.lip_play_sequence([(1.0, 0.01), (0.0, 0.01)])
    _time.sleep(0.15)        # frames done; the voice "runs long", so it flaps on
    h.lip_stop()
    assert not h.lip_is_active() and not h._lip_thread.is_alive()
    assert board.last(TOPLIP) == h.center(TOPLIP) and board.last(BOTTOMLIP) == h.center(BOTTOMLIP)
    assert h.lip_play_sequence([]) is False


def test_relaxing_the_lips_detaches_both(board, tmp_path, monkeypatch):
    h = make("blue", tmp_path, monkeypatch)
    assert h.lip_relax() and board.detached[-2:] == [TOPLIP, BOTTOMLIP]


# --- calibration on disk --------------------------------------------------------

def test_calibration_survives_a_restart_within_its_limits(board, tmp_path, monkeypatch):
    h = make("hexia", tmp_path, monkeypatch, connect=False)
    h.set_center(HEADTURN, 6.5)
    h.set_lip_ranges(top=10, bottom=0)
    h.set_lip_speed(0)
    h.set_idle_params(frequency=3, amplitude=20)
    h.set_hf_sensitivity(-4)
    h.set_lip_invert(bottom=True)
    h.auto_enable(False)
    assert h.set_center(42, 5) is False

    again = head.RobotHead("hexia", h._calib_path)
    again._load_calibration()
    cal = again.get_calibration()
    assert cal["centers"][HEADTURN] == 6.5
    assert (cal["lip_top_range"], cal["lip_bottom_range"], cal["lip_speed"]) == (5.0, 0.2, 1.0)
    assert (cal["idle_frequency"], cal["idle_amplitude"], cal["hf_sensitivity"]) == (3, 10, 0)
    assert cal["lip_invert_bottom"] is True and cal["auto_movement"] is False


def test_a_hand_edited_calibration_with_bad_values_still_loads(tmp_path):
    path = tmp_path / "blue_calibration.json"
    path.write_text(json.dumps({
        "centers": {"1": 99, "2": "not a number"}, "lip_drive": "jaw",
        "idle_frequency": "x", "custom_expressions": {"ok": {"2": 3}, "bad": [1, 2]}}),
        encoding="utf-8")
    h = head.RobotHead("blue", str(path))
    h._load_calibration()
    cal = h.get_calibration()
    assert cal["centers"][HEADTURN] == 10.0 and cal["centers"][EYETURN] == 5.0
    assert cal["lip_drive"] == "bottom" and cal["idle_frequency"] == 7
    assert cal["custom_expressions"] == {"ok": {EYETURN: 3.0}}


def test_the_idle_sliders_map_to_motion(tmp_path):
    h = head.RobotHead("blue", str(tmp_path / "c.json"))
    h._calibration["idle_amplitude"] = 0
    assert h._idle_amp_mult() == pytest.approx(0.3)
    h._calibration["idle_amplitude"] = 10
    assert h._idle_amp_mult() == pytest.approx(2.0)
    h._calibration["idle_frequency"] = 10
    lively = h._idle_interval_range()
    h._calibration["idle_frequency"] = 0
    quiet = h._idle_interval_range()
    assert lively[1] < quiet[0]
    h._lip_active = True
    assert h._idle_interval_range()[1] < quiet[1]


def test_stopping_mid_flap_always_leaves_the_mouth_closed(board, tmp_path, monkeypatch):
    """A flap frame under way when the voice ended used to land after the
    close and leave the mouth open."""
    h = make("blue", tmp_path, monkeypatch)
    monkeypatch.setattr(head.time, "sleep", _time.sleep)
    for pause in (0.0, 0.03, 0.07, 0.11):
        assert h.lip_start()
        _time.sleep(pause)
        h.lip_stop()
        assert board.last(TOPLIP) == h.center(TOPLIP), pause
        assert board.last(BOTTOMLIP) == h.center(BOTTOMLIP), pause


def _eventually(check, within=2.0):
    """Poll `check` for up to `within` seconds (time.sleep is a no-op here)."""
    end, pause = _time.monotonic() + within, threading.Event()
    while _time.monotonic() < end:
        if check():
            return True
        pause.wait(0.01)
    return bool(check())


def test_the_lips_are_switched_off_once_the_mouth_is_still(board, tmp_path, monkeypatch):
    """Blue's top lip rested on the mouth's centre stop, and its powered servo
    strained there for minutes after he stopped talking, shaking the whole
    head, through a restart, until the lips were detached (2026-12-15)."""
    monkeypatch.setattr(head, "_LIP_REST_RELAX_SEC", 0.05)
    h = make("blue", tmp_path, monkeypatch)            # startup parks the lips
    assert _eventually(lambda: board.detached[-2:] == [TOPLIP, BOTTOMLIP])
    assert not {HEADNOD, HEADTURN, EYETURN, LIDBLINK} & set(board.detached)

    board.detached.clear()
    h._lip_active = True                               # talking: keep them powered
    h._set_mouth(0.8)
    assert not _eventually(lambda: board.detached, within=0.3)
    h.lip_stop()                                       # the voice ended
    assert board.last(TOPLIP) == h.center(TOPLIP)
    assert _eventually(lambda: board.detached[-2:] == [TOPLIP, BOTTOMLIP])

    board.detached.clear()
    h._move_internal(HEADNOD, 6.0)                     # a nod leaves the lips alone
    assert not _eventually(lambda: board.detached, within=0.3)


def test_casper_keeps_holding_his_jaw(board, tmp_path, monkeypatch):
    """Nobody has checked whether Casper's jaw hangs open with its servo off."""
    monkeypatch.setattr(head, "_LIP_REST_RELAX_SEC", 0.05)
    h = head.PicohHead("pico", str(tmp_path / "pico_calibration.json"))
    h._ohbot, h._available = board, True
    assert h._move_internal(BOTTOMLIP, 5.0)
    assert not _eventually(lambda: board.detached, within=0.3)
