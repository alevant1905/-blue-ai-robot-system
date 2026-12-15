"""The .ocf short-term window (blue_ocf.py): what compaction keeps and drops.

The Ohbot app sends the whole .ocf with every prompt, so this file decides
what Blue sees of the last few conversations. Every test here works on text
or on files in tmp_path; BLUE_OCF_DIR/BLUE_OCF_PATH always point there, so
the real conversation folder is never read or written.
"""

import os
import xml.etree.ElementTree as ET

import pytest

import blue_ocf as ocf


@pytest.fixture(autouse=True)
def small_window(monkeypatch, tmp_path):
    monkeypatch.setattr(ocf, "KEEP_TAIL", 3)
    monkeypatch.setattr(ocf, "MAX_CHARS", 100_000)
    monkeypatch.setenv("BLUE_OCF_DIR", str(tmp_path))
    monkeypatch.delenv("BLUE_OCF_PATH", raising=False)
    monkeypatch.setattr(ocf, "_last_compaction", 0.0)


def convo(user, assistant):
    return (f"<Conversation><UserContent>{user}</UserContent>"
            f"<AssistantContent>{assistant}</AssistantContent></Conversation>")


def ocf_text(*pairs):
    body = "".join("\n    " + convo(u, a) for u, a in pairs)
    return ('<?xml version="1.0" encoding="utf-8"?>\n<OhbotConversation>'
            f"<ConversationList>{body}\n  </ConversationList></OhbotConversation>")


def users(text):
    return [c.findtext("UserContent") for c in ET.fromstring(text).iter("Conversation")]


RECENT = [("what is on today", "Your class at 2."),
          ("and tomorrow", "Nothing booked."),
          ("thanks", "Any time.")]


def test_a_short_file_is_left_exactly_as_it_is():
    raw = ocf_text(*RECENT)
    new, stats = ocf.compact_ocf_text(raw)
    assert new == raw and stats["original"] == 3


def test_noise_goes_and_the_recent_tail_stays_word_for_word():
    raw = ocf_text(
        ("tell me about the syllabus", "I'm having trouble connecting right now."),
        ("hello there blue, how are you doing today", "Good, thanks!"),
        ("can you hear me ok", "Yes."),
        ("who wrote the reading for week 3", "Reigeluth, on instructional design."),
        ("anything", "[System: the model is not loaded]"),
        *RECENT)
    new, stats = ocf.compact_ocf_text(raw)
    assert users(new) == ["who wrote the reading for week 3"] + [u for u, _ in RECENT]
    assert stats["dropped_failure"] == 2 and stats["dropped_greeting"] == 2
    for block in (convo(u, a) for u, a in RECENT):
        assert block in new
    ET.fromstring(new)


def test_a_greeting_with_a_real_question_in_it_is_kept():
    assert ocf._is_greeting_only("hey blue how are you")
    assert not ocf._is_greeting_only("hey blue, can you set a reminder for 5pm")


def test_of_two_identical_exchanges_the_older_copy_goes():
    raw = ocf_text(("who teaches week three", "Dr. Reigeluth does."), ("filler question one", "x"),
                   ("who teaches week three", "Dr. Reigeluth does."), *RECENT)
    new, stats = ocf.compact_ocf_text(raw)
    assert users(new).count("who teaches week three") == 1 and stats["dropped_duplicate"] == 1


def test_a_long_answer_repeated_to_new_wording_counts_as_a_duplicate():
    intro = "I am Blue, a small robot who lives with the family. " * 6
    raw = ocf_text(("tell me who you are", intro), ("introduce yourself please", intro), *RECENT)
    new, stats = ocf.compact_ocf_text(raw)
    assert len(users(new)) == 1 + len(RECENT)      # one copy of the introduction
    assert stats["dropped_duplicate"] == 1


def test_an_older_copy_of_something_in_the_tail_goes():
    raw = ocf_text(RECENT[2], ("a real question", "a real answer"), *RECENT)
    new, _ = ocf.compact_ocf_text(raw)
    assert users(new) == ["a real question"] + [u for u, _ in RECENT]


