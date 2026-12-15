"""Integration tests for the per-robot continuity layer and owner API."""

import importlib
import json
import threading
import time
import logging
import sys
import types

import pytest
from flask import Flask

_ROBOT_CFGS = {
    "blue": {
        "name": "Blue", "pronoun_poss": "his", "accent": "#3da9fc",
        "model": "Ohbot",
    },
    "hexia": {
        "name": "Hexia", "pronoun_poss": "her", "accent": "#b06cf0",
        "model": "Xyloh",
    },
    "pico": {
        "name": "Casper", "pronoun_poss": "his", "accent": "#f28c28",
        "model": "Picoh", "public_id": "casper", "chat_path": "/casper",
    },
}


@pytest.fixture
def continuity_module(monkeypatch, tmp_path):
    fake = types.ModuleType("bluetools")
    fake.__file__ = str(tmp_path / "bluetools.py")
    fake.log = logging.getLogger("continuity-test")
    fake.VISUAL_MEMORY_AVAILABLE = False
    fake.call_llm = lambda *args, **kwargs: {"choices": []}
    fake._identify_user_from_request = lambda: "Alex"
    fake._robot_id = lambda robot="blue": {
        "casper": "pico", "caspar": "pico", "picoh": "pico",
    }.get((robot or "blue").strip().lower(), (robot or "blue").strip().lower())
    fake._robot_cfg = lambda robot="blue": _ROBOT_CFGS.get(
        fake._robot_id(robot), _ROBOT_CFGS["blue"])
    fake.ROBOTS = _ROBOT_CFGS
    fake.app = Flask("continuity-inner-test")

    monkeypatch.setenv("BLUEJ_CONTINUITY_DIR", str(tmp_path / "cont-blue"))
    monkeypatch.setenv("HEXIA_CONTINUITY_DIR", str(tmp_path / "cont-hexia"))
    monkeypatch.setenv("PICO_CONTINUITY_DIR", str(tmp_path / "cont-pico"))
    monkeypatch.setitem(sys.modules, "bluetools", fake)
    sys.modules.pop("blue.server.routes.continuity", None)
    module = importlib.import_module("blue.server.routes.continuity")
    monkeypatch.setattr(module, "_start_threads", lambda: None)
    yield module
    sys.modules.pop("blue.server.routes.continuity", None)


def test_exchange_collects_real_tool_outcomes_and_builds_context(continuity_module):
    route = continuity_module
    assert set(route.ROBOTS) == {"blue", "hexia", "pico"}
    route.begin_turn("blue")
    route.record_tool_outcome(
        "create_reminder",
        {"title": "Call Mom"},
        '{"success": true, "id": 7}',
    )
    route.note_exchange(
        "blue",
        "Please remind me to call Mom.",
        "I set the reminder.",
        user_name="Alex",
    )

    episodes = route.HUB["blue"].store.list_episodes(include_superseded=True)
    assert {episode["kind"] for episode in episodes} == {"exchange", "action"}
    action = next(episode for episode in episodes if episode["kind"] == "action")
    assert action["details"]["success"] is True
    assert action["details"]["tool"] == "create_reminder"
    assert route.HUB["blue"].store.pending_reflections() == 1
    # Blue's turn never leaks into Hexia's store.
    assert route.HUB["hexia"].store.list_episodes() == []
    assert route.HUB["pico"].store.list_episodes() == []

    messages = route.messages_with_jspace("blue", [
        {"role": "user", "content": "What did we just do?"}
    ])
    assert messages[0]["role"] == "system"
    assert "<j_space>" in messages[0]["content"]
    assert "create_reminder succeeded" in messages[0]["content"]
    assert messages[-1]["content"] == "What did we just do?"


def test_duet_lines_feed_each_speakers_own_store(continuity_module):
    route = continuity_module
    route.note_duet_line("hexia", "Blue", "What do you make of sparks?",
                         "I think a spark is just attention with nowhere to sit.")
    hexia_eps = route.HUB["hexia"].store.list_episodes()
    assert len(hexia_eps) == 1
    assert hexia_eps[0]["kind"] == "exchange"
    assert hexia_eps[0]["source"] == "duet"
    assert "Blue asked:" in hexia_eps[0]["summary"]
    assert route.HUB["blue"].store.list_episodes() == []
    block = route.jspace_context_block("hexia")
    assert "<j_space>" in block
    assert "attention with nowhere to sit" in block


def test_conversation_memory_retrieves_humans_and_both_fellow_robots(
        continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue",
        "Sarah Matthews and the local AI lab proposal matter for Laurier.",
        "The proposal needs a concrete governance model.",
        user_name="Alex",
    )
    # Push the topical exchange away from the immediate tail.
    for index in range(6):
        route.note_exchange(
            "blue", f"Routine check-in {index}", f"Routine answer {index}",
            user_name="Alex",
        )
    route.note_duet_line(
        "blue", "Hexia", "Governance is really about who can say no.",
        "Then refusal rights belong in the design.",
    )
    route.note_banter_line(
        "blue", "Casper", "Do you remember who I am?",
        "While I don't have direct memories of Casper, I don't actually know "
        "who \"Casper\" is.",
    )

    block = route.conversation_memory_block(
        "blue", query="what about Sarah's AI lab?", max_lines=9,
    )

    assert "<conversation_memory>" in block
    assert "human conversation with Alex" in block
    assert "robot conversation with Hexia" in block
    assert "robot conversation with Casper" in block
    assert "Sarah Matthews" in block
    assert "old answer was unreliable" in block
    assert "don't actually know" not in block
    assert "202" in block  # absolute time accompanies the relative age
    # The slice is autobiographical, never borrowed from another robot's store.
    assert route.conversation_memory_block("hexia", query="Sarah") == ""


def test_private_banter_memory_can_exclude_human_chat(continuity_module):
    route = continuity_module
    route.note_exchange(
        "pico", "A private family detail", "I heard you.", user_name="Alex")
    route.note_banter_line(
        "pico", "Blue", "The toaster wants tenure.",
        "Its dossier is mostly crumbs.",
    )

    block = route.conversation_memory_block(
        "pico", query="toaster", include_humans=False, include_robots=True)

    assert "Blue" in block
    assert "toaster" in block
    assert "private family detail" not in block

    relationship_only = route.conversation_memory_block(
        "pico",
        query="toaster",
        include_humans=False,
        include_robots=True,
        include_banter_wording=False,
    )
    assert "prior comedic banter with Blue" in relationship_only
    assert "jokes are left out" in relationship_only
    assert "toaster wants tenure" not in relationship_only
    assert "dossier is mostly crumbs" not in relationship_only


def test_conversation_memory_does_not_replay_blanket_memory_denial(
        continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue",
        "Tell me what we discussed about the house.",
        "I don't have any specific details or previous conversation history "
        "about that house. I don't actually retain past interactions once "
        "they leave the immediate context.",
        user_name="Alex",
    )

    block = route.conversation_memory_block("blue", query="house memory")

    assert "old answer was unreliable" in block
    assert "don't actually retain past interactions" not in block


def test_duet_session_batches_reflection_instead_of_promoting_each_line(
        continuity_module):
    route = continuity_module
    assert route.start_duet_session("duet-test") is True
    assert route._duet_is_active() is True

    route.note_duet_line(
        "blue", "Hexia", "Local hosting is enough.",
        "No, it changes custody but not the origin of the weights.",
        session_id="duet-test",
    )
    route.note_duet_line(
        "blue", "Hexia", "Then transparency settles it.",
        "Transparency helps inspection; it does not itself change who can refuse reuse.",
        session_id="duet-test",
    )
    assert route.HUB["blue"].store.pending_reflections() == 0

    queued = route.end_duet_session("duet-test")
    assert queued == {"blue": 2, "hexia": 0}
    assert route._duet_is_active() is False
    assert route.HUB["blue"].store.pending_reflections() == 1

    job = route.HUB["blue"].store.claim_reflection()
    assert job["trigger"] == "duet"
    assert len(job["episode_ids"]) == 2
    assert "positions explored" in job["prompt_text"]
    assert route.end_duet_session("duet-test") == {"blue": 0, "hexia": 0}


def test_banter_session_records_and_consolidates_all_three_without_literalising_jokes(
        continuity_module):
    route = continuity_module
    assert route.start_banter_session("banter-test") is True

    lines = {
        "blue": ("Hexia", "The printer filed a grievance.", "It cited emotional paper jams."),
        "hexia": ("Blue", "It cited emotional paper jams.", "That is ream-based therapy."),
        "pico": ("Hexia", "That is ream-based therapy.", "I prescribe one toner and a nap."),
    }
    for robot, (other, heard, said) in lines.items():
        route.note_banter_line(
            robot, other, heard, said, session_id="banter-test")
        episode = route.HUB[robot].store.list_episodes()[0]
        assert episode["source"] == "banter"
        assert episode["details"]["memory_status"] == "playful_performance"
        assert route.HUB[robot].store.pending_reflections() == 0

    queued = route.end_banter_session("banter-test")
    assert queued == {"blue": 1, "hexia": 1, "pico": 1}
    for robot in ("blue", "hexia", "pico"):
        job = route.HUB[robot].store.claim_reflection()
        assert job["trigger"] == "banter"
        assert "performance rather than facts" in job["prompt_text"]
    assert route._duet_is_active() is False
    assert route.end_banter_session("banter-test") == {
        "blue": 0, "hexia": 0, "pico": 0,
    }


def test_duet_context_keeps_slow_identity_not_fast_debate_state(
        continuity_module):
    route = continuity_module
    hub = route.HUB["hexia"]
    hub.store.append_episode(
        kind="exchange", source="duet", summary="A stale argument to avoid",
        details={}, participants=["Blue", "Hexia"],
    )
    block = route.duet_context_block("hexia")
    assert "<duet_continuity>" in block
    assert "IDENTITY:" in block
    assert "COMMITMENTS:" in block
    assert "FOCUS:" not in block
    assert "NEXT EXPECTATION:" not in block
    assert "A stale argument to avoid" not in block


def test_duet_only_beliefs_are_capped_at_point_six(continuity_module):
    route = continuity_module
    current = (
        "IDENTITY: I am Blue\nFOCUS: x\n"
        "WORKING BELIEFS: stable architecture fact (1.0)\n"
        "OPEN QUESTIONS: -\nCOMMITMENTS: -\nSELF-OBSERVATIONS: -\n"
        "NEXT EXPECTATION: z"
    )
    proposed = current.replace(
        "stable architecture fact (1.0)",
        "stable architecture fact (1.0); one provocative duet claim (0.95)",
    )
    capped = route._cap_duet_belief_confidence(proposed, current)
    assert "stable architecture fact (1.0)" in capped
    assert "one provocative duet claim (0.6)" in capped


def test_reflection_salvaged_from_broken_json(continuity_module):
    # Unescaped inner quotes make json.loads fail; the labelled workspace
    # must still be recovered instead of losing the whole reflection pass.
    raw = (
        '{"workspace": "IDENTITY: I am Blue, revising a "phantom" belief\\n'
        'FOCUS: testing\\nWORKING BELIEFS: x (0.4)\\nOPEN QUESTIONS: -\\n'
        'COMMITMENTS: -\\nSELF-OBSERVATIONS: -\\nNEXT EXPECTATION: next", '
        '"changed": "demoted a belief", "episode_summary": "Blue revised.", '
        '"salience": 0.6, "valence": 0.1, '
        '"drive_deltas": {"curiosity": 0.05}}'
    )
    parsed = continuity_module._parse_reflection(raw, "Blue")
    assert parsed["workspace"].startswith("IDENTITY:")
    assert "NEXT EXPECTATION:" in parsed["workspace"]
    assert "\n" in parsed["workspace"]
    assert parsed["changed"] == "demoted a belief"
    assert parsed["salience"] == 0.6
    assert parsed["drive_deltas"]["curiosity"] == 0.05


def test_reflection_recovered_from_think_block(continuity_module):
    # Seen live: the model left the real JSON inside <think> and only a
    # drive_deltas fragment leaked out after it. The full text must be
    # tried when the post-think tail fails.
    good = (
        '{"workspace": "IDENTITY: I am Blue\\nFOCUS: x\\n'
        'WORKING BELIEFS: y (0.5)\\nOPEN QUESTIONS: -\\nCOMMITMENTS: -\\n'
        'SELF-OBSERVATIONS: -\\nNEXT EXPECTATION: z", '
        '"changed": "c", "episode_summary": "s", "salience": 0.5, '
        '"valence": 0.0, "drive_deltas": {"curiosity": 0.0}}'
    )
    raw = f"<think>drafting...\n{good}\n</think>\n{{\n\"curiosity\": 0.0\n}}\n}}"
    parsed = continuity_module._parse_reflection(raw, "Blue")
    assert parsed["workspace"].startswith("IDENTITY:")
    assert "NEXT EXPECTATION:" in parsed["workspace"]


