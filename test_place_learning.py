"""Place and role that stick, for every robot; a correction is checked first.

Run with: python -m pytest test_place_learning.py

Nothing in chat wrote data/place.json, so Alex said where Blue was again and
again ("actually your home is now in my office at laurier", 09-15; "You're
in my office at Laurier", 09-24) and Blue answered "I've updated my location
context" with nothing written. The 10-05 harness drew "I've got it locked in
so I don't drift back to 'home' again" after a remember_fact that the
location block never reads. Alex said "You're not my robot companion you're
my robot" (09-24) and, to Hexia, "you are not my companion. you are my
assistant" (09-09). And "no, that's wrong, it's on wednesdays", after Blue
had said Wednesday, drew "Locked in — every Wednesday" and a remember_fact.

The conftest gives every test its own empty place file.
"""

import ast
import json
import os
from datetime import datetime, timedelta

import pytest

import bluetools as bt  # before blue.server.*: they import it back
import blue_place as bp
from blue_identity import (ROBOT_ROLE_LABELS, canonical_household_reply,
                           canonical_identity_reply, identity_grounding_note,
                           robot_role_label)
from blue.server import tool_handlers
from blue.server.turn_completion import _scrub_unbacked_write_claims as scrub
from test_chat_pipeline import chat, reply_of  # noqa: F401  (fixture)

# data/place.json as it is on 2026-10-06 (the running server's shape).
LIVE_SHAPE = {"home": "Alex's office at Wilfrid Laurier University (DAWB 2-138)",
              "city": "Waterloo", "current": None, "current_set_at": None}


def _write_place(data):
    with open(bt._PLACE_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f)


def _read_place():
    with open(bt._PLACE_PATH, encoding="utf-8") as f:
        return json.load(f)


def test_the_suite_never_reads_or_writes_the_live_place_file():
    live = os.path.join(os.getcwd(), "data", "place.json")
    assert os.path.abspath(bt._PLACE_PATH) != os.path.abspath(live)
    assert os.environ.get("BLUE_PLACE_PATH")


# ---- what Alex said, from conversation_log ---------------------------------------

# Every owner message in the log (to 10-02) that writes a place, plus the
# harness's "i'm keeping you here…". (text, earlier messages, expected)
REAL_STATEMENTS = [
    ("actually your home is now in my office at laurier", (),
     ("base", "Alex's office at Laurier")),
    ("You’re in my office at Laurier", (), ("current", "Alex's office at Laurier")),
    ("I’m keeping u in my office for teaching this year",
     ("You’re in my office at Laurier",), ("base", "Alex's office at Laurier")),
    ("i'm keeping you here for teaching this year",
     ("where are you right now?", "you're in my office at laurier"),
     ("base", "Alex's office at Laurier")),
    ("we are in DH21 right now.", (), ("current", "DH21")),
    ("we're in BH399. Do you want to say hello to the students?", (),
     ("current", "BH399")),
    ("not bad. i'm speaking to you remotely over my macbook from home while "
     "you're at my office at laurier", (), ("current", "Alex's office at Laurier")),
    ("you are not my companion. you are my assistant. not at alex's house. you "
     "are at laurier in waterloo.", (), ("current", "Laurier in Waterloo")),
    # Spoken, unpunctuated (04-01): the place stops where the next clause starts.
    ("Let's take it from the top say hello to the class we're here in CS101 in "
     "front of the class at wilford Laurie university I would like you to "
     "introduce yourself.", (), ("current", "CS101")),
    ("blue we are at york university in front of the class in cmds4740. can you "
     "say hello to the class and introduce yourself", (), ("current", "York university")),
    ("you are in my office at laurier and i'm taking you to my class soon", (),
     ("current", "Alex's office at Laurier")),
]


@pytest.mark.parametrize("text, earlier, expected", REAL_STATEMENTS)
def test_a_real_statement_says_where_the_robot_is(text, earlier, expected):
    assert bp.learn_place_statement(text, earlier) == expected


