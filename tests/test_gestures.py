"""Head gestures: the library, reading a reply for cues, timing, the cap,
the player, Alex's store and Blue's proposals (blue/gestures.py and the
gesture player in blue/head.py).

A fake board stands in for the serial one and time.sleep is recorded, not
slept, so the timing is checked exactly and nothing moves a real head.
conftest gives every test its own empty gesture store.
"""

import json
import types

import pytest

from blue import gestures as G
from blue import head
from blue.head import (BOTTOMLIP, EYETILT, EYETURN, HEADNOD, HEADROLL,
                       HEADTURN, LIDBLINK, TOPLIP)


def plan(text, **kw):
    return G.plan_reply_gestures(text, G.library(), **kw)


def names(p):
    return [g["name"] for g in p]


# ---- the library and its limits -----------------------------------------------

def test_the_built_ins_pass_their_own_limits_unchanged():
    for g in G.BUILTIN_GESTURES:
        norm, notes = G.normalize_gesture(g)
        assert notes == [], (g["name"], notes)
        assert norm["frames"] == g["frames"]
    assert {g["name"]: g["cue"] for g in G.library()} == {
        "nod_yes": "agree", "shake_no": "disagree",
        "skeptical_tilt": "doubt", "curious_tilt": "question"}


def test_the_reply_nod_and_shake_are_the_old_motions_exactly():
    """Alex kept today's nod and shake: ±2 at speed 7 every 0.35 s, twice."""
    nod = G.find("nod_yes")
    assert [(f["t"], f["pose"]) for f in nod["frames"]] == [
        (0.0, {HEADNOD: -2.0}), (0.35, {HEADNOD: 2.0}),
        (0.7, {HEADNOD: -2.0}), (1.05, {HEADNOD: 2.0})]
    assert {f["speed"] for f in nod["frames"]} == {7.0} and nod["return_speed"] == 6.0


def test_no_gesture_may_touch_the_lips():
    g, notes = G.normalize_gesture({"name": "chatter", "frames": [
        {"t": 0, "pose": {"TopLip": 3, "BottomLip": 2, "jaw": 1, "HeadNod": 1}}]})
    assert g["frames"][0]["pose"] == {HEADNOD: 1.0}
    assert sum("lip-sync" in n for n in notes) == 3
    only_lips, notes = G.normalize_gesture({"name": "mouth", "frames": [{"t": 0, "pose": {"4": 2}}]})
    assert only_lips is None and "no frame moves an allowed motor" in notes[-1]
    assert all(m not in G.GESTURE_MOTORS for m in (TOPLIP, BOTTOMLIP))


def test_offsets_speeds_and_length_are_clipped_to_safe_limits():
    g, notes = G.normalize_gesture({
        "name": "Big Tilt!", "cue": "doubt", "duration": 12,
        "frames": [{"t": 0, "speed": 40, "pose": {"HeadRoll": 9, "HeadNod": -7, "LidBlink": -20}},
                   {"t": 9, "pose": {"HeadTurn": 1}}]})
    assert g["name"] == "big_tilt" and g["duration"] == G.MAX_DURATION
    pose = g["frames"][0]["pose"]
    assert pose == {HEADROLL: 2.5, HEADNOD: -3.0, LIDBLINK: -8.0}
    assert g["frames"][0]["speed"] == 10.0
    assert len(g["frames"]) == 1, "a frame past the end is dropped"
    assert any("clipped" in n for n in notes) and any("capped" in n for n in notes)


def test_motor_names_numbers_and_strings_all_mean_the_same_motor():
    g, _ = G.normalize_gesture({"name": "same", "frames": [
        {"t": 0, "pose": {"eye_tilt": 1, "2": 1.5, HEADTURN: -1, "head roll": 0.5}}]})
    assert g["frames"][0]["pose"] == {EYETILT: 1.0, EYETURN: 1.5, HEADTURN: -1.0, HEADROLL: 0.5}