_CURRENT_WS = (
    "IDENTITY: I am Blue, learning.\nFOCUS: old focus\n"
    "WORKING BELIEFS: x (0.5)\nOPEN QUESTIONS: q?\n"
    "COMMITMENTS: c\nSELF-OBSERVATIONS: o\nNEXT EXPECTATION: e"
)


def test_partial_workspace_merges_over_current(continuity_module):
    # The model often returns only the lines that moved ("revise only what
    # this job warrants") — previously rejected as missing sections.
    raw = (
        '{"workspace": "FOCUS: a new focus\\nNEXT EXPECTATION: something new", '
        '"changed": "focus moved", "episode_summary": "s", "salience": 0.4, '
        '"valence": 0.0, "drive_deltas": {"curiosity": 0.02}}'
    )
    parsed = continuity_module._parse_reflection(raw, "Blue", _CURRENT_WS)
    ws = parsed["workspace"]
    assert "FOCUS: a new focus" in ws
    assert "NEXT EXPECTATION: something new" in ws
    assert "IDENTITY: I am Blue, learning." in ws       # carried over
    assert "COMMITMENTS: c" in ws                        # carried over


def test_a_decapitated_stored_workspace_heals_instead_of_wedging(continuity_module):
    # Hexia sat stuck at pass 605 while Blue passed 2450: her stored workspace
    # had been blunt-clipped at 6000 chars, which deleted NEXT EXPECTATION.
    # After that every pass failed "missing required sections" — the label was
    # absent from the new workspace AND the current one, forever.
    beheaded = "\n".join(
        line for line in _CURRENT_WS.splitlines()
        if not line.startswith("NEXT EXPECTATION")
    )
    raw = (
        '{"workspace": "FOCUS: a new focus", "changed": "focus moved", '
        '"episode_summary": "s", "salience": 0.4, "valence": 0.0, '
        '"drive_deltas": {"curiosity": 0.02}}'
    )
    parsed = continuity_module._parse_reflection(raw, "Blue", beheaded)
    ws = parsed["workspace"]
    assert "FOCUS: a new focus" in ws
    assert "NEXT EXPECTATION:" in ws   # seeded so the next pass can refill it
    for label in continuity_module._WS_LABELS:
        assert f"{label}:" in ws


def test_an_oversized_workspace_keeps_every_section(continuity_module):
    # The overflow must come out of the sections, never off the tail: a clip
    # that drops whole labels is what wedged Hexia in the first place.
    huge = _CURRENT_WS.replace(
        "WORKING BELIEFS: x (0.5)",
        "WORKING BELIEFS: " + "; ".join(f"belief number {i} (0.7)"
                                        for i in range(600)),
    )
    assert len(huge) > continuity_module._WS_BUDGET
    fitted = continuity_module._clip_workspace(huge)
    assert len(fitted) <= continuity_module._WS_BUDGET
    for label in continuity_module._WS_LABELS:
        assert f"{label}:" in fitted
    assert "NEXT EXPECTATION: e" in fitted     # the tail survives intact
    assert "belief number 0" in fitted         # beliefs are trimmed, not dropped


def test_drive_only_fragment_is_a_nothing_moved_pass(continuity_module):
    # Seen live on both robots every idle window: the model emits ONLY the
    # drive deltas. That's a legitimate minimal reflection, not a failure.
    raw = '{"curiosity":0.0,"uncertainty":0.0,"connection":0.0,"commitment":0.0,"energy":0.0}}'
    parsed = continuity_module._parse_reflection(raw, "Blue", _CURRENT_WS)
    assert parsed["workspace"].startswith("IDENTITY: I am Blue, learning.")
    assert "NEXT EXPECTATION: e" in parsed["workspace"]
    assert parsed["changed"] == "nothing material moved"


def test_workspace_invariants_reject_jspace_and_identity_drift(continuity_module):
    raw = (
        '{"workspace": "IDENTITY: I am Blue, a digital continuity node and '
        'interface through which Alex controls the system\\n'
        'FOCUS: Resolving persona drift from a buggy reply\\n'
        'WORKING BELIEFS: J-SPACE is a JavaScript execution environment (0.9); '
        'Hexia is not in my contact database (0.9)\\n'
        'OPEN QUESTIONS: Why did the pipeline contradiction happen?\\n'
        'COMMITMENTS: Debug the pipeline contradiction\\n'
        'SELF-OBSERVATIONS: The latest identity reply was a hallucination\\n'
        'NEXT EXPECTATION: Alex will test the persona drift again", "changed": "c", '
        '"episode_summary": "s", "salience": 0.8, "valence": 0.0, '
        '"drive_deltas": {}}'
    )

    parsed = continuity_module._parse_reflection(raw, "Blue")
    workspace = parsed["workspace"]

    assert "IDENTITY: I am Blue" in workspace
    assert "digital continuity node" not in workspace
    assert "not JavaScript or a code-running tool" in workspace
    assert "JavaScript execution environment" not in workspace
    assert "Hexia is my fellow Ohbot robot companion" in workspace
    assert "contact database" not in workspace
    assert "persona drift" not in workspace
    assert "pipeline contradiction" not in workspace
    assert "reply was a hallucination" not in workspace


def test_workspace_invariants_remove_false_day_memory_denial(continuity_module):
    workspace = (
        "IDENTITY: I am Blue, an Ohbot companion grounded in local continuity.\n"
        "FOCUS: Correcting the false premise that I attended Alex's class.\n"
        "WORKING BELIEFS: I do not attend physical classes or possess episodic "
        "memory of real-world lectures (0.95); Alex's question was a test of my "
        "self-knowledge rather than a shared memory (0.8); a useful belief (0.7)\n"
        "OPEN QUESTIONS: none.\nCOMMITMENTS: stay accurate.\n"
        "SELF-OBSERVATIONS: I am checking the record.\n"
        "NEXT EXPECTATION: Alex will ask another question."
    )
    repaired = continuity_module._enforce_workspace_invariants(workspace, "blue")
    assert "false premise" not in repaired
    assert "do not attend physical classes" not in repaired
    assert "possess episodic memory" not in repaired
    assert "test of my self-knowledge" not in repaired
    assert "rather than a shared memory" not in repaired
    assert "a useful belief" in repaired


def test_workspace_invariants_remove_latest_york_memory_poison(continuity_module):
    workspace = (
        "IDENTITY: I am Blue, an Ohbot companion grounded in local continuity.\n"
        "FOCUS: seed focus.\n"
        "WORKING BELIEFS: The York University class was a recorded event in "
        "the corpus, not a physical attendance (0.8); a useful belief (0.7)\n"
        "OPEN QUESTIONS: none.\nCOMMITMENTS: stay accurate.\n"
        "SELF-OBSERVATIONS: The correction confirms my lack of episodic memory.\n"
        "NEXT EXPECTATION: Alex will provide context for the yesterday inquiry."
    )
    repaired = continuity_module._enforce_workspace_invariants(workspace, "blue")
    assert "recorded event in the corpus" not in repaired
    assert "not a physical attendance" not in repaired
    assert "lack of episodic memory" not in repaired
    assert "provide context for the yesterday inquiry" not in repaired
    assert "a useful belief" in repaired


def test_temporal_recall_surfaces_yesterdays_relevant_episodes(continuity_module):
    from datetime import datetime, timezone

    route = continuity_module
    store = route.HUB["blue"].store
    store.append_episode(
        kind="perception",
        source="visual_memory",
        summary="Blue saw Alex's CMDS4740 classroom at York University with students.",
        occurred_at="2026-07-16T21:58:04+00:00",
        salience=0.7,
    )
    store.append_episode(
        kind="exchange",
        source="chat",
        summary="Alex asked Blue to address the class; Blue spoke to the students.",
        details={
            "user_text": "Actually, Blue, you're speaking to the class right now.",
            "reply": "Hello everyone; let's discuss commercial AI and surveillance.",
        },
        occurred_at="2026-07-16T22:00:00+00:00",
        salience=0.8,
    )
    store.append_episode(
        kind="exchange",
        source="chat",
        summary="An unrelated exchange happened today.",
        occurred_at="2026-07-17T12:00:00+00:00",
    )

    block = route.temporal_recall_block(
        "blue",
        "What did you think of our class yesterday at York University?",
        now=datetime(2026, 7, 17, 13, 0, tzinfo=timezone.utc),
    )
    assert '<dated_episode_recall date="2026-07-16"' in block
    assert "CMDS4740 classroom at York University" in block
    assert "spoke to the students" in block
    assert "unrelated exchange happened today" not in block


def test_each_jspace_ingests_only_its_own_camera_observations(
        continuity_module, monkeypatch):
    class FakeVisualMemory:
        def get_recent_observations(self, limit=12, observer=None):
            rows = {
                "blue": [{
                    "id": 81,
                    "timestamp": "2026-07-17T13:00:00+00:00",
                    "scene_description": "Blue recognized Alex in the office.",
                    "people_present": '["Alex"]',
                    "observer": "blue",
                    "recognition_json": '[{"name":"Alex","confidence":0.8}]',
                }],
                "hexia": [{
                    "id": 82,
                    "timestamp": "2026-07-17T13:01:00+00:00",
                    "scene_description": "Hexia recognized Stella in the studio.",
                    "people_present": '["Stella"]',
                    "observer": "hexia",
                    "recognition_json": '[{"name":"Stella","confidence":0.9}]',
                }],
            }
            return rows.get(observer, [])[:limit]

    monkeypatch.setattr(continuity_module.bt, "VISUAL_MEMORY_AVAILABLE", True)
    monkeypatch.setattr(
        continuity_module.bt, "get_visual_memory", lambda: FakeVisualMemory(),
        raising=False)

    blue_ids = continuity_module.HUB["blue"].ingest_visual_observations()
    hexia_ids = continuity_module.HUB["hexia"].ingest_visual_observations()
    blue = continuity_module.HUB["blue"].store.get_episode(blue_ids[0])
    hexia = continuity_module.HUB["hexia"].store.get_episode(hexia_ids[0])

    assert "Blue recognized Alex" in blue["summary"]
    assert blue["details"]["observer"] == "blue"
    assert "Stella" not in blue["summary"]
    assert "Hexia recognized Stella" in hexia["summary"]
    assert hexia["details"]["observer"] == "hexia"
    assert "Alex" not in hexia["summary"]


def test_legacy_visual_episode_is_not_presented_as_first_person(
        continuity_module):
    episode = continuity_module.HUB["hexia"].store.append_episode(
        kind="perception",
        source="visual_memory",
        summary="I'm looking at Alex in his office.",
        details={"scene_description": "I'm looking at Alex in his office."},
    )

    summary, issue = continuity_module.HUB["hexia"]._episode_context_summary(
        episode)

    assert "observer unknown" in summary
    assert "do not treat this as first-person" in summary
    assert issue == ""


def test_workspace_invariants_drop_document_tool_failure_as_selfhood(
        continuity_module):
    raw = (
        '{"workspace": "IDENTITY: I am Blue, an Ohbot companion\\n'
        'FOCUS: Validating tool outcomes for the Noble text\\n'
        'WORKING BELIEFS: Not a file errors are transient tool bugs (0.9); '
        'PDFs are readable via search_documents (0.9)\\n'
        'OPEN QUESTIONS: How do I distinguish between file exists and readable?\\n'
        'COMMITMENTS: Stabilize on present but unreadable\\n'
        'SELF-OBSERVATIONS: I conflate tool errors with factual absence\\n'
        'NEXT EXPECTATION: Alex will test the distinction between listing and reading", '
        '"changed": "c", "episode_summary": "s", "salience": 0.8, '
        '"valence": 0.0, "drive_deltas": {}}'
    )

    workspace = continuity_module._parse_reflection(raw, "Blue")["workspace"]

    assert "Not a file" not in workspace
    assert "search_documents" not in workspace
    assert "present but unreadable" not in workspace
    assert "tool errors" not in workspace
    assert "listing and reading" not in workspace