def test_the_budget_keeps_the_newest_of_the_older_conversations(monkeypatch):
    older = [(f"question number {i}", f"answer number {i} " + "x" * 200) for i in range(6)]
    raw = ocf_text(*older, *RECENT)
    tail_chars = sum(len(convo(u, a)) for u, a in RECENT)
    monkeypatch.setattr(ocf, "MAX_CHARS", tail_chars + 2 * len(convo(*older[0])) + 5)
    new, stats = ocf.compact_ocf_text(raw)
    assert users(new) == ["question number 4", "question number 5"] + [u for u, _ in RECENT]
    assert stats["dropped_cap"] == 4


def test_the_tail_is_kept_even_over_budget(monkeypatch):
    monkeypatch.setattr(ocf, "MAX_CHARS", 10)
    raw = ocf_text(("old one", "old answer"), *RECENT)
    new, _ = ocf.compact_ocf_text(raw)
    assert users(new) == [u for u, _ in RECENT]


def test_text_that_is_not_an_ocf_is_not_touched():
    for raw in ("", "<OhbotConversation/>", "</ConversationList><ConversationList>"):
        assert ocf.compact_ocf_text(raw)[0] == raw


# --- the file on disk -------------------------------------------------------

def noisy_file(tmp_path, name="talk.ocf", bom=True):
    raw = ocf_text(*[("can you hear me", "Yes.")] * 4, *RECENT)
    path = tmp_path / name
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + raw.encode("utf-8"))
    return path, raw


def test_compacting_a_file_keeps_its_bom_and_leaves_a_backup(tmp_path):
    path, raw = noisy_file(tmp_path)
    stats = ocf.compact_ocf_file(str(path))
    assert stats["status"] == "ok" and stats["kept"] == 3
    data = path.read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")
    assert users(data.decode("utf-8-sig")) == [u for u, _ in RECENT]
    assert (tmp_path / "talk.ocf.autobackup").read_bytes().decode("utf-8-sig") == raw
    assert not list(tmp_path.glob("*.ocftmp"))


def test_a_file_with_nothing_to_drop_is_not_rewritten(tmp_path):
    path = tmp_path / "short.ocf"
    path.write_text(ocf_text(*RECENT), encoding="utf-8")
    assert ocf.compact_ocf_file(str(path))["status"] == "noop"
    assert not (tmp_path / "short.ocf.autobackup").exists()


def test_a_write_by_the_ohbot_app_mid_compaction_wins(tmp_path, monkeypatch):
    path, raw = noisy_file(tmp_path)
    times = iter([100.0, 200.0])
    monkeypatch.setattr(ocf.os.path, "getmtime", lambda p: next(times))
    assert ocf.compact_ocf_file(str(path))["status"] == "skipped_concurrent_write"
    assert path.read_bytes().decode("utf-8-sig") == raw


def test_no_file_is_reported_not_raised(tmp_path):
    assert ocf.compact_ocf_file(str(tmp_path / "missing.ocf")) == {"status": "no_file"}
    assert ocf.find_ocf_file() is None


def test_the_newest_ocf_in_the_folder_is_the_live_one(tmp_path, monkeypatch):
    old, _ = noisy_file(tmp_path, "old.ocf")
    new, _ = noisy_file(tmp_path, "new.ocf")
    os.utime(old, (1_000, 1_000))
    assert ocf.find_ocf_file() == str(new)
    monkeypatch.setenv("BLUE_OCF_PATH", str(old))
    assert ocf.find_ocf_file() == str(old)


def test_the_heartbeat_waits_for_size_and_time(tmp_path, monkeypatch, capsys):
    path, _ = noisy_file(tmp_path)
    monkeypatch.setattr(ocf, "SIZE_THRESHOLD", 10 ** 9)
    ocf.compact_ocf_if_due()
    assert not (tmp_path / "talk.ocf.autobackup").exists()     # too small to bother
    monkeypatch.setattr(ocf, "SIZE_THRESHOLD", 10)
    ocf.compact_ocf_if_due()
    assert not (tmp_path / "talk.ocf.autobackup").exists()     # checked recently
    monkeypatch.setattr(ocf, "_last_compaction", 0.0)
    ocf.compact_ocf_if_due()
    assert (tmp_path / "talk.ocf.autobackup").exists()
    assert "[OCF] compacted talk.ocf: 7->3 conversations" in capsys.readouterr().out