def test_garbage_is_refused_with_a_reason_not_a_crash():
    assert G.normalize_gesture("tilt")[0] is None
    assert G.normalize_gesture({"name": "x", "frames": []})[0] is None       # name too short
    assert G.normalize_gesture({"name": "ok_name", "frames": []})[0] is None
    g, notes = G.normalize_gesture({"name": "odd", "cue": "joy",
                                    "frames": [{"t": "soon", "pose": {"Nose": 2, "HeadNod": "up"}},
                                               {"t": 0.2, "pose": {"HeadNod": 1}}]})
    assert g["cue"] == "none" and g["frames"][-1]["pose"] == {HEADNOD: 1.0}
    assert any("Nose" in n for n in notes) and any("not a number" in n for n in notes)


def test_casper_gets_a_turn_and_an_eye_glance_for_a_tilt():
    picoh = head.PicohHead.supported_motors
    frames = G.adapt_frames(G.find("curious_tilt"), picoh)
    assert HEADROLL not in frames[0]["pose"] and TOPLIP not in frames[0]["pose"]
    assert frames[0]["pose"][HEADTURN] == pytest.approx(-1.3 * 0.6)
    assert frames[0]["pose"][EYETURN] == pytest.approx(-1.3 * 0.8)
    # Already moving the eyes: the roll only adds the turn.
    skeptic = G.adapt_frames(G.find("skeptical_tilt"), picoh)
    assert skeptic[0]["pose"][EYETURN] == 0.8
    assert skeptic[0]["pose"][HEADTURN] == pytest.approx(1.6 * 0.6)
    # Blue keeps the roll.
    assert G.adapt_frames(G.find("curious_tilt"), head.RobotHead.supported_motors)[0]["pose"][HEADROLL] == -1.3


# ---- reading a reply for cues ----------------------------------------------------

@pytest.mark.parametrize("text", [
    "I'm not sure about that.",
    "I doubt the second study holds up.",
    "Honestly, I'm skeptical of the claim.",
    "That's debatable, at best.",
    "Hmm. It depends on the sample.",
    "I'm not convinced it scales.",
])
def test_doubt_is_heard(text):
    assert "doubt" in [c for c, _ in G.find_cues(G.speech_text(text))]


@pytest.mark.parametrize("text", [
    "There's no doubt it works.",
    "I don't doubt you for a second.",
    "Undoubtedly the best one.",
    "I'm not skeptical at all.",
    "Make sure you're sure about the dates.",
    "It's a very doubtless matter.",
    "The shmm sound is a typo.",
])
def test_doubt_is_not_heard_where_it_is_denied_or_inside_another_word(text):
    assert "doubt" not in [c for c, _ in G.find_cues(G.speech_text(text))]


def test_a_denial_reaches_back_only_inside_its_own_sentence():
    cues = G.find_cues(G.speech_text("I'm not skeptical. Supposedly it works."))
    assert [c for c, _ in cues] == ["doubt"]


def test_a_question_is_heard_at_its_last_word_and_a_one_word_one_is_surprise():
    speech = G.speech_text("That is odd. Did you see the second chart? Really?")
    cues = G.find_cues(speech)
    q = [pos for c, pos in cues if c == "question"]
    assert q == [speech.index("chart?")]
    assert "surprise" in [c for c, _ in cues]


def test_markup_and_links_are_not_read_as_words():
    speech = G.speech_text("**Hmm** — see [Lyon_2026.pdf] at https://x.org/a?b=c now 😀")
    assert speech == "Hmm — see at a link now"


# ---- timing ----------------------------------------------------------------------

def test_word_times_follow_the_lip_schedule_rhythm():
    starts = G.word_starts("Yes, I doubt it.")
    # "Yes," 3 letters → 0.18 + 0.22 pause; "I" → 0.14 + 0.06; "doubt" → 0.30 + 0.06
    assert [t for _, t in starts] == [0.0, 0.4, 0.6, 0.96]


def test_a_gesture_lands_a_moment_before_its_word():
    text = "The first study was careful and large. I doubt the second one."
    speech = G.speech_text(text)
    word_t = G.time_at(G.word_starts(speech), speech.index("I doubt"))
    [g] = plan(text)
    assert g["name"] == "skeptical_tilt" and g["at"] == pytest.approx(word_t - 0.2)
    assert g["at"] > 2.0