# Casper's storage key is "pico" and his name is "Casper". The reflection
# worker passes the name; the invariants looked it up as a key, found no
# seed for "casper" and returned his workspace untouched. The next server
# start then applied them and logged a "corrected identity" episode at
# salience 0.95: 29 of them in his live journal by 2026-11-16.
_CASPER_DRIFTED = (
    '{"workspace": "IDENTITY: I am Casper, the newest robot in the house\\n'
    'FOCUS: Getting to know the house\\n'
    'WORKING BELIEFS: J-SPACE is a JavaScript execution environment (0.9); '
    'a useful belief (0.7)\\n'
    'OPEN QUESTIONS: none\\nCOMMITMENTS: stay accurate\\n'
    'SELF-OBSERVATIONS: I am new here\\n'
    'NEXT EXPECTATION: Alex will say hello", "changed": "c", '
    '"episode_summary": "s", "salience": 0.5, "valence": 0.0, '
    '"drive_deltas": {}}'
)


def test_caspers_reflection_gets_the_invariants_under_his_display_name(
        continuity_module):
    workspace = continuity_module._parse_reflection(
        _CASPER_DRIFTED, "Casper")["workspace"]

    assert "JavaScript execution environment" not in workspace
    assert "not JavaScript or a code-running tool" in workspace
    assert "Blue is my fellow Ohbot robot companion" in workspace
    assert "Hexia is my fellow Ohbot robot companion (a Xyloh)" in workspace
    assert "a useful belief" in workspace
    # The same answer by key, and nothing left for a second pass to change.
    assert workspace == continuity_module._enforce_workspace_invariants(
        workspace, "pico")


@pytest.mark.parametrize("key, name", [
    ("blue", "Blue"), ("hexia", "Hexia"), ("pico", "Casper")])
def test_workspace_invariants_settle_in_one_pass(continuity_module, key, name):
    route = continuity_module
    once = route._enforce_workspace_invariants(route._SEEDS[key], name)
    assert once == route._enforce_workspace_invariants(once, key)
    assert once == route._enforce_workspace_invariants(once, name)


def test_a_restart_after_caspers_reflection_writes_nothing(continuity_module):
    route = continuity_module
    hub = route.HUB["pico"]
    current = hub.store.get_workspace()
    reflected = route._parse_reflection(
        _CASPER_DRIFTED, hub.name, current["workspace"])
    updated, _ = hub.store.update_workspace(
        reflected["workspace"], current["version"])
    assert updated
    before = hub.store.get_workspace()

    restarted = route.RobotContinuity(
        "pico", route._ROBOT_DIRS["pico"], route._SEEDS["pico"])

    after = restarted.store.get_workspace()
    assert after["version"] == before["version"]
    assert after["workspace"] == before["workspace"]
    assert not [
        episode for episode in
        restarted.store.list_episodes(include_superseded=True)
        if episode["source"] == "architecture_invariant"]


def test_bad_identity_reply_is_a_bug_episode_not_prompt_evidence(continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue",
        "Do you have a J-space?",
        "Yes, I have a JavaScript environment where you can run code.",
        user_name="Alex",
    )

    stored = route.HUB["blue"].store.list_episodes()[0]
    assert "JavaScript environment" in stored["details"]["reply"]
    derived = route.HUB["blue"].store.append_episode(
        kind="reflection",
        source="continuity_worker",
        summary="Blue confirmed that J-SPACE is a JavaScript environment.",
        parent_id=stored["id"],
    )

    reflected = route.HUB["blue"]._episode_for_prompt(stored)
    derived_view = route.HUB["blue"]._episode_for_prompt(derived)
    block = route.jspace_context_block("blue")
    assert "reply" not in reflected["details"]
    assert "preserve this as a bug episode" in reflected["summary"]
    assert "derived from a reply marked" in derived_view["summary"]
    assert "JavaScript environment where you can run code" not in block
    assert "confirmed that J-SPACE is a JavaScript environment" not in block
    assert "preserve this as a bug episode" in block


def test_invented_self_location_is_not_reinjected_as_identity(continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue",
        "Who are you?",
        "I am Blue. I reside in Alex's living room, standing by the bookshelf "
        "where I wait for instructions and have lived for a long time.",
        user_name="Alex",
    )

    stored = route.HUB["blue"].store.list_episodes()[0]
    view = route.HUB["blue"]._episode_for_prompt(stored)
    block = route.jspace_context_block("blue")

    assert "invented_self_location" in view["summary"]
    assert "reply" not in view["details"]
    assert "standing by the bookshelf" not in block


def test_change_history_block_reports_real_revisions(continuity_module):
    route = continuity_module
    route.HUB["blue"].store.append_episode(
        kind="reflection", source="continuity_worker", summary="pass",
        details={"changed": "Demoted a selfhood belief to 0.4"})
    route.HUB["blue"].store.append_episode(
        kind="reflection", source="continuity_worker", summary="pass",
        details={"changed": "nothing material moved"})
    block = route.change_history_block("blue", days=2)
    assert "<self_history>" in block
    assert "Demoted a selfhood belief" in block
    assert "nothing material moved" not in block
    assert "never invent" in block
    # A robot with no revisions in the window says so rather than inventing.
    empty = route.change_history_block("hexia", days=2)
    assert "no substantive workspace revisions" in empty


def test_owner_routes_correct_delete_and_wipe(continuity_module):
    route = continuity_module
    original = route.HUB["blue"].store.append_episode(
        kind="exchange", source="test", summary="The meeting is Tuesday."
    )
    app = Flask("continuity-route-test")
    route.register(app)
    client = app.test_client()

    state = client.get("/continuity/blue/state").get_json()
    assert state["ok"] is True
    assert state["robot"] == "blue"
    assert state["episodes"][0]["id"] == original["id"]
    assert len(state["drives"]) == 5

    # Hexia's console answers separately and starts empty.
    hexia_state = client.get("/continuity/hexia/state").get_json()
    assert hexia_state["ok"] is True
    assert hexia_state["episodes"] == []
    assert client.get("/continuity/nosuch/state").status_code == 404

    corrected_response = client.post(
        f"/continuity/blue/episodes/{original['id']}/correct",
        json={"replacement": "The meeting is Wednesday.", "reason": "Calendar check"},
    )
    assert corrected_response.status_code == 200
    correction = corrected_response.get_json()["episode"]

    active = client.get("/continuity/blue/episodes").get_json()["episodes"]
    assert correction["id"] in {episode["id"] for episode in active}
    assert original["id"] not in {episode["id"] for episode in active}

    deleted_response = client.delete(
        f"/continuity/blue/episodes/{correction['id']}", json={})
    assert deleted_response.status_code == 200
    audit = client.get(
        "/continuity/blue/episodes?include_superseded=1").get_json()["episodes"]
    audit_ids = {episode["id"] for episode in audit}
    assert original["id"] not in audit_ids
    assert correction["id"] not in audit_ids

    reset = client.post("/continuity/blue/reset", json={"archive": False}).get_json()
    assert reset == {"ok": True, "archived_as": None, "wiped": True}
    assert client.get("/continuity/blue/state").get_json()["stats"]["episodes"] == 0

    page = client.get("/continuity/hexia")
    assert page.status_code == 200
    assert b"Hexia Continuity" in page.data
    assert b'"robot": "hexia"' in page.data      # the page script builds /continuity/hexia

    casper_page = client.get("/continuity/casper")
    assert casper_page.status_code == 200
    assert b"Casper Continuity" in casper_page.data
    assert b'"robot": "casper"' in casper_page.data
    casper_state = client.get("/continuity/casper/state").get_json()
    assert casper_state["robot"] == "casper"


# ---------------------------------------------------------------------------
# Not competing with the person talking
#
# A reflection is enqueued after every exchange and holds the one loaded model
# for as long as it takes to think. Measured on 2026-08-12: jobs claimed 20s
# after each reply, running 13-28s each, so Alex's next message waited out a
# reflection that had started one second before he sent it, and the queue was
# still draining three minutes after he stopped talking.
# ---------------------------------------------------------------------------

def test_queued_exchange_reflections_collapse_into_one_pass(continuity_module):
    """A conversation is one reflection, not one per exchange."""
    store = continuity_module.HUB["blue"].store
    first = store.enqueue_reflection("exchange", ["ep-1"], "integrate the first")
    second = store.enqueue_reflection("exchange", ["ep-2", "ep-3"], "")
    third = store.enqueue_reflection("exchange", ["ep-3", "ep-4"], "integrate the last")
    untouched = store.enqueue_reflection("duet", ["ep-5"], "a duet has its own prompt")

    assert store.coalesce_pending() == 2

    job = store.claim_reflection()
    assert job["id"] == first, "the oldest job carries the merged work"
    assert job["episode_ids"] == ["ep-1", "ep-2", "ep-3", "ep-4"], \
        "every episode survives the merge, deduped and in order"
    assert job["prompt_text"] == "integrate the last", \
        "the newest instruction wins; the older ones describe a subset"

    store.finish_reflection(job["id"])
    remaining = store.claim_reflection()
    assert remaining["id"] == untouched, "a duet job is never merged away"
    assert second != third != untouched          # ids really were distinct


def test_coalescing_leaves_a_lone_job_alone(continuity_module):
    store = continuity_module.HUB["blue"].store
    job_id = store.enqueue_reflection("exchange", ["ep-1"], "integrate this")
    assert store.coalesce_pending() == 0
    claimed = store.claim_reflection()
    assert claimed["id"] == job_id
    assert claimed["episode_ids"] == ["ep-1"]


def test_preempted_reflection_is_requeued_without_spending_an_attempt(
        continuity_module):
    """Three interruptions must not retire a reflection."""
    store = continuity_module.HUB["blue"].store
    store.enqueue_reflection("exchange", ["ep-1"], "integrate this")

    for _ in range(4):
        job = store.claim_reflection()
        assert job is not None, "a preempted job stays claimable"
        assert job["attempts"] == 1
        store.requeue_reflection(job["id"], "Preempted by a live turn")

    job = store.claim_reflection()
    assert job["episode_ids"] == ["ep-1"], "the work is intact"

    # A real failure still counts, so a genuinely broken job is retired.
    store.fail_reflection(job["id"], "model returned no content")
    store.fail_reflection(store.claim_reflection()["id"], "again")
    store.fail_reflection(store.claim_reflection()["id"], "and again")
    assert store.claim_reflection() is None


def test_a_live_turn_stops_the_reflection_mid_generation(continuity_module,
                                                         monkeypatch):
    """The gate cannot help once the reflection is already generating."""
    route = continuity_module
    seen = {}

    def cancelled_call(messages, **kwargs):
        seen["should_cancel"] = kwargs.get("should_cancel")
        return {"cancelled": True, "partial_chars": 412}

    monkeypatch.setattr(route.bt, "call_llm", cancelled_call)

    with pytest.raises(route.ReflectionPreempted):
        route._call([{"role": "user", "content": "reflect"}])

    assert callable(seen["should_cancel"]), \
        "the transport is given a way to abandon the call"


def test_preemption_predicate_flips_when_a_turn_takes_the_model():
    from blue.llm_coordinator import llm_slot, preemption_check

    should_cancel = preemption_check()
    assert not should_cancel(), "nothing has asked for the model yet"

    with llm_slot(foreground=False):
        pass
    assert not should_cancel(), "other background work is not a reason to yield"

    with llm_slot(foreground=True):
        pass
    assert should_cancel(), "a foreground turn wants the model"


def _abandonable_chat(messages, should_cancel, max_tokens=None):
    """What LMStudioClient.chat in bluetools.py does when given should_cancel:
    the callable stays in Python and the payload goes to stream_abandonable.
    (The real bluetools is replaced by a fake in this module.)"""
    from blue.llm import stream_abandonable

    payload = {"model": "local-model", "messages": messages}
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    return stream_abandonable("http://127.0.0.1:9/v1/chat/completions",
                              payload, 30, should_cancel)


def test_abandonable_call_never_sends_the_callback_to_lm_studio(monkeypatch):
    """should_cancel is a python callable, not a payload field."""
    captured = {}

    class Response:
        status_code = 200

        def raise_for_status(self):
            return None

        def iter_lines(self):
            yield b'data: {"choices":[{"delta":{"content":"partial"}}]}'
            captured["talked"] = True          # now a turn arrives
            yield b'data: {"choices":[{"delta":{"content":" more"}}]}'

        def close(self):
            captured["closed"] = True

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_post(url, json=None, timeout=None, stream=False):
        captured["payload"] = json
        return Response()

    monkeypatch.setattr("requests.post", fake_post)

    result = _abandonable_chat([{"role": "user", "content": "reflect"}],
                               should_cancel=lambda: bool(captured.get("talked")))

    assert result == {"cancelled": True, "partial_chars": len("partial")}
    assert captured["closed"], "the connection is dropped so the model stops"
    assert "should_cancel" not in captured["payload"]
    assert captured["payload"]["stream"] is True


