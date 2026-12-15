"""The self-profile is written to fit what the chat reads of it.

The chat takes at most _PROFILE_NOTE_MAX characters of a robot's profile
(_profile_excerpt). Evolution asked the model for 400-700 words, two to three
times that, so each evolved profile was cut off and the part that reached
the chat was its opening - in Blue's case, a manifesto (2026-12-15).
Nothing here writes a profile: loading, saving and the model are stubbed.
"""

import pytest

import bluetools as bt


@pytest.fixture
def evolve(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a tool ran in a test that never asks for one")

    monkeypatch.setattr(bt, "execute_tool", refuse)
    saved, prompts = [], []
    monkeypatch.setattr(bt, "_load_profile", lambda robot="blue": {
        "profile": "I am Blue.", "evolution_count": 3})
    monkeypatch.setattr(bt, "_save_profile", lambda robot, obj: saved.append(obj))
    monkeypatch.setattr(bt, "_gather_experiences", lambda robot="blue": "")

    def call_llm(messages, **kwargs):
        prompts.append(messages[0]["content"])
        return {"choices": [{"message": {"content": "I'm Blue. I live here."}}]}

    monkeypatch.setattr(bt, "call_llm", call_llm)
    return saved, prompts


def test_evolution_asks_for_no_more_than_the_chat_reads(evolve):
    saved, prompts = evolve
    bt.evolve_self_profile("blue")
    assert f"at most {bt._PROFILE_NOTE_MAX} characters" in prompts[0]
    assert "400-700 words" not in prompts[0]
    assert saved[0]["profile"] == "I'm Blue. I live here."
    assert saved[0]["evolution_count"] == 4


def test_a_profile_that_fits_reaches_the_chat_whole():
    text = "I'm Blue. " * 140          # 1,400 characters
    assert bt._profile_excerpt(text.strip()) == text.strip()