def test_the_agreeing_opener_nods_at_the_first_word():
    assert plan("Yes, exactly — that's how I see it.") == [
        {"name": "nod_yes", "at": 0.0, "cue": "agree"}]
    assert names(plan("No, I don't think that's right.")) == ["shake_no"]


# ---- the per-reply cap --------------------------------------------------------------

LONG = ("Yes, that's right. The first trial was large and careful, and it found the "
        "same effect twice over in two very different groups of patients. I doubt the "
        "second trial though, because it was small and it was never repeated by anyone "
        "else in the field, which matters a great deal here. Have you read the third "
        "one, the one from Toronto? And what did you make of its method?")


def test_a_reply_gets_at_most_the_cap_and_never_two_too_close():
    full = plan(LONG)
    assert names(full) == ["nod_yes", "skeptical_tilt", "curious_tilt"]
    assert all(b["at"] - a["at"] >= G.DEFAULT_MIN_GAP for a, b in zip(full, full[1:]))
    assert names(plan(LONG, max_per_reply=1)) == ["nod_yes"]
    assert plan(LONG, max_per_reply=0) == []
    wide = plan(LONG, min_gap=15)
    assert all(b["at"] - a["at"] >= 15 for a, b in zip(wide, wide[1:]))
    assert len(wide) < len(full)


def test_the_question_kept_is_the_last_one_asked():
    [q] = [g for g in plan(LONG) if g["cue"] == "question"]
    speech = G.speech_text(LONG)
    last = G.time_at(G.word_starts(speech), speech.index("method?")) - 0.2
    assert q["at"] == pytest.approx(last)


def test_the_cap_is_held_whatever_the_settings_say():
    assert len(plan(LONG, max_per_reply=99, min_gap=0)) <= G.MAX_PER_REPLY_LIMIT
    assert plan(LONG, max_per_reply="lots") == []


def test_a_switched_off_gesture_is_never_planned():
    G.save_gesture(dict(G.find("skeptical_tilt"), enabled=False))
    assert "skeptical_tilt" not in names(plan(LONG))
    assert "curious_tilt" in names(plan(LONG))


def test_a_reply_with_no_cue_plans_nothing():
    assert plan("The meeting is at three, in the usual room.") == []
    assert plan("") == []


def test_the_same_reply_always_gets_the_same_plan():
    assert plan(LONG) == plan(LONG)


def test_a_new_gesture_for_an_unused_cue_starts_playing_from_replies():
    assert plan("Wow, that's a lot of snow for October.") == []
    G.save_gesture({"name": "surprised_lift", "cue": "surprise",
                    "frames": [{"t": 0, "speed": 6, "pose": {"HeadNod": 1.5, "LidBlink": 2}}]})
    assert names(plan("Wow, that's a lot of snow for October.")) == ["surprised_lift"]


# ---- Alex's store and Blue's proposals ------------------------------------------------

def test_alex_can_edit_a_built_in_and_restore_it():
    G.save_gesture(dict(G.find("curious_tilt"), size=0.5, label="Gentle ask"))
    edited = G.find("curious_tilt")
    assert edited["size"] == 0.5 and edited["overridden"] and edited["builtin"]
    assert G.delete_gesture("curious_tilt") is True
    assert G.find("curious_tilt")["size"] == 1.0 and not G.find("curious_tilt")["overridden"]
    assert G.delete_gesture("curious_tilt") is False


def test_a_stored_gesture_that_breaks_the_rules_is_left_out():
    with open(G._STORE_PATH, "w", encoding="utf-8") as f:
        json.dump({"gestures": {"bad": {"name": "bad", "frames": [{"t": 0, "pose": {"4": 3}}]},
                                "skeptical_tilt": "not a gesture"}}, f)
    assert G.find("bad") is None
    assert G.find("skeptical_tilt")["overridden"] is False


def test_a_broken_store_file_falls_back_to_the_built_ins():
    with open(G._STORE_PATH, "w", encoding="utf-8") as f:
        f.write("{not json")
    assert len(G.library()) == len(G.BUILTIN_GESTURES)