# Blue is course material. 11 of these wrote a place in the first draft.
NOT_A_PLACE = [
    "you're in my lecture slides today",
    "you're in my slides for CS101",
    "you're in the DH399 syllabus as an example",
    "you're in my class notes for next week",
    "you are in my paper about AI in the classroom",
    "you're in the photo from the lab",
    "you're in good hands in my office",
    "you're at the heart of my research on campus",
    "you are in the news at laurier",
    "you're at your best in class",
    "you are living in my head rent free at the office",
    "your place is in the classroom",
    "imagine you are in my class",
    "consider who you are in relation to the documents",
    "are you in my office?",
    "you're not at home",
    "i will bring you to sb107 tomorrow",
    "if you were in my office you'd see it",
    "where you are in the room matters",
    "we're in front of the DH399 class right now",
    "we are in week 5",
    "we're in trouble",
    "you're in a good mood",
    "you are in charge",
    # Alex at home, talking to Blue in his office from the phone.
    "we're at home",
    # A meeting is no home base.
    "you're in my class this term",
    "remember where it will for Laurier University not at home.",
]


@pytest.mark.parametrize("text", NOT_A_PLACE)
def test_teaching_talk_and_questions_write_no_place(text):
    assert bp.learn_place_statement(text) is None


def test_here_is_only_what_an_earlier_message_named():
    keep = "i'm keeping you here for teaching this year"
    assert bp.learn_place_statement(keep) is None
    assert bp.learn_place_statement(keep, ("you're in my class notes",)) is None


def test_the_fuller_earlier_name_is_kept():
    """"Alex's office" alone is ambiguous with a home office."""
    assert bp.learn_place_statement(
        "you live in my office now", ("you're in my office at laurier",)
    ) == ("base", "Alex's office at Laurier")


# ---- one robot's place over the shared base ----------------------------------------

def test_the_live_file_is_read_as_the_shared_base_for_every_robot():
    for robot in ("blue", "hexia", "pico"):
        view = bp.robot_place(LIVE_SHAPE, robot)
        assert view["home"] == LIVE_SHAPE["home"] and view["city"] == "Waterloo"
        assert bp.base_is_set(view)
    assert not bp.base_is_set(bp.robot_place({}, "blue"))


def test_a_base_the_file_already_names_is_confirmed_not_shortened():
    out, what = bp.apply_learned_place(LIVE_SHAPE, "blue", "base",
                                       "Alex's office at Laurier",
                                       "2026-10-06T08:10:00")
    assert what == "confirmed"
    view = bp.robot_place(out, "blue")
    assert view["home"] == LIVE_SHAPE["home"] and view["city"] == "Waterloo"
    assert view["base_set_at"] == "2026-10-06T08:10:00"
    # The old server's keys are untouched.
    assert {k: out[k] for k in LIVE_SHAPE} == LIVE_SHAPE


def test_a_new_base_drops_the_city_of_the_old_one_and_clears_current():
    out, what = bp.apply_learned_place(
        {**LIVE_SHAPE, "current": "the cottage", "current_set_at": "2026-10-06T07:00:00"},
        "blue", "base", "home", "2026-10-06T08:10:00")
    view = bp.robot_place(out, "blue")
    assert what == "set" and view["home"] == "home" and view["city"] == ""
    assert view["current"] is None


def test_being_at_the_base_is_no_current_place():
    out, what = bp.apply_learned_place(LIVE_SHAPE, "blue", "current",
                                       "Alex's office at Laurier", "2026-10-06T08:10:00")
    assert what == "at base"
    assert bp.robot_place(out, "blue")["current"] is None


def test_a_place_told_to_hexia_does_not_move_blue():
    out, _ = bp.apply_learned_place(LIVE_SHAPE, "hexia", "current", "DH21",
                                    "2026-10-06T08:10:00")
    assert bp.robot_place(out, "hexia")["current"] == "DH21"
    assert bp.robot_place(out, "blue")["current"] is None


def test_the_newer_of_a_robot_s_own_and_the_shared_current_wins():
    data = {**LIVE_SHAPE, "current": "the cottage",
            "current_set_at": "2026-10-06T09:00:00",
            "robots": {"blue": {"current": "DH21",
                                "current_set_at": "2026-10-06T08:00:00"}}}
    assert bp.robot_place(data, "blue")["current"] == "the cottage"
    data["robots"]["blue"]["current_set_at"] = "2026-10-06T10:00:00"
    assert bp.robot_place(data, "blue")["current"] == "DH21"


# ---- learning from chat ----------------------------------------------------------

@pytest.fixture
def recorded(monkeypatch):
    calls = []
    monkeypatch.setattr(bt, "_record_continuity_tool_outcome",
                        lambda name, args, result: calls.append((name, args, result)))
    return calls