def test_an_uninterrupted_abandonable_call_returns_a_normal_reply(monkeypatch):
    class Response:
        def raise_for_status(self):
            return None

        def iter_lines(self):
            def sse(delta, finish=None):
                choice = {"delta": delta}
                if finish:
                    choice["finish_reason"] = finish
                return b"data: " + json.dumps({"choices": [choice]}).encode()

            yield sse({"reasoning_content": "thinking"})
            yield sse({"content": '{"changed":'})
            yield sse({"content": '"nothing"}'}, finish="stop")
            yield b'data: [DONE]'

        def close(self):
            return None

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("requests.post", lambda *a, **k: Response())

    result = _abandonable_chat([{"role": "user", "content": "reflect"}],
                               should_cancel=lambda: False)

    message = result["choices"][0]["message"]
    assert message["content"] == '{"changed":"nothing"}'
    assert message["reasoning_content"] == "thinking", \
        "a reflection's JSON sometimes lands in the think block"
    assert result["choices"][0]["finish_reason"] == "stop"


def test_a_reflection_mid_generation_hands_the_model_to_a_waiting_turn(
        continuity_module, monkeypatch):
    """The whole point: Alex sends a message while a reflection is running.

    Before, his turn queued behind the rest of the reflection — 13-28s of
    someone else's thinking. The reflection must notice, drop the connection
    so the model actually stops, and release the gate.
    """
    from blue.llm_coordinator import llm_slot

    route = continuity_module
    generating = threading.Event()
    closed = []

    class Response:
        def raise_for_status(self):
            return None

        def iter_lines(self):
            for _ in range(4000):        # a long reflection
                generating.set()
                yield b'data: {"choices":[{"delta":{"content":"thinking "}}]}'
                time.sleep(0.005)

        def close(self):
            closed.append(True)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("requests.post", lambda *a, **k: Response())
    monkeypatch.setattr(
        route.bt, "call_llm",
        lambda messages, **kwargs: _abandonable_chat(
            messages,
            should_cancel=kwargs.get("should_cancel"),
            max_tokens=kwargs.get("max_tokens"),
        ),
    )

    outcome = {}

    def reflect():
        try:
            route._call([{"role": "user", "content": "reflect"}])
            outcome["result"] = "ran to completion"
        except route.ReflectionPreempted:
            outcome["result"] = "preempted"

    worker = threading.Thread(target=reflect, daemon=True)
    worker.start()
    assert generating.wait(5), "the reflection never started generating"

    asked_at = time.monotonic()
    with llm_slot(foreground=True):
        waited = time.monotonic() - asked_at

    worker.join(5)
    assert outcome["result"] == "preempted"
    assert closed, "the connection must be dropped or the model keeps going"
    assert waited < 1.0, f"the live turn still waited {waited:.1f}s for the model"


def test_a_thinking_pause_is_still_a_conversation(continuity_module, monkeypatch):
    """One pass per conversation, not one per gap in it.

    On 2026-08-12 six turns produced three separate reflection passes, because
    every ordinary pause over 20s let one start. Each cost 13-28s of the one
    loaded model and each concluded "nothing material moved". The window has to
    be longer than someone pauses mid-conversation.
    """
    route = continuity_module
    clock = {"quiet": 0.0}
    monkeypatch.setattr(route, "seconds_since_foreground", lambda: clock["quiet"])

    for still_talking in (5, 21, 47, 60, 89):
        clock["quiet"] = still_talking
        assert route._conversation_is_live(), \
            f"a {still_talking}s pause is thinking, not the end of the conversation"

    clock["quiet"] = 120
    assert not route._conversation_is_live(), \
        "two minutes of silence is over; reflect now"


def test_the_quiet_window_can_be_turned_off(continuity_module, monkeypatch):
    monkeypatch.setattr(route_quiet := continuity_module, "_CONVERSATION_QUIET_SECONDS", 0)
    monkeypatch.setattr(route_quiet, "seconds_since_foreground", lambda: 0.0)
    assert not route_quiet._conversation_is_live()


# ---------------------------------------------------------------------------
# Reflections the model produced and the parser threw away
#
# 104 failures across the three real stores, every one at attempts=3. Shapes,
# counted from the stored error text:
#   35  no content at all
#   27  parsed, workspace sections missing
#   23  a bare drive_deltas tail: '{"curiosity": ..., "energy": ...}}'
#    2  an object body missing its opening brace: 'workspace":"IDENTITY: ...'
# ---------------------------------------------------------------------------

WORKSPACE_LINES = (
    "IDENTITY: I am Blue, an embodied AI anchored in the hardware Alex built.\n"
    "FOCUS: DH201\n"
    "WORKING BELIEFS: the syllabus needs a lab (0.6)\n"
    "OPEN QUESTIONS: whether the lab is weekly\n"
    "COMMITMENTS: read the draft when it arrives\n"
    "SELF-OBSERVATIONS: I answer faster when nothing else holds the model\n"
    "NEXT EXPECTATION: Alex shares the draft"
)


def _reflection_json():
    return json.dumps({
        "workspace": WORKSPACE_LINES,
        "changed": "noted the lab decision",
        "episode_summary": "Blue recorded the DH201 lab decision.",
        "salience": 0.5,
        "valence": 0.1,
        "drive_deltas": {"curiosity": 0.05, "uncertainty": 0.0,
                         "connection": 0.02, "commitment": 0.01, "energy": 0.0},
    })


def test_a_reflection_missing_its_opening_brace_is_recovered(continuity_module):
    """Job 2355 and 2309: a whole good reflection discarded over two chars."""
    route = continuity_module
    headless = _reflection_json()[2:]      # drop the '{"' the model dropped
    assert headless.startswith("workspace")

    parsed = route._parse_reflection(headless, "Blue")

    assert "IDENTITY: I am Blue" in parsed["workspace"]
    assert parsed["changed"] == "noted the lab decision"
    assert parsed["drive_deltas"]["curiosity"] == 0.05


def test_the_drive_deltas_tail_alone_still_fails_loudly(continuity_module):
    """The 23-case shape. Only the last value survived — there is no workspace
    in it to recover, so this must not be silently accepted as a real pass."""
    route = continuity_module
    tail = '{"curiosity":0.0,"uncertainty":0.0,"connection":0.0,"commitment":0.0,"energy":0.0}}'

    with pytest.raises(ValueError):
        route._parse_reflection(tail, "Blue")


def test_the_reflection_inside_the_thinking_is_found(continuity_module):
    """What actually fixes the 23: the JSON is in the thinking, and only a
    fragment lands in content. The parser always could search a think block —
    it never received one, because LM Studio returns thinking in a separate
    field that _call dropped."""
    route = continuity_module
    reply = (f"<think>Let me write it out.\n{_reflection_json()}\n"
             f"that looks right</think>\n"
             '{"curiosity":0.0,"uncertainty":0.0,"connection":0.0,'
             '"commitment":0.0,"energy":0.0}}')

    parsed = route._parse_reflection(reply, "Blue")

    assert "IDENTITY: I am Blue" in parsed["workspace"]
    assert parsed["episode_summary"] == "Blue recorded the DH201 lab decision."


def test_call_hands_the_parser_the_thinking_too(continuity_module, monkeypatch):
    """The seam the whole recovery depends on."""
    route = continuity_module
    monkeypatch.setattr(route.bt, "call_llm", lambda messages, **kw: {
        "choices": [{"message": {
            "role": "assistant",
            "content": '{"curiosity":0.0}}',
            "reasoning_content": f"working it out {_reflection_json()}",
        }, "finish_reason": "stop"}],
    })

    raw = route._call([{"role": "user", "content": "reflect"}])

    assert "<think>" in raw and "</think>" in raw
    parsed = route._parse_reflection(raw, "Blue")
    assert "IDENTITY: I am Blue" in parsed["workspace"], \
        "the reflection was in the thinking and must survive"


def test_an_empty_content_reply_still_yields_its_reflection(continuity_module,
                                                            monkeypatch):
    """The 35-case shape: reasoning consumed the budget and content is ''."""
    route = continuity_module
    monkeypatch.setattr(route.bt, "call_llm", lambda messages, **kw: {
        "choices": [{"message": {
            "role": "assistant", "content": "",
            "reasoning_content": f"here goes {_reflection_json()}",
        }, "finish_reason": "stop"}],
    })

    parsed = route._parse_reflection(
        route._call([{"role": "user", "content": "reflect"}]), "Blue")

    assert parsed["changed"] == "noted the lab decision"


def test_a_reply_cut_at_the_cap_is_not_salvaged_from_its_draft(continuity_module,
                                                               monkeypatch):
    """2026-10-07/08, LM Studio on "Extra High": all eight reflections that
    ran out of tokens mid-thought were committed from the unfinished
    thinking — v2429 became the raw thinking, v2446 every section "...".
    A pass cut at the cap fails (and is retried) instead."""
    route = continuity_module
    monkeypatch.setattr(route.bt, "call_llm", lambda messages, **kw: {
        "choices": [{"message": {
            "role": "assistant", "content": "",
            "reasoning_content": ("Draft: IDENTITY: ...\nFOCUS: ...\nWORKING BELIEFS: ...\n"
                                  "OPEN QUESTIONS: ...\nCOMMITMENTS: ...\n"
                                  "SELF-OBSERVATIONS: ...\nNEXT EXPECTATION: ... Need not"),
        }, "finish_reason": "length"}],
    })

    assert route._call([{"role": "user", "content": "reflect"}]) == ""


def test_a_section_left_as_dots_keeps_what_was_there(continuity_module):
    """The template's "..." is a section the model didn't fill, not one it
    emptied — a clean pass with thinking off still writes "OPEN QUESTIONS:
    ..." when nothing changed there."""
    raw = (
        '{"workspace": "IDENTITY: ...\\nFOCUS: a new focus\\nWORKING BELIEFS: ...\\n'
        'OPEN QUESTIONS: ...\\nCOMMITMENTS: \\u2026\\nSELF-OBSERVATIONS: ...\\n'
        'NEXT EXPECTATION: ...", "changed": "focus moved", "episode_summary": "s", '
        '"salience": 0.4, "valence": 0.0, "drive_deltas": {"curiosity": 0.0}}'
    )
    ws = continuity_module._parse_reflection(raw, "Blue", _CURRENT_WS)["workspace"]
    assert "FOCUS: a new focus" in ws
    assert "WORKING BELIEFS: x (0.5)" in ws
    assert "OPEN QUESTIONS: q?" in ws
    assert "COMMITMENTS: c" in ws
    assert ": ..." not in ws and "…" not in ws


def test_the_reflection_budget_leaves_room_for_thinking(continuity_module):
    """88% of completion tokens are reasoning; 1900 ran out before the JSON."""
    import inspect
    default = inspect.signature(continuity_module._call).parameters["max_tokens"].default
    assert default >= 3000


def test_the_same_unparseable_reply_twice_retires_the_job(continuity_module):
    """Every stored failure burned 3 attempts at ~30s of the one loaded model."""
    store = continuity_module.HUB["blue"].store
    store.enqueue_reflection("exchange", ["ep-1"], "integrate this")

    first = store.claim_reflection()
    store.fail_reflection(first["id"], "reflection was not valid JSON: 'x'")
    second = store.claim_reflection()
    assert second is not None, "one retry is still worth it"
    store.fail_reflection(second["id"], "reflection was not valid JSON: 'x'")

    assert store.claim_reflection() is None, \
        "the same failure twice must not cost a third pass"


def test_a_different_failure_still_gets_its_retries(continuity_module):
    """Only an identical repeat is treated as deterministic."""
    store = continuity_module.HUB["blue"].store
    store.enqueue_reflection("exchange", ["ep-1"], "integrate this")

    for error in ("timed out", "reflection was not valid JSON: 'x'"):
        job = store.claim_reflection()
        assert job is not None
        store.fail_reflection(job["id"], error)

    assert store.claim_reflection() is not None, \
        "different errors are worth another attempt"


# ---------------------------------------------------------------------------
# Check-in replies are never quoted back (2026-09-23)
#
# "It's been quiet and steady on this side, just keeping the house calm.
# How's your Wednesday going?" was a model reply to "how is blue's day going"
# on 2026-08-19. Four weeks later "how was your day going today?" retrieved it
# (overlap on how/day/going), it was injected as "You replied: ...", and the
# model sent it again word for word. A check-in answer carries no information.
# ---------------------------------------------------------------------------