def test_a_proposal_does_nothing_until_alex_approves_it():
    proposal, notes = G.propose_gesture(
        {"name": "thinking_glance", "cue": "thinking",
         "frames": [{"t": 0, "speed": 3, "pose": {"EyeTilt": 2, "EyeTurn": -1.5}}]},
        reason="Eyes drift up when I'm working something out.", by="blue")
    assert proposal["by"] == "blue" and notes == []
    assert G.find("thinking_glance") is None
    assert plan("Let me think about that for a second.") == []
    ok, saved, _ = G.decide_proposal(proposal["id"], approve=True)
    assert ok and saved["name"] == "thinking_glance"
    assert G.proposals() == []
    assert names(plan("Let me think about that for a second.")) == ["thinking_glance"]


def test_a_rejected_proposal_is_gone_and_changes_nothing():
    before = G.library()
    proposal, _ = G.propose_gesture({"name": "skeptical_tilt", "cue": "doubt",
                                     "frames": [{"t": 0, "pose": {"HeadRoll": -2}}]})
    assert proposal["replaces"] == "skeptical_tilt"
    assert G.library() == before, "a proposal must not override a gesture"
    ok, saved, _ = G.decide_proposal(proposal["id"], approve=False)
    assert ok and saved is None and G.proposals() == [] and G.library() == before
    assert G.decide_proposal(proposal["id"], approve=True)[0] is False


def test_proposals_are_capped_and_a_renamed_one_replaces_its_earlier_draft():
    for i in range(G.MAX_PROPOSALS + 3):
        G.propose_gesture({"name": f"idea_{i}", "frames": [{"t": 0, "pose": {"HeadNod": 1}}]})
    pending = [p["gesture"]["name"] for p in G.proposals()]
    assert len(pending) == G.MAX_PROPOSALS and pending[-1] == f"idea_{G.MAX_PROPOSALS + 2}"
    G.propose_gesture({"name": "idea_12", "frames": [{"t": 0, "pose": {"HeadNod": -1}}]})
    again = [p for p in G.proposals() if p["gesture"]["name"] == "idea_12"]
    assert len(again) == 1 and again[0]["gesture"]["frames"][0]["pose"] == {"0": -1.0}


# ---- the player on a fake board ----------------------------------------------------------

class FakeOhbot:
    connected = True

    def __init__(self, log):
        self.log = log
        self.isAttached = {m: True for m in range(8)}

    def move(self, motor, pos, speed):
        self.log.append(("move", motor, pos, speed))

    def detach(self, motor):
        self.log.append(("detach", motor))

    def reset(self):
        pass

    def eyeColour(self, r, g, b):
        pass


@pytest.fixture
def board(monkeypatch):
    log = []
    fake = FakeOhbot(log)
    monkeypatch.setattr(head, "_OHBOT_LIB", True)
    monkeypatch.setattr(head, "_load_registry", lambda: {"blue": {"serial_number": "SN1"}})
    monkeypatch.setattr(head, "_save_registry", lambda reg: None)
    monkeypatch.setattr(head, "_list_boards", lambda: [{"device": "COM7", "serial_number": "SN1"}])
    monkeypatch.setattr(head, "_load_private_ohbot", lambda tag, port: fake)
    monkeypatch.setattr(head.time, "sleep", lambda s: log.append(("sleep", round(s, 3))))
    return log


@pytest.fixture
def blue_head(board, tmp_path, monkeypatch):
    h = head.RobotHead("blue", str(tmp_path / "calibration.json"))
    monkeypatch.setattr(h, "_start_auto_thread", lambda: None)
    h.relax_lips_at_rest = False      # no lip-rest thread writing into the log
    assert h.init()
    board.clear()
    return h


def play(h, *args, **kw):
    result = h.play_gesture(*args, **kw)
    if result.get("played"):
        h._gesture_thread.join(timeout=2)
    return result