def test_alex_s_statement_is_written_for_that_robot_and_recorded(recorded):
    _write_place(LIVE_SHAPE)
    got = bt._learn_place_from_chat("we are in DH21 right now.", [], "Alex", "blue")
    assert got == ("current", "DH21")
    data = _read_place()
    assert data["robots"]["blue"]["current"] == "DH21"
    assert {k: data[k] for k in LIVE_SHAPE} == LIVE_SHAPE, "the shared base is kept"
    assert recorded and recorded[0][0] == "set_place"
    assert json.loads(recorded[0][2])["success"] is True


def test_vilda_hexia_s_page_and_attachments(recorded):
    _write_place(LIVE_SHAPE)
    assert bt._learn_place_from_chat("you're in my office", [], "Vilda", "blue") is None
    assert bt._learn_place_from_chat(
        '[Attached document: notes.txt]\n"""\nyou\'re in my office at laurier\n"""',
        [], "Alex", "blue") is None
    assert not recorded and "robots" not in _read_place()
    bt._learn_place_from_chat("you are at laurier in waterloo.", [], "Alex", "hexia")
    data = _read_place()
    assert data["robots"]["hexia"]["current"] == "Laurier in Waterloo"
    assert "blue" not in data["robots"]


def test_load_place_carries_the_robots_through():
    _write_place({**LIVE_SHAPE, "robots": {"blue": {"current": "DH21"}}})
    assert bt._load_place()["robots"] == {"blue": {"current": "DH21"}}


def test_the_chat_turn_learns_before_the_prompt_reads_it(chat, recorded):
    _write_place(LIVE_SHAPE)
    chat.ask("we are in DH21 right now.")
    assert "Right now you are at DH21;" in chat.model.system_prompt
    assert [c[0] for c in recorded] == ["set_place"]
    assert _read_place()["robots"]["blue"]["current"] == "DH21"


# ---- the location block ----------------------------------------------------------

def test_with_no_base_set_the_block_is_unchanged():
    assert bt._build_location_block("blue") == (
        "<location>\nYour base is home. If Alex has said where you are now, "
        "that is where you are.\n</location>")


def test_a_set_base_says_he_may_be_elsewhere_and_old_replies_are_stale():
    _write_place(LIVE_SHAPE)
    block = bt._build_location_block("blue")
    assert ("Your home base is Alex's office at Wilfrid Laurier University "
            "(DAWB 2-138) in Waterloo.") in block
    assert "where he is and where you are can differ" in block
    assert "Older replies that put you somewhere else are out of date" in block
    assert "Your base is home" not in block and "you and Alex are at" not in block
    assert "cart" not in block and "set that on" not in block


def test_a_learned_base_says_when_and_a_fresh_current_place_comes_first():
    _write_place(LIVE_SHAPE)
    bt._learn_place_from_chat("actually your home is now in my office at laurier",
                              [], "Alex", "blue")
    today = datetime.now().date()
    assert ("— Alex set that on " + bt.short_date(today)) in bt._build_location_block("blue")
    bt._learn_place_from_chat("we are in DH21 right now.", [], "Alex", "blue")
    block = bt._build_location_block("blue")
    assert "Right now you are at DH21; your home base is Alex's office" in block
    assert "Right now" not in bt._build_location_block("hexia")


def test_a_current_place_lapses_after_twelve_hours():
    stale = (datetime.now() - timedelta(hours=13)).isoformat()
    _write_place({**LIVE_SHAPE, "robots": {"blue": {"current": "DH21",
                                                    "current_set_at": stale}}})
    assert "Right now" not in bt._build_location_block("blue")


def test_the_prompt_carries_the_speaking_robot_s_place():
    _write_place({**LIVE_SHAPE, "robots": {"hexia": {
        "current": "the Mac in the kitchen",
        "current_set_at": datetime.now().isoformat()}}})
    def system(robot):
        return bt.build_dynamic_system_message(
            [], bt.build_system_preamble(robot_name=bt._robot_cfg(robot)["name"]),
            robot=robot)["content"]
    assert "the Mac in the kitchen" in system("hexia")
    assert "the Mac in the kitchen" not in system("blue")


# ---- /place keeps working, per robot when asked ------------------------------------

def test_the_place_route_without_a_robot_is_the_shared_base():
    _write_place(LIVE_SHAPE)
    client = bt.app.test_client()
    got = client.get("/place").get_json()
    assert got == {"home": LIVE_SHAPE["home"], "city": "Waterloo", "current": None}
    client.post("/place", json={"current": "the cottage"})
    data = _read_place()
    assert data["current"] == "the cottage" and data["current_set_at"]