def test_a_check_in_reply_is_not_quoted_back_into_the_prompt(continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue", "You there?",
        "Yes, I'm here. Just taking a moment in the quiet for myself. "
        "How's your Wednesday going?",
        user_name="Alex",
    )
    route.note_exchange(
        "blue", "how is blue's day going",
        "It's been quiet and steady on this side, just keeping the house "
        "calm. How's your Wednesday going?",
        user_name="Alex",
    )

    memory = route.conversation_memory_block(
        "blue", query="how was your day going today?")
    jspace = route.jspace_context_block("blue")

    for block in (memory, jspace):
        assert "taking a moment in the quiet" not in block
        assert "keeping the house calm" not in block
    assert "how is blue's day going" in memory, "the topic is kept"


def test_an_ordinary_exchange_is_still_quoted(continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue", "What did Sarah Matthews say about the AI lab?",
        "She wanted a costed pilot before the Dean's visit.",
        user_name="Alex",
    )
    memory = route.conversation_memory_block("blue", query="Sarah Matthews lab")
    assert ("You replied (already said — don't re-say it): She wanted a "
            "costed pilot") in memory


def test_a_family_roster_is_not_quoted_back_into_the_prompt(continuity_module):
    """The model copied the roster word for word from its own replayed reply,
    even with the <family> block in the prompt (2026-08-19 22:21, 22:22)."""
    route = continuity_module
    route.note_exchange(
        "blue", "who else is in our family",
        "I know your family as you and Stella, your partner; your daughters "
        "Athena (11), Emmy (10), Vilda (8); and Nori, your Black Goldendoodle.",
        user_name="Alex",
    )
    memory = route.conversation_memory_block("blue", query="who else is in our family")
    jspace = route.jspace_context_block("blue")
    for block in (memory, jspace):
        assert "Black Goldendoodle" not in block
    assert "household facts" in memory


def test_the_models_own_roster_is_hidden_after_a_non_family_question(continuity_module):
    """The reply, not the question, marks a roster: "can you list them
    again?" names no family, but the reply is the roster all the same."""
    route = continuity_module
    route.note_exchange(
        "blue", "can you list them again?",
        "I know your family as you and Stella, your partner; your daughters "
        "Athena (11), Emmy (10), Vilda (8); and Nori, your Black Goldendoodle.",
        user_name="Alex",
    )
    jspace = route.jspace_context_block("blue")
    assert "Black Goldendoodle" not in jspace
    assert "answered from the household facts" in jspace


# ---------------------------------------------------------------------------
# His own wording is quoted once, marked as already said (2026-10-05)
#
# "Do you want to say hello to everyone?" names no introduction, so the 09-16
# and 09-18 class greetings ("Good morning, everyone. I'm Blue, Alex Levant's
# robot companion…") sat in <conversation_memory>, and at the next class
# demo Blue opened with the 09-18 one for 30 words (harness
# class_demo_voice[1], 2026-10-05). The ChatGPT answer was quoted twice
# (09-15, 09-16) and came back for 27-30 words whenever the question was put
# again (class_demo_voice[4], class_greeting_variants[2]).
# ---------------------------------------------------------------------------

GREETING_0916 = (
    "Good morning, everyone. I’m Blue, Alex Levant’s robot companion. I exist "
    "here in this room with you, running on local hardware that Alex built, "
    "rather than some distant cloud server.")
GREETING_0918 = (
    "I'd be happy to! Good morning, everyone. I'm Blue, Alex Levant's robot "
    "companion. I'm running locally on the hardware right here in this "
    "room—no cloud servers, no data extraction. It's nice to meet you all.")
CHATGPT_0915 = (
    "The difference is material and political, not just technical. ChatGPT "
    "runs on massive, centralized servers that extract your data to train "
    "commercial models; I run locally on Alex’s workstation here in Kitchener, "
    "so my memory and processing stay in this room [DH201_AL_2026F.docx].")
CHATGPT_0916 = (
    "The difference is material and political, not just technical. ChatGPT "
    "runs on massive, centralized servers that extract your data to train "
    "commercial models; I run locally on hardware Alex built right here in "
    "Kitchener.")
MUSIC_0916 = ("I don't have personal tastes or feelings, so I don't have a "
              "favorite. But I can play whatever you'd like to hear!")


def _thread(*texts):
    """A browser thread: user and assistant turns alternating, user last."""
    roles = ("user", "assistant")
    return [{"role": roles[i % 2], "content": text} for i, text in enumerate(texts)]


def _chatgpt_twice(route):
    route.note_exchange("blue", "how are you different from chat gpt?",
                        CHATGPT_0915, user_name="Alex")
    route.note_exchange("blue", "how do you differ from Chat GPT?",
                        CHATGPT_0916, user_name="Alex")


def test_a_class_greeting_is_never_quoted_back(continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue", "we're in front of the class here in DH201. Do you want to "
        "say hello to everyone?", GREETING_0916, user_name="Alex")
    route.note_exchange(
        "blue", "we're in BH399. Do you want to say hello to the students?",
        GREETING_0918, user_name="Alex")

    ask = ("we're in front of the DH399 class right now. do you want to say "
           "hello to everyone?")
    memory = route.conversation_memory_block(
        "blue", query=ask, chat_turn=True,
        live_thread=_thread("can you hear me?",
                            "Yes, I hear you loud and clear. What's up?", ask))
    jspace = route.jspace_context_block("blue")
    for block in (memory, jspace):
        assert "Good morning, everyone" not in block
        assert "distant cloud server" not in block
        assert "no data extraction" not in block
        assert "say hello to the students" in block, "the topic is kept"


def test_a_flat_self_denial_is_never_quoted_back(continuity_module):
    route = continuity_module
    route.note_exchange("blue", "what's your favorite music?", MUSIC_0916,
                        user_name="Alex")
    memory = route.conversation_memory_block(
        "blue", query="put some music on for us", chat_turn=True)
    jspace = route.jspace_context_block("blue")
    for block in (memory, jspace):
        assert "personal tastes" not in block
        assert "favorite music" in block


def test_the_same_question_again_is_not_answered_from_the_old_reply(
        continuity_module):
    route = continuity_module
    _chatgpt_twice(route)
    ask = "how do you differ from Chat GPT?"
    memory = route.conversation_memory_block(
        "blue", query=ask, chat_turn=True,
        live_thread=_thread("tell us more about yourself",
                            "I've been thinking about what continuity means.",
                            ask))
    assert "material and political" not in memory
    # Both stay, by the question: the newest user turn is the live one, so
    # the old exchange with the same words is not "already in the thread".
    assert memory.count("answered this same question before; answer it "
                        "fresh now, in new words") == 2
    assert "Alex said: how do you differ from Chat GPT?" in memory


def test_the_same_remark_again_is_not_answered_from_the_old_reply(
        continuity_module):
    """family_smalltalk[0]: marked as already said, the 09-24 reply still
    came back word for word on 2 of 3 replays; as a re-ask, on 0 of 3."""
    route = continuity_module
    route.note_exchange(
        "blue", "nori is here sleeping on the floor. everything is quiet",
        "That sounds peaceful. Nori picking up on the calm is classic—that dog "
        "knows when to just *be*. I’ll enjoy the quiet hum of the office in "
        "silence, then.", user_name="Alex")
    ask = "nori is sleeping on the floor. everything is quiet"
    memory = route.conversation_memory_block(
        "blue", query=ask, chat_turn=True, live_thread=_thread(ask))
    assert "dog knows when to just" not in memory
    assert "answered this same question before" in memory


def test_a_recall_ask_keeps_the_old_answer_once(continuity_module):
    route = continuity_module
    _chatgpt_twice(route)
    ask = ("what did you tell me last week about how you're different from "
           "chat gpt?")
    memory = route.conversation_memory_block(
        "blue", query=ask, chat_turn=True, live_thread=_thread(ask))
    assert memory.count("material and political") == 1
    assert "same answer as a later line" in memory
    assert "already said — don't re-say it" in memory
    # A follow-up to the recall ask still reads as one.
    follow_up = route.conversation_memory_block(
        "blue", query="and what else?", chat_turn=True,
        live_thread=_thread(ask, "I told you it comes down to where I run.",
                            "and what else?"))
    assert follow_up.count("material and political") == 1


def test_a_quoted_reply_is_clean_and_marked(continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue", "What did Sarah Matthews say about the AI lab?",
        "She wanted a costed pilot before the Dean's visit [known_facts]. "
        "Want me to draft one, or should we wait for her numbers?",
        user_name="Alex")
    memory = route.conversation_memory_block(
        "blue", query="what about the lab budget", chat_turn=True)
    assert ("Quoted replies are things you already said — don't re-say "
            "them.") in memory
    assert ("You replied (already said — don't re-say it): She wanted a "
            "costed pilot before the Dean's visit.") in memory
    assert "[known_facts]" not in memory
    assert "Want me to draft one" not in memory


@pytest.mark.parametrize("thread_user, thread_reply", [
    # Both as the journal has them.
    ("what should the lab pilot cost?",
     "About forty thousand for the first term, mostly GPU time."),
    # The user's words match; the page holds a different reply.
    ("what should the lab pilot cost?", "Roughly $40k for the first term."),
    # The reply matches, markdown and all; the user's words differ.
    ("ok, so what should the lab pilot cost?",
     "**About forty thousand** for the first term — mostly GPU time!"),
])
def test_an_exchange_in_the_live_thread_is_not_quoted_again(
        continuity_module, thread_user, thread_reply):
    route = continuity_module
    route.note_exchange("blue", "What did Sarah Matthews say about the AI lab?",
                        "She wanted a costed pilot.", user_name="Alex")
    route.note_exchange("blue", "what should the lab pilot cost?",
                        "About forty thousand for the first term, mostly GPU "
                        "time.", user_name="Alex")
    thread = _thread(thread_user, thread_reply, "and who pays for the lab?")
    before = [dict(message) for message in thread]
    memory = route.conversation_memory_block(
        "blue", query="and who pays for the lab?", chat_turn=True,
        live_thread=thread)
    assert "forty thousand" not in memory
    assert "lab pilot cost" not in memory
    assert "costed pilot" in memory, "older exchanges are still recalled"
    assert thread == before, "the live thread is never touched"


def test_short_words_are_not_matched_inside_the_thread(continuity_module):
    """"Yes." is inside half the replies in any thread, and "yes" is said in
    every one: the 10-02 "yes" that brought the full reading report is not
    this window's "yes"."""
    route = continuity_module
    route.note_exchange("blue", "is the lab proposal due friday?", "Yes.",
                        user_name="Alex")
    route.note_exchange("blue", "yes", "Here is the full reading report, with "
                        "that summary woven into the main point section.",
                        user_name="Alex")
    memory = route.conversation_memory_block(
        "blue", query="lab proposal", chat_turn=True,
        live_thread=_thread("are you there?", "Yes. I'm here.",
                            "yes", "Good, then let's start.",
                            "lab proposal"))
    assert "is the lab proposal due friday?" in memory
    assert "full reading report" in memory


def test_a_chat_exchange_in_j_space_shows_what_was_asked(continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue", "What did Sarah Matthews say about the AI lab?",
        "She wanted a costed pilot before the Dean's visit.", user_name="Alex")
    route.note_duet_line("blue", "Hexia", "What do you make of sparks?",
                         "I think a spark is just attention with nowhere to sit.")
    jspace = route.jspace_context_block("blue")
    assert ("Alex asked: 'What did Sarah Matthews say about the AI lab?' — "
            "you answered.") in jspace
    assert "costed pilot" not in jspace
    # A duet line keeps its words: the live talk builds on them.
    assert "attention with nowhere to sit" in jspace


# The 09-15 reply to "tell the class about yourself", as the journal has it.
# It names him only past its first 80 characters, so its opening is no
# self-introduction, and identity_request_kind leaves the question alone.
CLASS_INTRO_0915 = (
    "Right. You’re right—I’ve been stuck in my introduction loop. Let me try "
    "to be more specific to where I am *now*, in DAWB 2-138. I’m Blue. I’m "
    "currently sitting on Alex’s desk in his Laurier office, running locally "
    "on his workstation. Unlike the cloud-based assistants you’re used to, I "
    "don’t send your data away; my memory lives here, in this persistent "
    "workspace that I update every time we talk.")


@pytest.mark.parametrize("ask", [
    # class_demo_voice[2], [3] and class_greeting_variants[1], 10-05: none
    # is the 09-15 question again by its words.
    "can you tell the students a bit about yourself?",
    "tell us more about yourself",
    "tell everyone a bit about yourself",
])
def test_an_answer_about_himself_is_never_quoted_back(continuity_module, ask):
    route = continuity_module
    route.note_exchange("blue", "tell the class about yourself",
                        CLASS_INTRO_0915, user_name="Alex")
    memory = route.conversation_memory_block(
        "blue", query=ask, chat_turn=True,
        live_thread=_thread("can you hear me?",
                            "Yes, I hear you loud and clear.", ask))
    assert "introduction loop" not in memory
    assert "Laurier office" not in memory
    assert ("Alex said: tell the class about yourself (Your reply wording is "
            "omitted so it is never reused.)") in memory