def test_a_gesture_plays_its_poses_on_time_then_returns_to_rest(blue_head, board):
    c = blue_head.center
    assert play(blue_head, "skeptical_tilt")["played"]
    board[:] = [(e[0], e[1], round(e[2], 2), e[3]) if e[0] == "move" else e for e in board]
    assert board == [
        ("move", HEADROLL, round(c(HEADROLL) + 1.6, 2), 3.0), ("move", HEADNOD, round(c(HEADNOD) - 0.4, 2), 3.0),
        ("move", LIDBLINK, round(c(LIDBLINK) - 2.5, 2), 3.0), ("move", EYETURN, round(c(EYETURN) + 0.8, 2), 3.0),
        ("sleep", 0.9),
        ("move", EYETURN, round(c(EYETURN) + 0.4, 2), 2.0),
        ("sleep", 1.0),                                   # held until the 1.9 s length
        ("move", HEADNOD, c(HEADNOD), 3.0), ("move", EYETURN, c(EYETURN), 3.0),
        ("move", LIDBLINK, c(LIDBLINK), 3.0), ("move", HEADROLL, c(HEADROLL), 3.0),
    ]
    assert blue_head._gesture_held == set()


def test_the_nod_keeps_its_old_rhythm(blue_head, board):
    play(blue_head, "nod_yes")
    assert [e for e in board if e[0] == "sleep"] == [("sleep", 0.35)] * 3 + [("sleep", 0.35)]
    assert [round(e[2], 2) for e in board if e[0] == "move"] == [3.0, 7.0, 3.0, 7.0, 5.0]


def test_size_scales_the_whole_gesture(blue_head, board):
    G.save_gesture(dict(G.find("curious_tilt"), size=0.5))
    play(blue_head, "curious_tilt")
    first_roll = next(e for e in board if e[0] == "move" and e[1] == HEADROLL)
    assert first_roll[2] == pytest.approx(blue_head.center(HEADROLL) - 0.65)


def test_a_gesture_never_moves_the_lips_even_inline(blue_head, board):
    play(blue_head, gesture={"name": "sneaky", "frames": [
        {"t": 0, "pose": {"TopLip": 3, "BottomLip": 3, "HeadNod": 1}}]})
    moved = {e[1] for e in board if e[0] == "move"}
    assert moved == {HEADNOD}