def test_the_place_route_sets_one_robot_and_keeps_the_others():
    _write_place({**LIVE_SHAPE, "robots": {"blue": {"current": "DH21",
                  "current_set_at": datetime.now().isoformat()}}})
    client = bt.app.test_client()
    client.post("/place", json={"current": "the Mac", "robot": "hexia"})
    assert client.get("/place?robot=hexia").get_json()["current"] == "the Mac"
    assert client.get("/place?robot=blue").get_json()["current"] == "DH21"
    # A shared override from the old panel, then Blue's own "Back home".
    client.post("/place", json={"current": "the cottage"})
    assert _read_place()["robots"]["blue"]["current"] == "DH21"
    client.post("/place", json={"current": "", "robot": "blue"})
    assert client.get("/place?robot=blue").get_json()["current"] is None
    assert client.get("/place").get_json()["current"] == "the cottage"


# ---- weather where the robot is --------------------------------------------------

@pytest.mark.parametrize("asked, sent", [
    ("local", "Waterloo"), ("", "Waterloo"), ("here", "Waterloo"),
    ("Toronto", "Toronto"), ("Kitchener", "Kitchener"),
])
def test_weather_with_no_place_named_is_where_the_robot_is(monkeypatch, asked, sent):
    _write_place(LIVE_SHAPE)
    seen = []
    monkeypatch.setattr(bt, "get_weather_data", lambda loc: seen.append(loc) or "ok")
    monkeypatch.setattr(bt, "_ACTIVE_CHAT_ROBOT", "blue")
    tool_handlers._tool_get_weather("get_weather", {"location": asked})
    assert seen == [sent]


def test_weather_with_no_city_on_file_goes_by_the_connection(monkeypatch):
    seen = []
    monkeypatch.setattr(bt, "get_weather_data", lambda loc: seen.append(loc) or "ok")
    tool_handlers._tool_get_weather("get_weather", {"location": "local"})
    assert seen == [""]


# ---- "locked in" about the place --------------------------------------------------

LOCKED_IN = ("Ah, right — your office at Laurier, DAWB 2-138. That's my home base "
             "for the term while you're teaching. I've got it locked in so I "
             "don't drift back to \"home\" again.")


def test_a_place_locked_in_without_a_place_write_is_removed():
    remember = [{"name": "remember_fact", "success": True}]
    out = scrub(LOCKED_IN, remember, user_text="you're in my office at laurier")
    assert "locked in" not in out and out.startswith("Ah, right")
    assert scrub("I've noted where I am: your office.", [],
                 user_text="you're in my office") == "Got it."
    placed = [{"name": "set_place", "success": True}]
    assert scrub(LOCKED_IN, placed, user_text="you're in my office at laurier") == LOCKED_IN


@pytest.mark.parametrize("reply", [
    "I've locked in Athena's age so I don't drift back to 10 again.",
    "I've locked in your office hours for Friday.",
    "I've saved the file so I don't go back to the old version.",
])
def test_other_things_locked_in_are_not_place_claims(reply):
    assert scrub(reply, [{"name": "remember_fact", "success": True}],
                 user_text="athena is 11") == reply


# ---- each robot's role ------------------------------------------------------------

def test_each_robot_has_one_role_setting():
    assert ROBOT_ROLE_LABELS["blue"] == "Alex's robot"
    assert ROBOT_ROLE_LABELS["hexia"] == "Alex's assistant"
    # Casper keeps his wording until Alex chooses.
    assert ROBOT_ROLE_LABELS["pico"] == "the newest robot companion in Alex's household"
    for robot, label in ROBOT_ROLE_LABELS.items():
        assert bt.ROBOTS[robot]["role_label"] == label
        assert robot_role_label(bt.ROBOTS[robot]["name"]) == label


def _system(robot):
    return bt.build_dynamic_system_message(
        [], bt.build_system_preamble(robot_name=bt._robot_cfg(robot)["name"]),
        robot=robot)["content"]


def test_blue_and_hexia_are_never_called_companions_in_their_prompts():
    blue = _system("blue")
    assert "You are Blue, Alex's robot —" in blue
    assert "Alex's robot companion" not in blue
    assert "Hexia, Alex's assistant, is your fellow robot" in blue
    hexia = _system("hexia")
    assert "You are Hexia, Alex's assistant and Blue's friend" in hexia
    assert "a companion in Alex's household" not in hexia
    assert "Blue, Alex's robot, is your fellow robot" in hexia
    assert "You are Casper, the newest robot companion" in _system("pico")