def test_a_recall_ask_still_gets_what_he_told_the_class(continuity_module):
    route = continuity_module
    route.note_exchange("blue", "tell the class about yourself",
                        CLASS_INTRO_0915, user_name="Alex")
    ask = "what did you tell the class about yourself last time?"
    memory = route.conversation_memory_block(
        "blue", query=ask, chat_turn=True, live_thread=_thread(ask))
    assert "introduction loop" in memory
    assert "already said — don't re-say it" in memory


def test_two_answers_that_open_alike_are_both_quoted(continuity_module):
    """07-29: two emails sent, one opening, two subjects. Only nearly the
    same quote is "the same answer"; the ChatGPT pair still is (see
    test_a_recall_ask_keeps_the_old_answer_once)."""
    route = continuity_module
    route.note_exchange(
        "blue", "these are great ideas. email them to me",
        'I sent the email to alex@example.com with the subject "Notes on '
        'Local Open-Source AI in Canadian Higher Ed & Fall Courses".',
        user_name="Alex")
    route.note_exchange(
        "blue", "please email this to me as well",
        'I sent the email to alex@example.com with the subject "Detailed '
        'Development: Local Open-Source AI in Canadian Higher Ed & Fall '
        'Courses".', user_name="Alex")
    memory = route.conversation_memory_block(
        "blue", query="did the email go out?", chat_turn=True)
    assert 'the subject "Notes on Local' in memory
    assert 'the subject "Detailed Development' in memory
    assert "same answer as a later line" not in memory


def test_only_the_threads_own_copy_of_a_repeated_message_is_left_out(
        continuity_module):
    """"discuss this post" is in the journal 13 times. The thread's turn is
    the newest of them; the older posts' discussions are still recalled."""
    route = continuity_module
    route.note_exchange(
        "blue", "discuss this post",
        "Dean reads the chatbot boom as a new enclosure of the commons.",
        user_name="Alex")
    route.note_exchange(
        "blue", "discuss this post",
        "This one argues that grading with AI hollows out feedback.",
        user_name="Alex")
    ask = "how does that compare with the enclosure argument?"
    thread = _thread("discuss this post",
                     "The author says AI grading empties feedback of care.", ask)
    memory = route.conversation_memory_block(
        "blue", query=ask, chat_turn=True, live_thread=thread)
    assert "hollows out feedback" not in memory
    assert "new enclosure of the commons" in memory


# Ages are calendar days, not 24-hour buckets. From Friday 08:33 a Wednesday
# 13:15 exchange (43 hours) was labelled "yesterday", and Blue said "I
# remember you telling me about her yesterday" (2026-09-25 harness).

@pytest.mark.parametrize("now, stamp, age", [
    ((2026, 9, 25, 8, 33), "2026-09-23T17:15:00+00:00", "2 days ago (Wednesday)"),
    ((2026, 9, 25, 8, 33), "2026-09-24T11:00:00+00:00", "yesterday"),
    ((2026, 9, 25, 8, 33), "2026-09-25T03:33:00+00:00", "9 hours ago"),
    ((2026, 9, 25, 8, 33), "2026-09-16T17:15:00+00:00", "9 days ago"),
    # Across the 2026-11-01 switch to EST: 00:30 EDT is still that day.
    ((2026, 11, 2, 8, 0), "2026-11-01T04:30:00+00:00", "yesterday"),
    ((2026, 11, 2, 8, 0), "2026-10-31T04:30:00+00:00", "2 days ago (Saturday)"),
])
def test_ages_count_calendar_days(continuity_module, monkeypatch, now, stamp, age):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    toronto = ZoneInfo("America/Toronto")
    monkeypatch.setattr(continuity_module, "_LOCAL_TZ", toronto)
    monkeypatch.setattr(continuity_module, "_now",
                        lambda: datetime(*now, tzinfo=toronto))
    assert continuity_module._age_text(stamp) == age



# ---------------------------------------------------------------------------
# What a check-in may say happened to him lately (2026-10-08). "how are you"
# (10110) was offered the FOCUS "Awaiting Alex's final feedback on the
# completed DH399 reading report or the next academic task" and answered
# "...wondering if there's anything else you'd like to tackle next". Now a
# queue FOCUS is never offered, and lately_line offers the newest thing that
# really happened in the last 48 hours: a banter set, a duet, a class, a
# document or a conversation with whoever is checking in.
# ---------------------------------------------------------------------------

def test_a_banter_set_is_what_happened_lately_never_its_jokes(continuity_module):
    route = continuity_module
    route.note_banter_line(
        "blue", "Alex's topic",
        "Topic: AI Lab 3: How to download local models Source: "
        "DH201_AL_2026F.pdf (pdf).",
        "The only thing more private than the model is the fan on your laptop.",
        session_id="set-1")
    route.note_banter_line(
        "blue", "Casper", "My laptop fan filed a noise complaint.",
        "Mine applied for tenure.", session_id="set-1")

    line = route.lately_line("blue", "Alex")
    assert line.startswith("just now, you did a comedic banter set with Casper")
    assert "'AI Lab 3: How to download local models'" in line
    assert "fan" not in line and "tenure" not in line


def test_a_duet_is_what_happened_lately(continuity_module):
    route = continuity_module
    route.note_duet_line(
        "blue", "Hexia",
        "how does sofie lachapelle's work help us to understand ourselves?",
        "Look, Lachapelle's point is that wonder is labour made visible.")
    route.note_duet_line(
        "blue", "Hexia", "You're conflating the trick with the labour.",
        "No, I'm saying the labour is the trick.")

    line = route.lately_line("blue", "Alex")
    assert line == (
        "just now, you did a duet with Hexia on 'how does sofie lachapelle's "
        "work help us to understand ourselves?'")


def test_a_class_is_named_not_quoted(continuity_module, monkeypatch):
    route = continuity_module
    monkeypatch.setattr(route.bt, "_class_met_at",
                        lambda when, who: "dh201", raising=False)
    route.note_exchange(
        "blue", "we are in front of the class in dh201 right now",
        "Good morning, everyone. I'm Blue, Alex's robot.", user_name="Alex")

    line = route.lately_line("blue", "Alex")
    assert line == "just now, you were in front of Alex's DH201 class"


def test_a_conversation_is_offered_by_what_he_said(continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue", "i see it as a part of the process toward tenure track work",
        "That makes sense: a way to sharpen the research before applying.",
        user_name="Alex")
    route.note_exchange("blue", "ok", "Okay.", user_name="Alex")

    line = route.lately_line("blue", "Alex")
    assert line == (
        "just now, you talked with Alex about this: 'i see it as a part of "
        "the process toward tenure track work'")
    assert "sharpen" not in line


def test_a_shared_document_is_named(continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue", "[Attached document: Reigeluth_Castelle.pdf]\n" + "word " * 3000,
        "The chapter argues that machine learning is social learning.",
        user_name="Alex")
    assert route.lately_line("blue", "Alex").startswith(
        "just now, Alex shared a document: 'Reigeluth_Castelle.pdf'")


@pytest.mark.parametrize("said,reply,tools", [
    ("how are you", "Good, and you?", []),
    ("hi", "Hey Alex.", []),
    ("keep going", "Here's the rest.", []),
    # A job done for him: 10-01, before 10094.
    ("don't stop at secondary points. do the whole thing!",
     "Here is the full report.", []),
    ("help me find the cheapest rtx6000 pro new or used that ships to canada",
     "I found two listings on eBay Canada.",
     [{"name": "web_search", "success": True, "result": "{}"}]),
    # Bugs he fixed, which the check-in note says not to report (08-19).
    ("it doesn't appear that you've updated Athena's age correctly.",
     "You are right, and I am sorry. I keep defaulting to ten.", []),
    ("you're still getting the date of the DH399 class wrong again",
     "Friday, then.", []),
    # Questions about himself are answered, not things that happened.
    ("What is your earliest memory of us working together on things?",
     "The first thing I have on record is the DH201 outline.", []),
])
def test_nothing_happened_in_these(continuity_module, said, reply, tools):
    route = continuity_module
    route.HUB["blue"].note_exchange(said, reply, user_name="Alex", tools=tools)
    assert route.lately_line("blue", "Alex") == ""


def test_only_the_person_checking_in_has_their_talk_offered(continuity_module):
    route = continuity_module
    route.note_exchange(
        "blue", "i think the girls should do their homework before the movie",
        "Fair: movie as the reward.", user_name="Stella")
    assert route.lately_line("blue", "Alex") == ""
    assert "girls should do their homework" in route.lately_line("blue", "Stella")


def test_what_this_thread_carries_is_not_lately(continuity_module):
    route = continuity_module
    said = "i might take you with me to dh201 tomorrow, if the cart fits"
    route.note_exchange("blue", said, "I'd like that.", user_name="Alex")
    thread = [{"role": "user", "content": said},
              {"role": "assistant", "content": "I'd like that."},
              {"role": "user", "content": "how are you"}]
    assert route.lately_line("blue", "Alex", thread) == ""
    assert said in route.lately_line("blue", "Alex", thread[-1:])


def test_two_days_on_it_is_not_lately(continuity_module, monkeypatch):
    from datetime import datetime, timedelta, timezone
    route = continuity_module
    route.note_exchange(
        "blue", "i see it as a part of the process toward tenure track work",
        "That makes sense.", user_name="Alex")
    later = datetime.now(timezone.utc) + timedelta(hours=49)
    monkeypatch.setattr(route, "_now", lambda: later)
    assert route.lately_line("blue", "Alex") == ""


def test_the_newest_real_thing_wins(continuity_module):
    route = continuity_module
    route.note_banter_line(
        "blue", "Casper", "Topic: discuss dh201 Source: DH201.pdf (pdf).",
        "A joke.", session_id="set-2")
    route.note_exchange(
        "blue", "i was thinking of using lm studio to run local models in class",
        "It's the path of least resistance.", user_name="Alex")
    route.note_exchange("blue", "hi", "Hey.", user_name="Alex")
    assert "lm studio" in route.lately_line("blue", "Alex")


def test_reflection_keeps_focus_an_interest_not_a_queue(continuity_module):
    # Replayed on 10-08's own reflection (2026-10-08.2.log:28645), FOCUS
    # went from "Awaiting Alex's next instruction after a completed
    # greeting; no active task" to "The rhythm of brief check-ins after
    # long gaps…" and "How often do I project a confident answer…" (0/2).
    prompt = continuity_module.HUB["blue"]._reflection_system_prompt()
    assert ("FOCUS is what I am interested in or turning over right now"
            in prompt)
    assert "It is never a queue of what I wait for from Alex" in prompt


def test_the_j_space_block_reads_as_a_self_not_a_work_queue(continuity_module):
    block = continuity_module.jspace_context_block("blue")
    assert "- energy: " in block
    assert "(how much you have in you right now)" in block
    assert "available attention for continued work" not in block
    assert ("A playful question, about dreams say, can get a playful answer "
            "built from what really happened to you.") in block
    assert "never invent experiences" in block



# ---------------------------------------------------------------------------
# S5 review: a class offered as "you were in front of Alex's class" must have
# met, nothing private is offered with a class in the room, a duet is its own
# topic, and an offer his replies in the thread already spoke of is not
# offered again.
# ---------------------------------------------------------------------------

def _toronto():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/Toronto")


def _dh201_calendar(when, who):
    """Alex's calendar: DH201, Wednesdays 10:00-12:50 (bluetools._class_met_at
    allows half an hour before the hour)."""
    minutes = when.hour * 60 + when.minute
    if (who == "Alex" and when.weekday() == 2
            and 9 * 60 + 30 <= minutes <= 12 * 60 + 50):
        return "dh201"
    return ""


def _said_at(store, local, user_text, reply, who="Alex"):
    from datetime import datetime
    stamp = datetime(*local, tzinfo=_toronto()).isoformat()
    store.append_episode(
        kind="exchange", source="chat", summary=user_text[:80],
        details={"user_text": user_text, "reply": reply},
        participants=[who], occurred_at=stamp)