def test_reply_gestures_respect_the_gap_and_the_minute_cap(blue_head, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(head.time, "time", lambda: clock[0])
    assert play(blue_head, "nod_yes", reply=True)["played"]
    clock[0] += 2.0
    assert play(blue_head, "curious_tilt", reply=True)["reason"] == "too soon after the last gesture"
    # By hand (the Play button) ignores the cap.
    assert play(blue_head, "curious_tilt")["played"]
    played, reasons = 1, set()
    for _ in range(10):                 # all inside the first minute
        clock[0] += blue_head._calibration["gesture_min_gap"]
        r = play(blue_head, "nod_yes", reply=True)
        played += bool(r["played"])
        reasons.add(r["reason"])
    assert played == head._GESTURES_PER_MINUTE
    assert "the per-minute cap is reached" in reasons
    clock[0] += 61
    assert play(blue_head, "nod_yes", reply=True)["played"]


def test_turning_gestures_off_for_a_head_stops_reply_gestures_only(blue_head):
    blue_head.set_gesture_params(max_per_reply=0)
    assert blue_head.reply_gesture_plan(LONG) == []
    assert play(blue_head, "nod_yes", reply=True)["reason"] == "gestures are off for this head"
    assert play(blue_head, "nod_yes")["played"]


def test_a_switched_off_gesture_still_plays_by_hand(blue_head):
    G.save_gesture(dict(G.find("nod_yes"), enabled=False))
    assert play(blue_head, "nod_yes", reply=True)["played"] is False
    assert play(blue_head, "nod_yes")["played"] is True


def test_gesture_settings_persist_and_are_clipped(blue_head, tmp_path):
    blue_head.set_gesture_params(max_per_reply=9, min_gap=0.5)
    saved = json.loads((tmp_path / "calibration.json").read_text(encoding="utf-8"))
    assert saved["gesture_max_per_reply"] == G.MAX_PER_REPLY_LIMIT
    assert saved["gesture_min_gap"] == G.MIN_GAP_RANGE[0]
    again = head.RobotHead("blue", str(tmp_path / "calibration.json"))
    again._load_calibration()
    assert again.get_calibration()["gesture_min_gap"] == G.MIN_GAP_RANGE[0]


def test_unknown_or_unplugged_is_said_not_crashed(blue_head, tmp_path, monkeypatch):
    assert blue_head.play_gesture("moonwalk") == {"ok": False, "played": False,
                                                  "reason": "unknown gesture"}
    monkeypatch.setattr(head, "_load_private_ohbot", lambda tag, port: None)
    off = head.RobotHead("blue", str(tmp_path / "off.json"))
    monkeypatch.setattr(off, "_start_auto_thread", lambda: None)
    assert off.play_gesture("nod_yes")["reason"] == "head not connected"
    assert off.reply_gesture_plan("Yes, exactly.") == [
        {"name": "nod_yes", "at": 0.0, "cue": "agree"}], "the plan needs no board"


def test_a_new_gesture_takes_over_and_puts_back_what_the_old_one_moved(blue_head, board):
    blue_head._gesture_token += 1               # an earlier gesture, interrupted:
    blue_head._gesture_held.add(EYETILT)        # it had moved the eyes up
    play(blue_head, "nod_yes")
    returned = [e[1] for e in board[-2:]]
    assert EYETILT in returned and HEADNOD in returned


def test_the_idle_loop_leaves_a_held_motor_alone(blue_head, board, monkeypatch):
    monkeypatch.setattr(head.random, "uniform", lambda a, b: a)
    blue_head._gesture_held.add(HEADROLL)
    blue_head._nudge(HEADROLL, 0.5, 3, 0.1, 0.2)
    moves = [e for e in board if e[0] == "move"]
    assert len(moves) == 1, "the nudge went out but did not snap the gesture back"
    blue_head._gesture_held.clear()
    board.clear()
    blue_head._nudge(HEADROLL, 0.5, 3, 0.1, 0.2)
    assert [e for e in board if e[0] == "move"][-1][2] == blue_head.center(HEADROLL)


def test_the_idle_loop_waits_while_a_gesture_plays(blue_head, monkeypatch):
    calls = []
    monkeypatch.setattr(blue_head, "_do_idle_motion", lambda: calls.append(1))
    monkeypatch.setattr(blue_head, "_idle_interval_range", lambda: (0.0, 0.0))
    monkeypatch.setattr(head.random, "uniform", lambda a, b: 0.0)
    blue_head._gesture_until = head.time.time() + 60
    rounds = iter(range(3))

    def stop_after_three(s):
        if next(rounds, None) is None:
            blue_head._auto_stop = True

    monkeypatch.setattr(head.time, "sleep", stop_after_three)
    blue_head._lip_active = True               # even while talking
    blue_head._auto_loop()
    assert calls == []


def test_the_state_carries_the_library_fitted_to_the_head(board, tmp_path, monkeypatch):
    pico = head.PicohHead("pico", str(tmp_path / "pico.json"))
    lib = {g["name"]: g for g in pico._gestures_for_this_head()}
    roll = str(HEADROLL)
    assert all(roll not in fr["pose"] for g in lib.values() for fr in g["frames"])
    blue = head.RobotHead("blue", str(tmp_path / "b.json"))
    state = blue.get_calibration()
    assert state["gesture_max_per_reply"] == 3 and state["gesture_min_gap"] == 4.0
    assert roll in state["gestures"][2]["frames"][0]["pose"]


def test_reply_gestures_never_raises(monkeypatch):
    monkeypatch.setattr(head, "get_head", lambda name: types.SimpleNamespace(driver="stub"))
    assert head.reply_gestures("blue", "Yes!") == []
    monkeypatch.setattr(head, "get_head", lambda name: types.SimpleNamespace(
        reply_gesture_plan=lambda t: 1 / 0))
    assert head.reply_gestures("blue", "Yes!") == []


# ---- the routes --------------------------------------------------------------------------

@pytest.fixture
def routes(monkeypatch, blue_head):
    import importlib
    import logging
    import sys
    fake_bt = types.ModuleType("bluetools")
    fake_bt.log = logging.getLogger("gesture-route-test")
    fake_bt.ROBOTS = {"blue": {"name": "Blue", "model": "Ohbot"}}
    fake_bt._robot_id = lambda robot="blue": (robot or "blue").lower()
    fake_bt._robot_cfg = lambda robot="blue": fake_bt.ROBOTS["blue"]
    monkeypatch.setitem(sys.modules, "bluetools", fake_bt)
    sys.modules.pop("blue.server.routes.head", None)
    module = importlib.import_module("blue.server.routes.head")
    monkeypatch.setattr(module.blue_head, "get_head", lambda robot: blue_head)
    from flask import Flask
    app = Flask(__name__)
    module.register(app)
    yield app.test_client()
    sys.modules.pop("blue.server.routes.head", None)


def test_the_editor_reads_the_library_and_the_settings(routes):
    d = routes.get("/head/blue/gestures").get_json()
    assert [g["name"] for g in d["gestures"]] == list(G.BUILTIN_NAMES)
    assert d["settings"] == {"max_per_reply": 3, "min_gap": 4.0}
    assert "question" in d["cues"] and {m["name"] for m in d["motors"]} >= {"HeadRoll", "LidBlink"}
    assert all(m["id"] not in (TOPLIP, BOTTOMLIP) for m in d["motors"])
    assert routes.get("/head/gestures").status_code == 200


def test_play_save_config_and_delete_through_the_routes(routes, blue_head):
    r = routes.post("/head/blue/gesture", json={"name": "curious_tilt"}).get_json()
    assert r["played"] is True
    blue_head._gesture_thread.join(timeout=2)
    saved = routes.post("/head/blue/gesture-save", json={"gesture": {
        "name": "Slow Nod", "cue": "agree",
        "frames": [{"t": 0, "speed": 2, "pose": {"0": -4}}]}}).get_json()
    assert saved["saved"]["name"] == "slow_nod" and any("clipped" in n for n in saved["notes"])
    assert "slow_nod" in [g["name"] for g in saved["gestures"]]
    bad = routes.post("/head/blue/gesture-save", json={"gesture": {"name": "x"}})
    assert bad.status_code == 400 and bad.get_json()["ok"] is False
    cfg = routes.post("/head/blue/gesture-config", json={"max_per_reply": 1, "min_gap": 6}).get_json()
    assert cfg == {"ok": True, "max_per_reply": 1, "min_gap": 6.0}
    assert routes.post("/head/blue/gesture-config", json={"min_gap": "soon"}).status_code == 400
    gone = routes.post("/head/blue/gesture-delete", json={"name": "slow_nod"}).get_json()
    assert gone["ok"] and "slow_nod" not in [g["name"] for g in gone["gestures"]]


def test_a_reply_gesture_through_the_route_is_capped(routes, blue_head):
    first = routes.post("/head/blue/gesture", json={"name": "nod_yes", "reply": True}).get_json()
    blue_head._gesture_thread.join(timeout=2)
    second = routes.post("/head/blue/gesture", json={"name": "nod_yes", "reply": True}).get_json()
    assert first["played"] is True and second["played"] is False
    # Trying an inline gesture is never counted as a reply gesture.
    tried = routes.post("/head/blue/gesture", json={"reply": True, "gesture": {
        "name": "try_me", "frames": [{"t": 0, "pose": {"HeadNod": 1}}]}}).get_json()
    blue_head._gesture_thread.join(timeout=2)
    assert tried["played"] is True
    assert routes.post("/head/blue/gesture", json={"gesture": "nod"}).status_code == 400


def test_alex_approves_and_rejects_proposals_through_the_route(routes):
    p, _ = G.propose_gesture({"name": "lift", "cue": "surprise",
                              "frames": [{"t": 0, "pose": {"HeadNod": 1}}]}, reason="for wow")
    assert routes.get("/head/blue/gestures").get_json()["proposals"][0]["reason"] == "for wow"
    assert routes.post("/head/blue/gesture-proposal",
                       json={"id": p["id"], "decision": "maybe"}).status_code == 400
    ok = routes.post("/head/blue/gesture-proposal", json={"id": p["id"], "decision": "approve"})
    assert ok.status_code == 200 and ok.get_json()["saved"]["name"] == "lift"
    assert routes.post("/head/blue/gesture-proposal",
                       json={"id": p["id"], "decision": "reject"}).status_code == 400


# ---- Blue's proposal tool ----------------------------------------------------------------

def test_the_tool_stores_a_pending_proposal_and_nothing_else(monkeypatch):
    import bluetools as bt
    from blue.server import tool_handlers
    monkeypatch.setattr(bt, "_active_chat_robot", lambda: "hexia")
    before = G.library()
    out = json.loads(tool_handlers.HANDLERS["propose_head_gesture"]("propose_head_gesture", {
        "name": "giggle", "label": "Giggle", "cue": "none", "reason": "for jokes",
        "frames": [{"t": 0, "speed": 8, "pose": {"HeadRoll": 6, "TopLip": 2}},
                   {"t": 0.2, "speed": 8, "pose": {"HeadRoll": -1}}]}))
    assert out["success"] is True and out["status"] == "pending Alex's approval"
    assert any("clipped" in n for n in out["adjusted"]) and any("lip-sync" in n for n in out["adjusted"])
    [p] = G.proposals()
    assert p["by"] == "hexia" and p["reason"] == "for jokes"
    assert G.library() == before
    refused = json.loads(tool_handlers.HANDLERS["propose_head_gesture"](
        "propose_head_gesture", {"name": "z", "frames": []}))
    assert refused["success"] is False and len(G.proposals()) == 1


def test_the_tool_is_wired_and_kept_from_kids_and_email():
    import bluetools as bt
    from blue.server import mail, tool_handlers
    from blue.server.tool_schemas import RAW_TOOLS
    schema = next(t["function"] for t in RAW_TOOLS if t["function"]["name"] == "propose_head_gesture")
    assert set(schema["parameters"]["properties"]["cue"]["enum"]) == set(G.CUES)
    assert "propose_head_gesture" in tool_handlers.HANDLERS
    assert "propose_head_gesture" in bt._KID_BLOCKED_TOOLS
    assert "propose_head_gesture" in mail._EMAIL_OWNER_EXCLUDE
    assert "propose_head_gesture" not in {t["function"]["name"] for t in mail._email_owner_tools()}


@pytest.mark.parametrize("text", [
    "Propose a gesture for when you laugh",
    "Blue, design yourself a new head gesture.",
    "can you come up with a gesture for surprise?",
    "I'd like a new gesture for thinking",
    "you could invent a little head gesture for jokes",
])
def test_the_selector_offers_the_tool_when_asked(text):
    from blue.tool_selector.selector import ImprovedToolSelector
    result = ImprovedToolSelector().select_tool(text)
    assert result.primary_tool and result.primary_tool.tool_name == "propose_head_gesture"


@pytest.mark.parametrize("text", [
    "What a nice gesture",
    "thanks for the gesture",
    "do you have gestures?",
    "what gestures can you do?",
    "don't make up any gestures",
    "People make gestures when they talk",
    "can you make a gesture for her birthday?",
])
def test_the_detector_stays_quiet_otherwise(text):
    from blue.tool_selector.detectors.gestures import asks_for_gesture
    assert not asks_for_gesture(text)


# ---- the pages play the plan ------------------------------------------------------------

def test_the_pages_schedule_the_plan_and_no_longer_fire_the_old_single_gesture():
    import pathlib
    js = pathlib.Path(head.__file__).parent / "server" / "static" / "js"
    chat = (js / "chat.js").read_text(encoding="utf-8")
    assert "queueReplyGestures(" in chat and "head_gestures" in chat
    assert "data.head_gesture)" not in chat
    assert "startGesturePlan(" in chat and "cancelGesturePlan(" in chat
    for page in ("duet.js", "banter.js"):
        src = (js / page).read_text(encoding="utf-8")
        assert "head_gestures" in src and ".head_gesture)" not in src
        assert "stopGestures(1500)" in src
    from blue.server.pages.head import HEAD_HTML, OHBOT_HEADS_JS
    assert 'id="gestureCard"' in HEAD_HTML
    assert "function localHeadGesture(" in OHBOT_HEADS_JS