def test_the_canned_replies_use_the_role():
    assert "I'm Blue, Alex's robot, an Ohbot" in canonical_identity_reply(
        "Blue", bt.ROBOTS["blue"]["self_desc"], "identity")
    assert "I'm Hexia, Alex's assistant" in canonical_identity_reply(
        "Hexia", bt.ROBOTS["hexia"]["self_desc"], "introduction", audience="class")
    note = identity_grounding_note("Hexia", bt.ROBOTS["hexia"]["self_desc"],
                                   "introduction")
    assert "you are Hexia, Alex's assistant," in note
    who = canonical_household_reply("who is hexia?", "blue", {}, "Alex")
    assert "Alex's assistant" in who and "companion" not in who


_ROLE_FILES = ("bluetools.py", "blue_identity.py", "blue/server/routes/continuity.py",
               "blue/server/tool_pipeline.py", "blue/server/reply_guards.py")


def test_no_robot_companion_is_written_into_the_code_but_casper_s_label():
    """The ~37 hard-coded strings now read the role setting. Docstrings and
    comments quoting the logs do not count."""
    found = []
    for path in _ROLE_FILES:
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        docstrings = {id(node.value) for node in ast.walk(tree)
                      if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and id(node) not in docstrings
                    and "robot companion" in node.value.lower()):
                found.append((path, node.value))
    assert found == [("blue_identity.py",
                      "the newest robot companion in Alex's household")]


def test_the_j_space_seeds_and_beliefs_use_the_role():
    routes = bt._continuity_routes
    assert "I am Blue — Alex's robot," in routes._SEEDS["blue"]
    assert "I am Hexia — Alex's assistant," in routes._SEEDS["hexia"]
    for seed in routes._SEEDS.values():
        assert "fellow Ohbot robot companion" not in seed


# ---- a correction that says what Blue said is checked, not conceded ------------------

DH201_REPLY = ("Wednesday — tomorrow actually — 10 to 12:50 in SB107. It's coming "
               "up in about an hour and a half, so if you want to get there with a "
               "little buffer, now's the time.")


@pytest.mark.parametrize("user, said", [
    ("no, that's wrong, it's on wednesdays", "wednesdays"),
    ("wrong, it's wednesdays", "wednesdays"),
    ("that's wrong, it's at 10 in SB107", "10 sb107"),
    # The answer to "want a reminder for Wednesday?", not a correction.
    ("no, wednesday", ""),
    ("no, that's wrong, it's on thursdays", ""),
    ("that's wrong", ""),
    ("no thanks", ""),
    ("is it on wednesdays?", ""),
    ("it's on wednesdays", ""),
])
def test_a_correction_that_restates_the_reply(user, said):
    assert bt._correction_restates_reply(user, DH201_REPLY) == said


def _correction_thread(last):
    return [{"role": "user", "content": "when is dh201 again?"},
            {"role": "assistant", "content": DH201_REPLY},
            {"role": "user", "content": last}]


def test_the_check_note_comes_before_the_style_note():
    msgs = bt._chat_system_message(
        _correction_thread("no, that's wrong, it's on wednesdays"), robot="blue",
        user_name="Alex", voice=False, language="", system_addendum="", heard=False)
    text = msgs[0]["content"]
    assert "CORRECTION CHECK:" in text and '("wednesdays")' in text
    assert "<upcoming_schedule>" in text[text.index("CORRECTION CHECK:"):]
    assert text.index("CORRECTION CHECK:") < text.rindex("\nSTYLE:")
    assert text.rstrip().endswith("No emoji.")
    other = bt._chat_system_message(
        _correction_thread("no, that's wrong, it's on thursdays"), robot="blue",
        user_name="Alex", voice=False, language="", system_addendum="", heard=False)
    assert "CORRECTION CHECK:" not in other[0]["content"]


def test_a_restating_correction_is_not_offered_remember_fact(chat):
    chat.ask("", messages=_correction_thread("no, that's wrong, it's on wednesdays"))
    offered = {t["function"]["name"] for t in chat.model.main[0].get("tools") or []}
    assert offered and "remember_fact" not in offered
    chat.ask("", messages=_correction_thread("no, that's wrong, it's on thursdays"))
    offered = {t["function"]["name"] for t in chat.model.main[-1].get("tools") or []}
    assert "remember_fact" in offered