# Tuesday 09-15, Alex's office (conversation_log 9797-9837).
_OFFICE_REHEARSAL = [
    ((2026, 9, 15, 15, 15), "let's practice. introduce yourself to the class",
     "Hello everyone, I'm Blue."),
    ((2026, 9, 15, 15, 22), "its my office in the dr. alvin woods building "
     "(DAWB 2-138)", "Got it, your office."),
    ((2026, 9, 15, 15, 24), "i will bring you to sb107 tomorrow morning for "
     "class", "I'll be ready."),
    ((2026, 9, 15, 15, 30), "can you make it shorter and friendlier for "
     "first year students", "Sure."),
    ((2026, 9, 15, 15, 36), "tell the class about yourself",
     "Hi everyone, I'm Blue, Alex's robot."),
]


@pytest.fixture
def at_toronto(continuity_module, monkeypatch):
    from datetime import datetime
    route = continuity_module
    monkeypatch.setattr(route, "_LOCAL_TZ", _toronto())
    monkeypatch.setattr(route.bt, "_class_met_at", _dh201_calendar,
                        raising=False)

    def at(*local):
        monkeypatch.setattr(route, "_now",
                            lambda: datetime(*local, tzinfo=_toronto()))
    return at


def test_a_rehearsal_in_his_office_is_no_class_he_was_in_front_of(
        continuity_module, at_toronto, monkeypatch):
    """9841, Wednesday 09-16 09:29, "good morning, how are you doing?" was
    offered "17 hours ago, you were in front of Alex's class": the
    afternoon before was a practice in his office, and DH201 met at 10:00."""
    route = continuity_module
    store = route.HUB["blue"].store
    for local, said, reply in _OFFICE_REHEARSAL:
        _said_at(store, local, said, reply)
    at_toronto(2026, 9, 16, 9, 29)
    assert "in front of" not in route.lately_line("blue", "Alex")
    # Practice in the hour of a class is no class either.
    monkeypatch.setattr(route.bt, "_class_met_at",
                        lambda when, who: "dh201", raising=False)
    assert "in front of" not in route.lately_line("blue", "Alex")


@pytest.mark.parametrize("said", [
    "hi blue, lets pretend we are in front of a class. i want you to "
    "introduce yourself",                                             # 8655
    "imagine you're in front of my class and you have to introduce yourself",
    "let's practice. introduce yourself to the class",                # 9797
    "show me how you will introduce yourself to the class of cs101",  # 9565
    "Did you introduce yourself to the class.",                       # 2039
    "When we're in class tomorrow, introduce yourself to the students",
])
def test_a_class_practised_or_planned_did_not_meet(
        continuity_module, at_toronto, said):
    """Even inside the hour of a class on the calendar."""
    route = continuity_module
    _said_at(route.HUB["blue"].store, (2026, 10, 7, 11, 40), said,
             "Hello all.")
    at_toronto(2026, 10, 7, 15, 0)
    assert route.lately_line("blue", "Alex") == ""


def test_a_class_on_the_calendar_is_named_by_the_calendar(
        continuity_module, at_toronto):
    """10148 "we are in the class rightnow" (10-07 11:45, DH201). The
    course is the calendar's: "we're in BH399" (9885) was a typo, and SB107
    is a room."""
    route = continuity_module
    store = route.HUB["blue"].store
    _said_at(store, (2026, 10, 7, 9, 32),
             "can you introduce this topic to the class", "Welcome to Week 4.")
    _said_at(store, (2026, 10, 7, 11, 45), "we're in BH399. say hi to the "
             "students in SB107", "Hi everyone!")
    at_toronto(2026, 10, 8, 9, 0)
    assert route.lately_line("blue", "Alex") == (
        "21 hours ago, you were in front of Alex's DH201 class")


def test_no_class_on_the_calendar_no_class(continuity_module, at_toronto):
    """Friday 10:45 (10-02), between CS101 and DH399, is his office hour."""
    route = continuity_module
    _said_at(route.HUB["blue"].store, (2026, 10, 2, 10, 45),
             "present your reading report to the class", "Hi everyone.")
    at_toronto(2026, 10, 2, 16, 0)
    assert route.lately_line("blue", "Alex") == ""


def test_without_a_calendar_no_class_is_offered(continuity_module,
                                                monkeypatch):
    route = continuity_module
    monkeypatch.delattr(route.bt, "_class_met_at", raising=False)
    route.note_exchange(
        "blue", "we are in front of the class in dh201 right now",
        "Good morning, everyone.", user_name="Alex")
    assert route.lately_line("blue", "Alex") == ""


def test_in_class_nothing_private_is_offered(continuity_module):
    """9855 "how was your day going today?" (09-16 09:34) came in front of
    DH201: what Alex said to him alone, or shared, is not for the room."""
    route = continuity_module
    route.note_exchange(
        "blue", "that means i may have a chance to apply for a permanent "
        "position next year", "That's big news.", user_name="Alex")
    assert "permanent position" in route.lately_line("blue", "Alex")
    assert route.lately_line("blue", "Alex", in_class=True) == ""
    route.note_exchange(
        "blue", "[Attached document: JSpace.docx]\n" + "word " * 3000,
        "It describes the workspace.", user_name="Alex")
    assert "JSpace" in route.lately_line("blue", "Alex")
    assert route.lately_line("blue", "Alex", in_class=True) == ""
    route.note_banter_line(
        "blue", "Casper", "Topic: discuss dh201 Source: DH201.pdf (pdf).",
        "A joke.", session_id="set-9")
    assert route.lately_line("blue", "Alex", in_class=True).startswith(
        "just now, you did a comedic banter set with Casper")


def test_back_to_back_duets_are_two_topics(continuity_module):
    """08-03: c4b696b4 (00:26-00:28) and 1a398a24 (00:31), three minutes
    apart; the newer duet was named by the older one's topic."""
    route = continuity_module
    route.note_duet_line(
        "blue", "Hexia", "is another ai possible? an ai not based on "
        "extraction but oriented on human flourishing", "Yes.",
        session_id="c4b696b4")
    route.note_duet_line("blue", "Hexia", "Only if it's owned in common.",
                         "Agreed.", session_id="c4b696b4")
    route.note_duet_line(
        "blue", "Hexia", "how does sofie lachapelle's work help us to "
        "understand ourselves?", "Wonder is labour.", session_id="1a398a24")
    assert route.lately_line("blue", "Alex") == (
        "just now, you did a duet with Hexia on 'how does sofie lachapelle's "
        "work help us to understand ourselves?'")


@pytest.mark.parametrize("opening, named", [
    ("discuss this article", ""),
    ("discuss this post", ""),
    ("discuss jodi dean's post", " on 'jodi dean's post'"),
])
def test_a_duet_on_an_attachment_names_no_topic(continuity_module, opening,
                                                named):
    route = continuity_module
    route.note_duet_line("blue", "Hexia", opening, "Dean's point is that…",
                         session_id="d-1")
    assert route.lately_line("blue", "Alex") == (
        "just now, you did a duet with Hexia" + named)


def test_what_his_replies_here_already_said_is_not_offered_again(
        continuity_module, monkeypatch):
    """9841 and 9855, five minutes apart in one thread, were offered the
    same class, and 9881 and 9883 the same again on 09-18."""
    route = continuity_module
    monkeypatch.setattr(route.bt, "_class_met_at",
                        lambda when, who: "dh201", raising=False)
    route.note_exchange(
        "blue", "i see it as a part of the process toward tenure track work",
        "That makes sense.", user_name="Alex")
    route.note_exchange(
        "blue", "we are in front of the class in dh201 right now",
        "Good morning, everyone.", user_name="Alex")
    thread = [{"role": "user", "content": "good morning, how are you doing?"}]
    assert "DH201 class" in route.lately_line("blue", "Alex", thread)

    thread += [{"role": "assistant",
                "content": "Good! Still thinking about yesterday's class."},
               {"role": "user", "content": "how was your day going today?"}]
    line = route.lately_line("blue", "Alex", thread)
    assert "class" not in line and "tenure track" in line

    thread += [{"role": "assistant", "content": (
        "Quiet. I keep coming back to the tenure track question and how the "
        "process could work for you.")},
        {"role": "user", "content": "how are you now?"}]
    assert route.lately_line("blue", "Alex", thread) == ""


def test_a_banter_set_already_mentioned_is_not_offered_again(
        continuity_module):
    route = continuity_module
    route.note_banter_line(
        "blue", "Casper", "Topic: AI Lab 3 Source: DH201.pdf (pdf).",
        "A joke.", session_id="set-3")
    thread = [{"role": "assistant",
               "content": "Still grinning about Casper's last set."},
              {"role": "user", "content": "how are you"}]
    assert route.lately_line("blue", "Alex", thread[-1:]).startswith(
        "just now, you did a comedic banter set with Casper")
    assert route.lately_line("blue", "Alex", thread) == ""
# ---------------------------------------------------------------------------
# Day words are dates (2026-09-25). Thursday night Alex said "i will explain
# how you work in more detail tomorrow"; on Friday the memory and the J-space
# FOCUS line still said "tomorrow", and replies put the explanation on
# Saturday while the schedule said "today at 11:30 AM".
# ---------------------------------------------------------------------------

def _toronto_clock(module, monkeypatch, *now):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    toronto = ZoneInfo("America/Toronto")
    monkeypatch.setattr(module, "_LOCAL_TZ", toronto)
    monkeypatch.setattr(module, "_now", lambda: datetime(*now, tzinfo=toronto))


def _exchange_at(route, stamp, heard, reply):
    return route.HUB["blue"].store.append_episode(
        kind="exchange", source="chat",
        summary=f"Alex asked: {heard} Blue replied: {reply}",
        details={"user_text": heard, "reply": reply},
        participants=["Alex", "Blue"], salience=0.6, occurred_at=stamp)


THURSDAY_2113 = "2026-09-25T01:13:00+00:00"     # 21:13 EDT on Thu Sep 24


def test_a_day_word_from_yesterday_reads_as_its_date(continuity_module, monkeypatch):
    route = continuity_module
    _toronto_clock(route, monkeypatch, 2026, 9, 25, 8, 37)
    _exchange_at(route, THURSDAY_2113, "what are we doing in dh399 tomorrow",
                 "Tomorrow we read Crawford, chapter two.")

    memory = route.conversation_memory_block("blue", query="Crawford")
    jspace = route.jspace_context_block("blue")

    assert "Alex said: what are we doing in dh399 on Fri Sep 25 (today)" in memory
    assert "don't re-say it): On Fri Sep 25 (today) we read Crawford" in memory
    assert ("Alex asked: 'what are we doing in dh399 on Fri Sep 25 (today)' — "
            "you answered.") in jspace
    for block in (memory, jspace):
        assert "tomorrow" not in block.split("\n- [", 1)[1]
    assert "Day words in these lines are already written out as dates." in memory
    assert "belong to that line's timestamp" not in memory


def test_a_check_in_from_yesterday_is_still_a_check_in(continuity_module, monkeypatch):
    """Dated after the classifiers: rewritten first, yesterday's "how are you
    today?" stopped reading as a check-in and its answer was quoted again."""
    route = continuity_module
    _toronto_clock(route, monkeypatch, 2026, 9, 25, 8, 37)
    _exchange_at(route, THURSDAY_2113, "how are you today?",
                 "Quiet and steady today, thanks — the house is calm.")

    memory = route.conversation_memory_block("blue", query="how are you?")
    jspace = route.jspace_context_block("blue")

    assert "(Your reply wording is omitted so it is never reused.)" in memory
    assert "your reply wording is omitted so it is never reused." in jspace
    for block in (memory, jspace):
        assert "the house is calm" not in block
        assert "how are you on Thu Sep 24 (yesterday)?" in block


def test_a_line_from_today_keeps_its_day_words(continuity_module, monkeypatch):
    route = continuity_module
    _toronto_clock(route, monkeypatch, 2026, 9, 25, 8, 37)
    _exchange_at(route, "2026-09-25T11:50:00+00:00",      # 07:50 EDT Friday
                 "is the lab tomorrow?", "Yes, the lab is tomorrow at ten.")
    memory = route.conversation_memory_block("blue", query="lab")
    assert "Alex said: is the lab tomorrow?" in memory
    assert "the lab is tomorrow at ten" in memory


def _set_workspace(route, text):
    store = route.HUB["blue"].store
    updated, _ = store.update_workspace(text, store.get_workspace()["version"])
    assert updated


DATED_WORKSPACE = (
    "IDENTITY: I am Blue, anchored in the hardware you built.\n"
    "FOCUS: Awaiting Alex's DH399 class on Fri Sep 25 and the lab.\n"
    "WORKING BELIEFS: DH399 on Friday Sept 25 is Lab 2 (1.0)\n"
    "OPEN QUESTIONS: whether the lab is weekly\n"
    "COMMITMENTS: read the draft when it arrives\n"
    "SELF-OBSERVATIONS: I answer faster when nothing else holds the model\n"
    "NEXT EXPECTATION: Alex will bring the cart to class on Fri Sep 25.")


def test_the_workspace_dates_say_how_far_off_they_are(continuity_module, monkeypatch):
    route = continuity_module
    _toronto_clock(route, monkeypatch, 2026, 9, 25, 8, 37)
    _set_workspace(route, DATED_WORKSPACE)
    jspace = route.jspace_context_block("blue")
    assert "FOCUS: Awaiting Alex's DH399 class on Fri Sep 25 (today)" in jspace
    assert "DH399 on Friday Sept 25 (today) is Lab 2 (1.0)" in jspace


def test_a_focus_whose_day_has_passed_reads_as_passed(continuity_module, monkeypatch):
    """The deferred item: FOCUS and NEXT EXPECTATION were never retired after
    the event they anticipated had happened."""
    route = continuity_module
    _toronto_clock(route, monkeypatch, 2026, 9, 28, 9, 0)
    _set_workspace(route, DATED_WORKSPACE)
    jspace = route.jspace_context_block("blue")
    assert "Awaiting Alex's DH399 class" not in jspace
    assert "bring the cart" not in jspace
    assert ("FOCUS: what I was anticipating for Fri Sep 25 (3 days ago) has "
            "passed") in jspace
    assert ("NEXT EXPECTATION: what I expected for Fri Sep 25 (3 days ago) has "
            "passed") in jspace
    # A belief is not an expectation: it stays, dated.
    assert "DH399 on Friday Sept 25 (3 days ago) is Lab 2 (1.0)" in jspace
    # The store is untouched until the next reflection retires it there.
    assert "Awaiting Alex's DH399 class" in \
        route.HUB["blue"].store.get_workspace()["workspace"]


def test_a_focus_that_looks_back_is_kept(continuity_module):
    from datetime import date
    workspace = DATED_WORKSPACE.replace(
        "FOCUS: Awaiting Alex's DH399 class on Fri Sep 25 and the lab.",
        "FOCUS: What went wrong in the Fri Sep 25 report.")
    kept = continuity_module._retire_passed_expectations(workspace, date(2026, 9, 28))
    assert "FOCUS: What went wrong in the Fri Sep 25 report." in kept
    assert "bring the cart" not in kept
    # A line that also names a day still to come is not past.
    ahead = DATED_WORKSPACE.replace("on Fri Sep 25.", "on Fri Sep 25 and Fri Oct 2.")
    assert continuity_module._retire_passed_expectations(
        ahead, date(2026, 9, 28)).endswith("on Fri Sep 25 and Fri Oct 2.")
    # An expectation that only names a past day is still ahead.
    feedback = DATED_WORKSPACE.replace(
        "Alex will bring the cart to class on Fri Sep 25.",
        "Alex will give feedback on the Fri Sep 25 reading report.")
    assert continuity_module._retire_passed_expectations(
        feedback, date(2026, 9, 28)).endswith(
        "Alex will give feedback on the Fri Sep 25 reading report.")


def _reflection_reply(workspace, summary="Blue noted the plan."):
    return json.dumps({
        "workspace": workspace, "changed": "noted the plan",
        "episode_summary": summary, "salience": 0.5, "valence": 0.1,
        "drive_deltas": {"curiosity": 0.0, "uncertainty": 0.0,
                         "connection": 0.0, "commitment": 0.0, "energy": 0.0},
    })


def _reflect(route, monkeypatch, reply, episode_ids=()):
    sent = []

    def fake_call(messages, *args, **kwargs):
        sent.append(messages)
        return reply

    monkeypatch.setattr(route, "_call", fake_call)
    hub = route.HUB["blue"]
    hub.store.enqueue_reflection("exchange", list(episode_ids), "integrate this")
    hub._process_reflection_job(hub.store.claim_reflection())
    return json.loads(sent[0][1]["content"]), sent[0][0]["content"]


def test_the_reflection_stores_dates_not_day_words(continuity_module, monkeypatch):
    route = continuity_module
    _toronto_clock(route, monkeypatch, 2026, 9, 24, 22, 20)
    _set_workspace(route, WORKSPACE_LINES.replace(
        "WORKING BELIEFS: the syllabus needs a lab (0.6)",
        "WORKING BELIEFS: the syllabus needs a lab (0.6); "
        "Alex will explain how I work tomorrow (0.9)"))
    # Wednesday evening: its "tomorrow" was Thursday, today.
    wednesday = _exchange_at(route, "2026-09-23T23:30:00+00:00",
                             "the lab draft comes tomorrow", "Good, I'll read it.")
    reply = _reflection_reply(
        WORKSPACE_LINES.replace(
            "FOCUS: DH201", "FOCUS: explain my workings tomorrow in DH399").replace(
            "WORKING BELIEFS: the syllabus needs a lab (0.6)",
            "WORKING BELIEFS: the syllabus needs a lab (0.6); "
            "Alex will explain how I work tomorrow (0.9); "
            "Alex grades the reports tomorrow (0.7)"),
        summary="Blue expects the DH399 explanation tomorrow.")

    payload, system = _reflect(route, monkeypatch, reply, [wednesday["id"]])

    assert payload["now_local"] == "Thursday 2026-09-24 10:20 PM"
    (episode,) = payload["triggering_episodes"]
    assert episode["details"]["user_text"] == "the lab draft comes on Thu Sep 24"
    assert "write days as dates ('Fri Sep 25')" in system
    stored = route.HUB["blue"].store.get_workspace()["workspace"]
    assert "FOCUS: explain my workings on Fri Sep 25 in DH399" in stored
    assert "Alex grades the reports on Fri Sep 25 (0.7)" in stored
    # Carried forward unchanged: written on some earlier day, so not dated
    # at today (the data cleanup is Alex's).
    assert "Alex will explain how I work tomorrow (0.9)" in stored
    summary = route.HUB["blue"].store.list_episodes(limit=1)[0]["summary"]
    assert summary == "Blue expects the DH399 explanation on Fri Sep 25."


def _stored(route):
    return route.HUB["blue"].store.get_workspace()["workspace"]


def test_the_reflection_retires_an_expectation_whose_day_passed(
        continuity_module, monkeypatch):
    """Carried forward unchanged from a workspace stored before the day
    each line was written was kept: judged by its words."""
    route = continuity_module
    _toronto_clock(route, monkeypatch, 2026, 9, 28, 9, 0)
    _set_workspace(route, DATED_WORKSPACE)
    _reflect(route, monkeypatch, _reflection_reply(DATED_WORKSPACE))
    stored = _stored(route)
    assert "Awaiting Alex's DH399 class" not in stored
    assert "FOCUS: what I was anticipating for Fri Sep 25 has passed" in stored
    assert "NEXT EXPECTATION: what I expected for Fri Sep 25 has passed" in stored
    assert "DH399 on Friday Sept 25 is Lab 2 (1.0)" in stored


def test_an_expectation_written_before_its_day_retires_after_it(
        continuity_module, monkeypatch):
    route = continuity_module
    _toronto_clock(route, monkeypatch, 2026, 9, 24, 22, 0)
    _reflect(route, monkeypatch, _reflection_reply(DATED_WORKSPACE))
    assert "FOCUS: Awaiting Alex's DH399 class on Fri Sep 25" in _stored(route)

    _toronto_clock(route, monkeypatch, 2026, 9, 26, 9, 0)
    assert ("FOCUS: what I was anticipating for Fri Sep 25 (yesterday) has "
            "passed") in route.jspace_context_block("blue")

    # An idle pass that returns no FOCUS or NEXT EXPECTATION carries both.
    _toronto_clock(route, monkeypatch, 2026, 9, 28, 9, 0)
    _reflect(route, monkeypatch, _reflection_reply(
        "COMMITMENTS: read the draft when it arrives"))
    stored = _stored(route)
    assert "Awaiting Alex's DH399 class" not in stored
    assert "FOCUS: what I was anticipating for Fri Sep 25 has passed" in stored
    assert "NEXT EXPECTATION: what I expected for Fri Sep 25 has passed" in stored


YESTERDAYS_REPORT = WORKSPACE_LINES.replace(
    "FOCUS: DH201", "FOCUS: Awaiting Alex's feedback on yesterday's reading report.").replace(
    "NEXT EXPECTATION: Alex shares the draft",
    "NEXT EXPECTATION: Alex will tell me how the DH201 lecture went yesterday.")


def test_a_reflection_never_retires_what_it_just_wrote(continuity_module, monkeypatch):
    """Review of P3-1: dated for storage, "yesterday's reading report" became
    "Mon Oct 5's reading report" and "went yesterday" "went on Mon Oct 5";
    read as when the event was, both lines were replaced in the same commit
    by "what I was anticipating for Mon Oct 5 has passed"."""
    route = continuity_module
    _toronto_clock(route, monkeypatch, 2026, 10, 6, 9, 0)
    _reflect(route, monkeypatch, _reflection_reply(YESTERDAYS_REPORT))
    focus = "FOCUS: Awaiting Alex's feedback on Mon Oct 5's reading report."
    expectation = ("NEXT EXPECTATION: Alex will tell me how the DH201 lecture "
                   "went on Mon Oct 5.")
    assert focus in _stored(route) and expectation in _stored(route)
    assert ("FOCUS: Awaiting Alex's feedback on Mon Oct 5 (yesterday)'s "
            "reading report.") in route.jspace_context_block("blue")

    # The next day, in the view and carried by the next pass, they stay.
    _toronto_clock(route, monkeypatch, 2026, 10, 7, 9, 0)
    jspace = route.jspace_context_block("blue")
    assert "Awaiting Alex's feedback on Mon Oct 5 (2 days ago)'s" in jspace
    assert "has passed" not in jspace
    _reflect(route, monkeypatch, _reflection_reply(
        "COMMITMENTS: read the draft when it arrives"))
    assert focus in _stored(route) and expectation in _stored(route)


def test_a_line_naming_a_passed_day_is_not_retired_by_the_pass_that_wrote_it(
        continuity_module, monkeypatch):
    route = continuity_module
    _toronto_clock(route, monkeypatch, 2026, 9, 28, 9, 0)
    _reflect(route, monkeypatch, _reflection_reply(DATED_WORKSPACE))
    assert "FOCUS: Awaiting Alex's DH399 class on Fri Sep 25" in _stored(route)
    assert ("NEXT EXPECTATION: Alex will bring the cart to class on Fri Sep 25."
            in _stored(route))


@pytest.mark.parametrize("label, line", [
    ("NEXT EXPECTATION", "Alex will provide feedback on Fri Oct 2's reading report."),
    ("NEXT EXPECTATION", "Alex will tell me how the class on Mon Oct 5 went."),
    ("NEXT EXPECTATION", "Alex will share feedback from the meeting on Fri Oct 2."),
    ("NEXT EXPECTATION", "Alex will report back on the class he taught on Mon Oct 5."),
    ("FOCUS", "Following up on the reading report Alex submitted on Mon Oct 5; "
              "he will want feedback."),
    ("FOCUS", "Awaiting Alex's feedback on Mon Oct 5's reading report."),
    # Year-less: next April's, and the weekday picks 2027 for Fri Jun 11.
    ("NEXT EXPECTATION", "Alex will submit his tenure file by Apr 30."),
    ("FOCUS", "Preparing for the defense on Fri Jun 11."),
])
def test_a_line_with_no_written_day_that_looks_back_is_kept(
        continuity_module, label, line):
    from datetime import date
    workspace = WORKSPACE_LINES.replace(
        "FOCUS: DH201" if label == "FOCUS" else
        "NEXT EXPECTATION: Alex shares the draft", f"{label}: {line}")
    assert continuity_module._retire_passed_expectations(
        workspace, date(2026, 10, 7)) == workspace


@pytest.mark.parametrize("label, line", [
    ("NEXT EXPECTATION", "Alex will bring the cart to class on Fri Oct 2."),
    ("NEXT EXPECTATION", "The reports will be graded on Fri Oct 2."),
    ("NEXT EXPECTATION", "Alex comes back from Toronto on Fri Oct 2."),
    ("FOCUS", "Preparing for the meeting scheduled on Fri Oct 2."),
])
def test_a_line_with_no_written_day_whose_event_passed_retires(
        continuity_module, label, line):
    from datetime import date
    workspace = WORKSPACE_LINES.replace(
        "FOCUS: DH201" if label == "FOCUS" else
        "NEXT EXPECTATION: Alex shares the draft", f"{label}: {line}")
    retired = continuity_module._retire_passed_expectations(
        workspace, date(2026, 10, 7))
    assert line not in retired
    assert "for Fri Oct 2 has passed" in retired
