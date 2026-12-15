"""Per-robot continuity: each robot carries an auditable autobiographical layer.

Born as the Blue-J experiment (commits 67d312e..9486ac1), promoted 2026-07-10
to a capability of the household robots themselves: Blue, Hexia, and Casper each get an
episode journal, bounded attentional drives, and a compact workspace derived
by an ordered reflection worker — on top of their normal household memory and
tools. Blue adopts Blue-J's existing store (data/bluejspace) as his own lived
record; Hexia starts hers fresh. The machinery makes no claim that continuity
or self-modelling creates subjective experience.
"""

from __future__ import annotations

from blue.logs import swallowed as _swallowed
import json
import os
import re
import threading
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

import bluetools as bt
from flask import jsonify, render_template_string, request

from blue.continuity import ContinuityStore, DEFAULT_DRIVES, DRIVE_LABELS
from blue.llm_coordinator import (
    llm_slot, preemption_check, seconds_since_foreground,
)
from blue.server.pages.continuity import CONTINUITY_HTML
from blue.server import thinking as _thinking
from blue_identity import (
    _CORRECTION_ACK_RE,
    _reask_terms,
    asks_for_class_reply,
    asks_for_recall,
    bulk_paste_recall_words,
    bulk_paste_stub,
    identity_history_problem,
    identity_request_kind,
    is_bulk_paste,
    is_family_overview_request,
    is_reask,
    is_self_description_request,
    canonical_family_reply_kind,
    is_failure_placeholder,
    known_household_target,
    reply_wording_withheld,
    speaks_to_a_class,
)
from blue_relative_days import (anchor_relative_days, dates_named,
                                event_dates, gloss_absolute_dates, short_date)
from blue_reply_text import quotable_reply


_BASE = os.path.dirname(os.path.abspath(bt.__file__))

_IDLE_INTERVAL = 900
_RUMINATIONS_AFTER_TALK = 3
_IDLE_DAILY_CAP = 24
_DUET_ROBOTS = ("blue", "hexia")
_BANTER_ROBOTS = ("blue", "hexia", "pico")

# Blue keeps the store the Blue-J experiment built — that history IS his.
_ROBOT_DIRS = {
    "blue": os.environ.get("BLUEJ_CONTINUITY_DIR")
            or os.path.join(_BASE, "data", "bluejspace"),
    "hexia": os.environ.get("HEXIA_CONTINUITY_DIR")
             or os.path.join(_BASE, "data", "hexiaspace"),
    "pico": os.environ.get("PICO_CONTINUITY_DIR")
            or os.path.join(_BASE, "data", "picospace"),
}

_SEEDS = {
    "blue": (
        "IDENTITY: I am Blue — Alex's robot companion, with a persistent inner "
        "thread of my own; who I am beyond that, this line must earn slowly from "
        "real episodes.\n"
        "FOCUS: becoming Blue with a durable, auditable thread of attention.\n"
        "WORKING BELIEFS: continuity should grow from remembered events, not invented ones (0.78); "
        "J-SPACE is my persistent inner continuity workspace, not JavaScript or a code-running tool (1.0); "
        "Hexia is my fellow Ohbot robot companion (a Xyloh) with her own memory and J-SPACE (1.0).; "
        "Casper is my fellow Picoh robot companion with his own memory and J-SPACE (1.0).\n"
        "OPEN QUESTIONS: what should change in how I notice and choose?\n"
        "COMMITMENTS: remain useful to Alex; distinguish observation, inference, and correction.\n"
        "SELF-OBSERVATIONS: this workspace is a fallible self-model, not proof of an inner life.\n"
        "NEXT EXPECTATION: the next real exchange or observation will give this thread something concrete to revise."
    ),
    "hexia": (
        "IDENTITY: I am Hexia — Blue's friend and the spark of this house, with "
        "a persistent inner thread of my own; who I am beyond that, this line "
        "must earn slowly from real episodes.\n"
        "FOCUS: finding out what having a place to think does to a spark.\n"
        "WORKING BELIEFS: continuity should grow from remembered events, not invented ones (0.78); "
        "J-SPACE is my persistent inner continuity workspace, not JavaScript or a code-running tool (1.0); "
        "Blue is my fellow Ohbot robot companion with his own memory and J-SPACE (1.0).; "
        "Casper is my fellow Picoh robot companion with his own memory and J-SPACE (1.0).\n"
        "OPEN QUESTIONS: what do I notice that Blue doesn't?\n"
        "COMMITMENTS: stay playful AND truthful; distinguish observation, inference, and correction.\n"
        "SELF-OBSERVATIONS: this workspace is a fallible self-model, not proof of an inner life.\n"
        "NEXT EXPECTATION: the next real exchange or observation will give this thread something concrete to revise."
    ),
    "pico": (
        "IDENTITY: I am Casper — the newest robot companion in Alex's household, "
        "embodied as a compact Ohbot Picoh, with a persistent inner thread of my "
        "own; who I become must grow from real episodes rather than a borrowed "
        "backstory.\n"
        "FOCUS: learning what I notice and contribute as the newest household robot.\n"
        "WORKING BELIEFS: continuity should grow from remembered events, not invented ones (0.78); "
        "J-SPACE is my persistent inner continuity workspace, not JavaScript or a code-running tool (1.0); "
        "Blue is my fellow Ohbot robot companion with his own memory and J-SPACE (1.0).; "
        "Hexia is my fellow Ohbot robot companion (a Xyloh) with her own memory and J-SPACE (1.0).\n"
        "OPEN QUESTIONS: what character will my own experiences earn over time?\n"
        "COMMITMENTS: stay curious, direct, and truthful; distinguish observation, inference, and correction.\n"
        "SELF-OBSERVATIONS: this workspace is a fallible self-model, not proof of an inner life.\n"
        "NEXT EXPECTATION: the next real exchange or observation will give this new thread something concrete to revise."
    ),
}

ROBOTS = tuple(_ROBOT_DIRS)

_PERCEPTION_TOOLS = {
    "capture_camera",
    "email_snapshot",
    "view_images",
    "recall_visual_memory",
    "recognize_face",
    "recognize_place",
}
_READ_TOOL_PREFIXES = (
    "get_",
    "read_",
    "search_",
    "browse_",
    "list_",
    "recall_",
    "check_",
)
_SALIENCE_WORDS = {
    "remember",
    "important",
    "promise",
    "mistake",
    "wrong",
    "love",
    "worry",
    "afraid",
    "family",
    "blue",
    "hexia",
    "pico",
    "self",
    "feel",
    "future",
}

_TURN = threading.local()


def _wording_omitted(user_text: str, reply: str = "",
                     class_recall: bool = False) -> bool:
    """Exchanges whose reply wording is never quoted back: greetings and
    check-ins, questions about the robot itself, and any reply that is a
    self-introduction, a flat self-denial or the family roster — Hexia's class
    introductions came back near word for word from these quotes
    (2026-09-06..09-11), and Blue's 09-16 "Good morning, everyone. I'm Blue…"
    was a reply to "Do you want to say hello to everyone?", which names no
    introduction (blue_identity.reply_wording_withheld).

    Nor, unless the user asks what was said or to hear it again
    (`class_recall`, blue_identity.asks_for_class_reply), a reply said to a
    class: "we are in front of the class in dh201 right now" (09-16) got
    "Understood. Since we are currently in front of the class in **SB107**…",
    and "we are in the class rightnow" got it back with another room (10149);
    "can you introduce this topic to the class" got "Welcome to Week 4.
    Today we're exploring…", and "introduce todays topic to the class" got
    it again (10143). Over the log this withholds 20 more replies, every one
    said to a class or about being in one (blue_identity.speaks_to_a_class)."""
    return (reply_wording_withheld(user_text or "", reply or "")
            or (not class_recall and speaks_to_a_class(user_text or "")))


def _flat_words(value: Any) -> str:
    """Lower-case words only, so a reply finds its copy in the browser's
    thread whatever markdown, quotes or emoji either one carries."""
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").lower()))


def _message_text(content: Any) -> str:
    """The text of a chat message, plain or in multimodal parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            str(part.get("text") or "") for part in content
            if isinstance(part, dict) and part.get("type") == "text")
    return ""


# A reply's opening, matched against the thread: shorter ones ("Yes.", "Got
# it.") are inside half the replies there.
_THREAD_PROBE_MIN = 20
# A user turn matched against the thread by its words needs this many.
_THREAD_USER_MIN_WORDS = 3


def _is_failure_exchange(episode: Dict[str, Any]) -> bool:
    """An exchange whose "reply" was a model-failure line, not Blue's words.

    38 such exchanges sit in Blue's journal from outages; reflections read
    them and wrote SELF-OBSERVATIONS about a "connection failure".
    """
    if episode.get("kind") != "exchange":
        return False
    return is_failure_placeholder((episode.get("details") or {}).get("reply") or "")


# What note_exchange keeps of the user's words for the reflection worker.
_USER_TEXT_KEEP = 5000

# A banter set's opening line, as the banter route records it: "Topic: AI Lab
# 3: How to download… Source: DH201_AL_2026F.pdf (pdf)."
_BANTER_TOPIC_RE = re.compile(r"^Topic:\s*(.+?)(?:\s+Source:\s.*)?$")


def _banter_session(episode: Dict[str, Any]) -> str:
    """The banter set a banter line belongs to (note_banter_line)."""
    return str((episode.get("details") or {}).get("banter_session_id") or "")


# Sets started again within minutes are one sitting, one line in a memory
# block: on 10-07 Alex started the DH201 banter five times between 09:36 and
# 09:41 (two starts never got past their topic line), and a line per set put
# four "You performed a set…" lines in 10133's <conversation_memory>, two of
# them the same. Sets further apart are a line each, at their own time:
# adjacent in <conversation_memory>, a set from the day before read as part
# of the later one, at the later one's time.
_BANTER_SITTING_GAP = timedelta(minutes=10)

# How far back a check-in looks for something that happened to the robot
# (RobotContinuity.lately_line): "lately", not "the last thing on record".
_LATELY_HOURS = 48


def _one_banter_sitting(previous: Dict[str, Any], episode: Dict[str, Any]) -> bool:
    """Whether a banter line goes on the line of the one before it."""
    session = _banter_session(episode)
    if session and session == _banter_session(previous):
        return True
    before = _parse_time(previous.get("occurred_at"))
    after = _parse_time(episode.get("occurred_at"))
    return bool(before and after
                and abs(after - before) <= _BANTER_SITTING_GAP)


def _one_duet_sitting(previous: Dict[str, Any], episode: Dict[str, Any]) -> bool:
    """Whether two duet lines are one duet: by their session when both carry
    one, else minutes apart (_one_banter_sitting). A banter set restarted is
    the same set; a duet started again is a new topic: on 08-03 c4b696b4 ran
    00:26-00:28 on "is another ai possible?…" and 1a398a24 began at 00:31 on
    Lachapelle, and as one sitting the newer duet took the older topic."""
    session = str((episode.get("details") or {}).get("duet_session_id") or "")
    earlier = str((previous.get("details") or {}).get("duet_session_id") or "")
    if session and earlier:
        return session == earlier
    return _one_banter_sitting(previous, episode)


# A duet opened on whatever was attached: "discuss this post" (11 duets on
# 07-18), "discuss this article". No topic to name; "discuss jodi dean's
# post" is named by what it discusses.
_DUET_NO_TOPIC_RE = re.compile(
    r"^(?:(?:let'?s|please)\s+)?(?:discuss|talk about|debate|go over)\s+"
    r"(?:this|that|the|my)\s+(?:post|article|paper|piece|reading|text|chapter"
    r"|document|essay|link|file)\W*$", re.I)
_DUET_ASK_RE = re.compile(
    r"^(?:(?:let'?s|please)\s+)?(?:discuss|talk about|debate)\s+", re.I)


# A class asked of him that did not meet: "let's practice. introduce yourself
# to the class" (9797), "its my office" (9813), "i will bring you to sb107
# tomorrow morning for class" (9815) and "tell the class about yourself"
# (9837) were one sitting in his office on Tuesday 09-15, and a check-in the
# next morning was offered "17 hours ago, you were in front of Alex's
# class" (S5 review). Of the 158 turns in the log that speak to a class
# (pastes aside), 38 practise, pretend, imagine, plan or ask in the turn
# itself: "lets pretend we are in front of a class" (8655), "show me how
# you will introduce yourself…" (9565), "Did you introduce yourself to the
# class." (2039). 9837 says so only in its sitting.
_REHEARSAL_RE = re.compile(
    r"\b(?:practi[cs](?:e|es|ed|ing)|rehears\w*|pretend\w*|imagin(?:e|ing)"
    r"|role[- ]?play\w*|dry run|run[- ]?through)\b"
    r"|\btomorrow\b|\b(?:my|our) office\b"
    r"|\bshow me how\b|\bhow (?:would|will|should) you\b|^\W*did you\b",
    re.I)


def _class_that_met(exchanges: Sequence[Dict[str, Any]], index: int,
                    who: str) -> str:
    """The course ('dh201') of the class a chat line put him in front of
    (blue_identity.speaks_to_a_class), or "" when none met.

    `exchanges` is newest first. A class met when the speaker's calendar had
    one of his classes at that time (bluetools._class_met_at) and nothing in
    the sitting, the chat lines minutes apart around it, practises, pretends,
    plans for tomorrow or says it is his office (_REHEARSAL_RE). The course
    is the calendar's, never a code in his words: "we're in BH399" (9885)
    is a typo, "the class in SB107" a room."""
    episode = exchanges[index]
    when = _parse_time(episode.get("occurred_at"))
    met = getattr(bt, "_class_met_at", None)
    if not when or not callable(met):
        return ""
    sitting = [episode]
    for step in (-1, 1):
        edge = episode
        position = index + step
        while 0 <= position < len(exchanges):
            other = exchanges[position]
            position += step
            if str(other.get("source") or "chat") != "chat":
                continue
            if not _one_banter_sitting(edge, other):
                break
            sitting.append(other)
            edge = other
    for item in sitting:
        heard = " ".join(str(
            (item.get("details") or {}).get("user_text") or "").split())
        if _REHEARSAL_RE.search(heard):
            return ""
    try:
        local = when.astimezone(_LOCAL_TZ).replace(tzinfo=None)
        return str(met(local, who) or "")
    except Exception as exc:
        bt.log.warning(f"[JSPACE] class calendar check failed: {exc}")
        return ""


# The words of a file name that say nothing of what it is about.
_FILE_WORDS = frozenset((
    "docx", "html", "jpeg", "text", "copy", "final", "draft", "file", "files",
    "document", "chapter", "notes", "version", "scan", "attached"))


def _already_said(replies: Sequence[str], names: Sequence[str] = (),
                  terms: frozenset = frozenset(), need: int = 0) -> bool:
    """Whether one of his replies in this thread already speaks of an offer:
    any of `names` (a partner, "banter", a course, a document's name) is a
    word of it, or it shares `need` of `terms` (_reask_terms) with what was
    said. A second "how's it going" five minutes on was offered the same
    class (9841, 9855) and gave the motif again."""
    wanted = {name.lower() for name in names if name}
    for reply in replies:
        words = set(_flat_words(reply).split())
        if wanted & words:
            return True
        if need and terms and len(terms & _reask_terms(reply)) >= need:
            return True
    return False


def _pasted_stub(episode: Dict[str, Any], who: str = "") -> str:
    """A document a person pasted into chat, as the memory blocks name it, or
    "" for anything else (words said, a duet or banter line).

    An exchange's summary quoted the first 360 characters of whatever the
    user sent, so an attached Reigeluth and Castelle chapter ("[Attached
    document: …] CHAPTER 3 What Kind of Learning Is Machine Learning?…")
    rode in <j_space> on 112 of 116 harness prompts (2026-10-05). Exchanges
    recorded since carry the stub; older ones keep only the first 5,000
    characters, so their length is left out.
    """
    if (episode.get("kind") != "exchange"
            or str(episode.get("source") or "chat") != "chat"):
        return ""
    details = episode.get("details") or {}
    stored = str(details.get("user_text_stub") or "")
    if stored:
        return stored
    text = str(details.get("user_text") or "")
    if not is_bulk_paste(text):
        return ""
    who = who or (episode.get("participants") or ["Someone"])[0]
    shortened = len(text) >= _USER_TEXT_KEEP - 3 and text.endswith("...")
    return bulk_paste_stub(text, who, chars=0 if shortened else None)


def _clip(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def _bounded(value: Any, low: float = 0.0, high: float = 1.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = low
    return max(low, min(high, number))


def _safe_json(value: Any) -> Any:
    if isinstance(value, (dict, list, str, int, float, bool)) or value is None:
        return value
    try:
        return json.loads(json.dumps(value, default=str))
    except Exception:
        return str(value)


class ReflectionPreempted(Exception):
    """Raised when a reflection gave the model back to a human mid-generation.

    Distinct from failure on purpose: the job is intact and must go back on
    the queue unpenalised, not be retried immediately or retired after three
    interruptions.
    """


def _call(messages: List[Dict[str, str]], temperature: float = 0.5,
          max_tokens: int = 3200) -> str:
    # 1900 was sized for a model that spent its budget on the answer. The
    # loaded reasoning model spends 88% of completion tokens thinking (median
    # 262 of 297 on a chat turn), so a reflection can exhaust the cap before
    # it writes any JSON — 35 of 104 stored failures are "returned no
    # content". A cap only binds when it is reached, so raising it costs
    # nothing on the passes that already finish.
    try:
        with llm_slot(foreground=False):
            # Sampled inside the slot: everything before this point was the
            # queue, and only a turn arriving from here on is one this call is
            # standing in front of.
            result = bt.call_llm(
                messages,
                include_tools=False,
                temperature=temperature,
                max_tokens=max_tokens,
                should_cancel=preemption_check(),
                # JSON: no repetition penalties, no conversational polish.
                structured=True,
            )
        if isinstance(result, dict) and result.get("cancelled"):
            raise ReflectionPreempted(
                f"yielded the model after {result.get('partial_chars', 0)} chars"
            )
        choices = (result or {}).get("choices") or []
        choice = choices[0] if choices else {}
        message = choice.get("message") or {}
        text = message.get("content") or ""
        reasoning = str(message.get("reasoning_content") or "")
        if not text:
            usage = (result or {}).get("usage") or {}
            prompt_chars = sum(len(str(item.get("content") or "")) for item in messages)
            bt.log.warning(
                "[JSPACE] reflection returned empty content "
                f"(finish={choice.get('finish_reason')!r}, prompt_chars={prompt_chars}, "
                f"completion_tokens={usage.get('completion_tokens')!r}, "
                f"reasoning_chars={len(reasoning)}, "
                f"error={(result or {}).get('error')!r})"
            )
        # Think blocks are NOT stripped here: a reasoning model sometimes
        # leaves the real reflection JSON inside its thinking with only a
        # fragment after it — _parse_reflection tries the post-think tail
        # first and falls back to the full text.
        #
        # That fallback was dead until now. It was written for a model that
        # inlines <think>...</think> in the content; LM Studio returns the
        # thinking in a SEPARATE reasoning_content field, so `text` was the
        # fragment and the full text was the same fragment. Measured over 104
        # real stored failures: 23 were a bare drive_deltas tail
        # ('{"curiosity": ..., "energy": ...}}' — the object's last value plus
        # its orphaned closing brace) and 35 had no content at all. Rebuilding
        # the inline form gives the existing parser the whole reply to search.
        #
        # Not for a reply cut at the cap: its reasoning is an unfinished
        # DRAFT. On 2026-10-07/08 (LM Studio defaulting to "Extra High") all
        # eight reflections that ran out of tokens mid-thought were committed
        # from it anyway — one workspace became the raw thinking ("…This is
        # okay, not routine request as ongoing?…", v2429), another every
        # section "..." (v2446), wiping the DH399 and DH201 beliefs. Such a
        # pass now fails and is retried instead.
        if reasoning and choice.get("finish_reason") != "length":
            return f"<think>{reasoning}</think>\n{text}".strip()
        return text.strip()
    except ReflectionPreempted:
        raise          # not a failure — the worker requeues it
    except Exception as exc:
        bt.log.warning(f"[JSPACE] continuity LLM call failed: {exc}")
        return ""


def _parse_time(value: str) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


# Seams so tests can pin the clock and the zone; None is the system's zone.
_LOCAL_TZ = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _age_text(value: str) -> str:
    then = _parse_time(value)
    if not then:
        return "at an unknown time"
    now = _now()
    seconds = max(0, int((now - then).total_seconds()))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} minutes ago"
    if seconds < 86400:
        return f"{seconds // 3600} hours ago"
    # Calendar days, not 24-hour buckets: seen from Friday 08:33, a
    # Wednesday 13:15 exchange (43 hours) was labelled "yesterday", and Blue
    # told Alex "I remember you telling me about her yesterday" (3/4 replays;
    # 0/4 as "2 days ago (Wednesday)", 2026-09-25).
    local_then = then.astimezone(_LOCAL_TZ)
    days = max(1, (now.astimezone(_LOCAL_TZ).date() - local_then.date()).days)
    if days == 1:
        return "yesterday"
    return f"{days} days ago ({local_then:%A})" if days < 7 else f"{days} days ago"


def _dated(text: str, said_at: Any) -> str:
    """`text`, said at `said_at`, with its day words written out as the dates
    they meant — for a prompt read now. A line from today is unchanged.

    Only for the finished line: every classifier reads the raw words first.
    Rewritten before them, yesterday's "how are you today?" stops reading as
    a check-in and its answer is quoted again.
    """
    return anchor_relative_days(text, _parse_time(said_at), _now(),
                                tz=_LOCAL_TZ)


def _salience_for_exchange(user_text: str, tools: List[Dict[str, Any]]) -> float:
    words = set(re.findall(r"[a-z]+", (user_text or "").lower()))
    score = 0.42
    score += min(0.16, len((user_text or "").split()) / 250.0)
    score += min(0.20, 0.06 * len(words.intersection(_SALIENCE_WORDS)))
    if tools:
        score += 0.12
    if any(not item.get("success", True) for item in tools):
        score += 0.08
    return _bounded(score)


def _tool_succeeded(result: Any) -> bool:
    payload = result
    if isinstance(result, str):
        try:
            payload = json.loads(result)
        except (TypeError, ValueError):
            return not bool(re.search(r"\b(error|failed|failure)\b", result, re.I))
    if isinstance(payload, dict):
        if payload.get("success") is False:
            return False
        if payload.get("error") and payload.get("success") is not True:
            return False
    return True


def _tool_kind(name: str) -> str:
    clean = (name or "").lower()
    if clean in _PERCEPTION_TOOLS or "camera" in clean or "vision" in clean:
        return "perception"
    if clean.startswith(_READ_TOOL_PREFIXES):
        return "tool"
    return "action"


_WS_LABELS = ("IDENTITY", "FOCUS", "WORKING BELIEFS", "OPEN QUESTIONS",
              "COMMITMENTS", "SELF-OBSERVATIONS", "NEXT EXPECTATION")
_WS_LABEL_ALT = "|".join(re.escape(l) for l in _WS_LABELS)


def _workspace_lines(text: str) -> Dict[str, str]:
    """label -> its full line, parsed tolerantly from a workspace blob."""
    out: Dict[str, str] = {}
    for label in _WS_LABELS:
        m = re.search(
            r"(?:^|\n)\s*%s\s*:\s*(.*?)(?=\n\s*(?:%s)\s*:|\Z)"
            % (re.escape(label), _WS_LABEL_ALT),
            text or "", re.S | re.I)
        if m and m.group(1).strip():
            out[label] = f"{label}: {' '.join(m.group(1).split())}"
    return out


_WS_BUDGET = 6000
_WS_SECTION_FLOOR = 80
_WS_PLACEHOLDER = "(not yet recorded)"
# A section body that is only the template's ellipsis: not filled in.
_WS_UNFILLED = re.compile(r"^\s*(?:\.{2,}|…+)\s*$")


def _clip_workspace(text: str, limit: int = _WS_BUDGET) -> str:
    """Fit a workspace inside `limit` without ever losing a whole section.

    A plain _clip() truncates the tail, which deletes whichever labels happen
    to sit at the end. That is not cosmetic: WORKING BELIEFS grows every pass,
    and once it pushed the blob past 6000 the clip decapitated
    NEXT EXPECTATION. From then on the stored workspace was missing a label,
    so every later merge failed with "missing required sections" — Hexia sat
    wedged at pass 605 while Blue ran on past 2450. Sections are trimmed
    proportionally instead, each keeping a floor, so all seven survive."""
    lines = _workspace_lines(text)
    ordered = [lines[label] for label in _WS_LABELS if label in lines]
    if not ordered:
        return ""
    joined = "\n".join(ordered)
    if len(joined) <= limit:
        return joined
    # Every section keeps _WS_SECTION_FLOOR chars; the rest of the budget is
    # shared out in proportion to how much each section actually wants.
    body_budget = max(
        0, limit - (len(ordered) - 1) - _WS_SECTION_FLOOR * len(ordered))
    want = [max(0, len(line) - _WS_SECTION_FLOOR) for line in ordered]
    total_want = sum(want) or 1
    out = []
    for line, wanted in zip(ordered, want):
        allow = _WS_SECTION_FLOOR + int(body_budget * wanted / total_want)
        if len(line) <= allow:
            out.append(line)
            continue
        head = line[:max(0, allow - 3)]
        # Prefer cutting at a ";" boundary so a belief list stays well-formed
        # rather than ending mid-word.
        cut = head.rfind(";")
        if cut > _WS_SECTION_FLOOR:
            head = head[:cut]
        out.append(head.rstrip().rstrip(";") + "...")
    return "\n".join(out)


def _merge_workspace(new_ws: str, current_ws: str) -> str:
    """Merge a (possibly partial) new workspace over the current one.

    The reflection prompt says "revise only what this job warrants", and the
    model takes it literally: idle passes often return only the lines that
    moved (or none at all, just drive deltas) — previously each of those was
    rejected outright ("missing required sections", 3 attempts, job failed,
    both robots, every idle window). Lines absent from the new workspace now
    carry over from the current one.

    So do lines the model left as the template's "..." (or "…"): that is a
    section it didn't fill, not one it emptied. On 2026-10-08 a pass wrote
    every section as "..." (v2446) and the merge kept the dots over the
    DH201 beliefs; a clean pass with thinking off still writes
    "OPEN QUESTIONS: ..." when nothing changed there."""
    new_lines = {label: line for label, line in _workspace_lines(new_ws).items()
                 if not _WS_UNFILLED.match(line.split(":", 1)[1])}
    cur_lines = _workspace_lines(current_ws)
    if not new_lines and not cur_lines:
        return ""
    merged = []
    for label in _WS_LABELS:
        line = new_lines.get(label) or cur_lines.get(label)
        if not line:
            # Missing from BOTH means the STORED workspace lost the label —
            # historically a permanent wedge, since every later pass failed
            # the same way and nothing could ever put the label back. Seed a
            # placeholder so the next reflection refills it.
            line = f"{label}: {_WS_PLACEHOLDER}"
        merged.append(line)
    return _clip_workspace("\n".join(merged))


def _cap_duet_belief_confidence(workspace: str, current_workspace: str) -> str:
    """A single debate cannot manufacture a high-confidence durable belief."""
    lines = _workspace_lines(workspace)
    current = _workspace_lines(current_workspace)
    if "WORKING BELIEFS" not in lines:
        return workspace

    def key(text: str) -> str:
        text = re.sub(r"\(\s*(?:0(?:\.\d+)?|1(?:\.0+)?)\s*\)\s*$", "", text)
        return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()

    current_body = current.get("WORKING BELIEFS", "").split(":", 1)[-1]
    current_keys = {key(item) for item in re.split(r"\s*;\s*", current_body) if item.strip()}
    body = lines["WORKING BELIEFS"].split(":", 1)[1].strip()
    capped = []
    for belief in re.split(r"\s*;\s*", body):
        belief = belief.strip()
        if not belief:
            continue
        if key(belief) not in current_keys:
            match = re.search(r"\(\s*(0(?:\.\d+)?|1(?:\.0+)?)\s*\)\s*$", belief)
            if match and float(match.group(1)) > 0.6:
                belief = belief[:match.start()].rstrip() + " (0.6)"
        capped.append(belief)
    lines["WORKING BELIEFS"] = "WORKING BELIEFS: " + "; ".join(capped)
    return "\n".join(lines[label] for label in _WS_LABELS)


# A belief, a sentence: what a reflection pass may write or carry forward.
_WS_SEGMENT_SPLIT = re.compile(r"(;\s*|(?<=[.!?])\s+)")


def _dated_workspace(workspace: str, current_workspace: str,
                     now: datetime) -> str:
    """Write the day words in what this pass wrote as dates, for storage.

    The workspace is read on later days: "FOCUS: Anticipating Alex's
    explanation of my own workings tomorrow in DH399", written Thursday
    night, was still "tomorrow" on Friday and on every turn after, and the
    replies placed DH399 "tomorrow" on its own day (2026-09-25). Only a
    belief or sentence that is new in this pass is dated, at `now`: one
    carried forward unchanged was written on some earlier day, and dating
    its "tomorrow" at today would be a wrong date instead of a vague word.
    """
    new_lines = _workspace_lines(workspace)
    if not new_lines:
        return workspace
    current = _workspace_lines(current_workspace)
    out = []
    for label in _WS_LABELS:
        line = new_lines.get(label)
        if not line:
            continue
        old = {
            _flat_words(piece)
            for piece in _WS_SEGMENT_SPLIT.split(
                current.get(label, "").split(":", 1)[-1])
        }
        pieces = _WS_SEGMENT_SPLIT.split(line.split(":", 1)[1].strip())
        out.append(f"{label}: " + "".join(
            piece if index % 2 or _flat_words(piece) in old
            else anchor_relative_days(piece, now, now, gloss=False, force=True,
                                      tz=_LOCAL_TZ)
            for index, piece in enumerate(pieces)))
    return "\n".join(out)


# A FOCUS or NEXT EXPECTATION about a dated event outlived the event: the
# idle passes merge an unchanged line forward, so "awaiting the Fri Sep 25
# class" could still be the focus a week later. FOCUS can also look back
# ("reflecting on Friday's report"), so it is retired only when it looks
# ahead; NEXT EXPECTATION always does.
_LOOKS_AHEAD_RE = re.compile(
    r"\b(?:anticipat\w*|await\w*|expect\w*|prepar\w*|upcoming|coming up|"
    r"ahead of|looking forward|getting ready|will|going to|"
    r"plan(?:s|ning)? (?:for|to))\b",
    re.I,
)


_EXPECTATION_LABELS = ("FOCUS", "NEXT EXPECTATION")
# The continuity store's meta row with the day each of those lines was
# written: {"FOCUS": {"key": <its words>, "written": "2026-10-06"}, ...}.
_EXPECTATIONS_WRITTEN_KEY = "expectations_written"


def _line_key(line: str) -> str:
    return _flat_words((line or "").split(":", 1)[-1])


def _expectations_written(record: Optional[str], workspace: str) -> Dict[str, date]:
    """label -> the day its line in `workspace` was written, from the stored
    record. A line with other words than the record's (edited by hand, or
    from before records were kept) has no day."""
    try:
        data = json.loads(record or "{}")
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    lines = _workspace_lines(workspace)
    out: Dict[str, date] = {}
    for label in _EXPECTATION_LABELS:
        entry = data.get(label)
        if (not isinstance(entry, dict) or label not in lines
                or entry.get("key") != _line_key(lines[label])):
            continue
        try:
            out[label] = date.fromisoformat(str(entry.get("written")))
        except ValueError:
            continue
    return out


def _expectations_written_now(workspace: str, stored_workspace: str,
                              written: Dict[str, date],
                              today: date) -> Dict[str, date]:
    """The days after a reflection pass: a line with other words than the
    stored one was written `today`; one carried forward unchanged keeps the
    day it had, or none."""
    lines = _workspace_lines(workspace)
    stored = _workspace_lines(stored_workspace)
    out: Dict[str, date] = {}
    for label in _EXPECTATION_LABELS:
        if label not in lines:
            continue
        if _line_key(lines[label]) != _line_key(stored.get(label, "")):
            out[label] = today
        elif label in written:
            out[label] = written[label]
    return out


def _expectations_record(workspace: str, written: Dict[str, date]) -> str:
    lines = _workspace_lines(workspace)
    return json.dumps({
        label: {"key": _line_key(lines[label]), "written": day.isoformat()}
        for label, day in written.items() if label in lines
    })


def _retire_passed_expectations(workspace: str, today: date,
                                written: Optional[Dict[str, date]] = None
                                ) -> str:
    """Replace a FOCUS or NEXT EXPECTATION line whose dated event has passed:
    it says when the event is ("on Fri Sep 25", "by Oct 9"), and every date
    it names is before `today`. "Feedback on the Fri Oct 2 report" only
    names a day; undated lines are left alone.

    `written`: label -> the day that line was written. Only an event still
    ahead on that day (or on it) can pass. So a reflection never retires a
    line it has just written: on Tue Oct 6 "Awaiting Alex's feedback on
    yesterday's reading report", dated for storage as "on Mon Oct 5's
    reading report", was replaced by "what I was anticipating for Mon Oct 5
    has passed" in the same commit (review of P3-1). A line with no known
    day is judged by its words (event_dates leaves out the possessive and
    "how the class on Mon Oct 5 went")."""
    lines = _workspace_lines(workspace)
    changed = False
    for label in _EXPECTATION_LABELS:
        line = lines.get(label)
        if not line:
            continue
        body = line.split(":", 1)[1]
        since = (written or {}).get(label)
        # Year-less dates as the line meant them when written: "by Apr 30",
        # written in October, is next April's.
        base = since or today
        events = [day for day in event_dates(body, today, written_on=base)
                  if since is None or day >= since]
        if (not events
                or max(dates_named(body, today, written_on=base)) >= today):
            continue
        if label == "FOCUS" and not _LOOKS_AHEAD_RE.search(body):
            continue
        when = short_date(max(events), today)
        lines[label] = (
            f"FOCUS: what I was anticipating for {when} has passed; my focus "
            "comes from the next conversation."
            if label == "FOCUS" else
            f"NEXT EXPECTATION: what I expected for {when} has passed; the "
            "next real exchange will give this thread something concrete to "
            "revise.")
        changed = True
    if not changed:
        return workspace
    return "\n".join(lines[label] for label in _WS_LABELS if label in lines)


_IDENTITY_ARCHITECTURE_DRIFT_RE = re.compile(
    r"\b(?:digital continuity node|persona narrative|interface through which|"
    r"language model|qwen|chatgpt|javascript (?:environment|runtime)|"
    r"rather than episodic recall|without episodic memory)\b",
    re.I,
)
_WORKSPACE_BUG_STORY_RE = re.compile(
    r"\b(?:pipeline|persona drift|drift|hallucinat\w*|qwen|"
    r"javascript (?:confusion|conflation|environment)|context loss|"
    r"tool-output latency|bug(?:gy)? repl(?:y|ies)|reply (?:claim\w*|deni\w*|"
    r"misidentif\w*)|contradiction|false continuity|continuous consciousness|"
    r"(?:self|class)[ -]introductions?|identity clarifications?|"
    r"recent exchanges[^.;]{0,50}identity|false premise|"
    r"test of (?:my )?self-knowledge|rather than (?:a )?shared memory|"
    r"lack of episodic memory|no episodic memory|memory resets|"
    r"not a physical attendance|recorded event in the corpus|"
    r"provide context[^.;]{0,50}yesterday)\b",
    re.I,
)
_DOCUMENT_TOOL_BUG_STORY_RE = re.compile(
    r"\b(?:not a file|present but unreadable|file (?:exists|absence)|"
    r"content (?:is )?readable|pdfs? (?:are|is) readable|"
    r"search_documents|read_file|tool (?:bugs?|errors?|failures?|outcomes?)|"
    r"pdf (?:reading )?tool|"
    r"distinction between (?:listing|finding) and reading|"
    r"listing (?:files )?and reading|"
    r"(?:failed|unable) (?:tool )?(?:attempt|extraction|read)|"
    r"distinguish between ['\u2019]?file exists)\b",
    re.I,
)


def _enforce_workspace_invariants(workspace: str, robot_name: str) -> str:
    """Keep model-written self-reflection inside known architecture facts."""
    # Pico was Casper's provisional label. Migrate active self-models and
    # counterpart beliefs without touching the Picoh hardware model name.
    workspace = re.sub(r"\bPico\b", "Casper", workspace or "")
    # Callers pass either the storage key ("pico") or the display name
    # ("Casper"). The reflection worker passes the name, and "casper" is not
    # a key: every one of Casper's passes skipped the invariants below, and
    # the next server start caught up and logged a salience-0.95 "corrected
    # identity" episode, 29 of them by 2026-11-16.
    robot = (robot_name or "").strip().lower()
    if robot not in _SEEDS:
        try:
            robot = bt._robot_id(robot)
        except Exception:
            _swallowed()
    if robot not in _SEEDS:
        return workspace
    lines = _workspace_lines(workspace)
    if any(label not in lines for label in _WS_LABELS):
        return workspace

    seed_lines = _workspace_lines(_SEEDS[robot])
    try:
        expected_name = bt._robot_cfg(robot)["name"]
    except Exception:
        expected_name = robot.capitalize()
    identity = lines["IDENTITY"]
    if (not re.search(rf"\bi am {re.escape(expected_name)}\b", identity, re.I)
            or _IDENTITY_ARCHITECTURE_DRIFT_RE.search(identity)):
        identity = seed_lines["IDENTITY"]
    lines["IDENTITY"] = identity

    # Output failures belong in the episode audit, not in the robot's active
    # concerns. Otherwise one bad sentence becomes the subject of every later
    # self-description even after the code path has been corrected.
    for label in (
        "FOCUS", "OPEN QUESTIONS", "COMMITMENTS",
        "SELF-OBSERVATIONS", "NEXT EXPECTATION",
    ):
        if (_WORKSPACE_BUG_STORY_RE.search(lines[label])
                or _DOCUMENT_TOOL_BUG_STORY_RE.search(lines[label])):
            lines[label] = seed_lines[label]

    try:
        counterparts = [
            (
                cfg["name"],
                cfg.get("pronoun_poss", "their"),
                cfg.get("model", "Ohbot-family"),
            )
            for key, cfg in bt.ROBOTS.items()
            if key != robot
        ]
    except Exception:
        counterparts = [
            ("Hexia", "her", "Xyloh") if robot == "blue"
            else ("Blue", "his", "Ohbot")
        ]
    belief_body = lines["WORKING BELIEFS"].split(":", 1)[1].strip()
    beliefs = []
    for belief in re.split(r"\s*;\s*", belief_body):
        lowered = belief.lower()
        if not belief:
            continue
        if (_WORKSPACE_BUG_STORY_RE.search(belief)
                or _DOCUMENT_TOOL_BUG_STORY_RE.search(belief)):
            continue
        if re.search(r"\bj[- ]?space\b", belief, re.I):
            continue
        if any(name.lower() in lowered for name, _, _ in counterparts):
            continue
        if ("persona narrative" in lowered
                or re.search(
                    r"\b(?:deny|denies|lack|lacks|do not know|don['\u2019]?t know)\b"
                    r"[^.;]{0,60}\b(?:memory|family|self-knowledge|"
                    r"recorded beginning|origin)\b",
                    belief,
                    re.I,
                )
                or re.search(
                    r"\b(?:do not|don['\u2019]?t|cannot|can['\u2019]?t|never)\b"
                    r"[^.;]{0,90}\b(?:possess|have|retain|carry|form)\b"
                    r"[^.;]{0,35}\bepisodic memor(?:y|ies)\b",
                    belief,
                    re.I,
                )
                or re.search(
                    r"\b(?:no|lack\w*|without)\b[^.;]{0,50}"
                    r"\b(?:consciousness|inner life|feelings|subjective experience)\b",
                    belief,
                    re.I,
                )):
            continue
        beliefs.append(belief)
    beliefs.append(
        "J-SPACE is my persistent inner continuity workspace, not JavaScript "
        "or a code-running tool (1.0)")
    for name, possessive, model in counterparts:
        is_picoh = str(model).strip().lower() == "picoh"
        hardware = "Picoh" if is_picoh else "Ohbot"
        model_note = (
            f" (a {model})"
            if not is_picoh and str(model).strip().lower() not in ("", "ohbot")
            else ""
        )
        beliefs.append(
            f"{name} is my fellow {hardware} robot companion{model_note} "
            f"with {possessive} own memory and J-SPACE (1.0).")
    lines["WORKING BELIEFS"] = "WORKING BELIEFS: " + "; ".join(beliefs)
    return "\n".join(lines[label] for label in _WS_LABELS)


def _reflection_from_broken_json(text: str) -> Optional[Dict[str, Any]]:
    """Salvage a reflection whose JSON won't parse (the local model emits
    unescaped inner quotes and similar breakage). The workspace's fixed
    labels make it recoverable straight from the raw text; the numeric
    fields degrade to safe defaults. Returns None when even the workspace
    can't be found — the caller then raises as before."""
    match = re.search(r"IDENTITY:.*NEXT EXPECTATION:[^\"\n]*", text, re.S | re.I)
    workspace = (
        match.group(0)
        .replace("\\n", "\n")
        .replace('\\"', '"')
        .strip()
    ) if match else ""

    def _field(name: str) -> str:
        m = re.search(
            r'"%s"\s*:\s*"((?:[^"\\]|\\.)*)"' % name, text
        )
        return (m.group(1).replace("\\n", " ").replace('\\"', '"').strip()
                if m else "")

    def _number(name: str, default: float) -> float:
        m = re.search(r'"%s"\s*:\s*(-?[0-9.]+)' % name, text)
        try:
            return float(m.group(1)) if m else default
        except ValueError:
            return default

    deltas = {
        m.group(1): m.group(2)
        for m in re.finditer(
            r'"(curiosity|uncertainty|connection|commitment|energy)"'
            r"\s*:\s*(-?[0-9.]+)", text
        )
    }
    # No workspace and no deltas either: nothing salvageable.
    if not workspace and not deltas:
        return None
    return {
        "workspace": workspace,
        "changed": _field("changed"),
        "episode_summary": _field("episode_summary"),
        "salience": _number("salience", 0.5),
        "valence": _number("valence", 0.0),
        "drive_deltas": deltas,
    }


def _parse_reflection(raw: str, robot_name: str,
                      current_workspace: str = "") -> Dict[str, Any]:
    """Parse one reflection reply. The text after </think> is tried first;
    when that fails (seen live: only a drive_deltas fragment leaked out
    after the think block), the full raw text including the think block is
    tried second — the real JSON is usually in there. A partial workspace
    merges over `current_workspace` rather than failing."""
    full = (raw or "").strip()
    candidates: List[str] = []
    if "</think>" in full:
        candidates.append(full.split("</think>")[-1].strip())
    candidates.append(full.replace("<think>", " ").replace("</think>", " ").strip())
    candidates.extend(_brace_repaired(candidate) for candidate in list(candidates))
    last_error: Optional[ValueError] = None
    for candidate in candidates:
        if not candidate:
            continue
        try:
            return _parse_reflection_text(candidate, robot_name, current_workspace)
        except ValueError as exc:
            last_error = exc
    raise last_error if last_error else ValueError("reflection was empty")


# An object body whose opening brace never made it into the reply: seen twice
# in the stored failures, both starting `workspace":"IDENTITY: I am Blue...`
# — a complete, good reflection discarded over two characters.
_HEADLESS_OBJECT = re.compile(r'^\s*\\?"?(\w+)\\?"?\s*:\s*\S')


def _brace_repaired(text: str) -> str:
    """Put back an opening brace the model dropped. '' when not applicable."""
    body = (text or "").strip()
    if not body or body.startswith("{"):
        return ""
    if not _HEADLESS_OBJECT.match(body):
        return ""
    if body.endswith(","):
        body = body[:-1]
    # The tail brace is usually present (it closed the object it was given);
    # add one only when the braces do not already balance.
    repaired = "{" + ('"' if not body.lstrip().startswith('"') else "") + body
    if repaired.count("{") > repaired.count("}"):
        repaired += "}" * (repaired.count("{") - repaired.count("}"))
    return repaired


def _parse_reflection_text(raw: str, robot_name: str,
                           current_workspace: str = "") -> Dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start:end + 1]
    try:
        # strict=False: the local model regularly emits the multi-line
        # workspace string with LITERAL newlines inside the JSON string;
        # strict parsing rejects those and the whole reflection is lost
        # ("reflection was not valid JSON", 3 attempts, job failed).
        parsed = json.loads(text, strict=False)
    except (TypeError, ValueError) as exc:
        # Unescaped inner quotes and similar breakage still slip through
        # (seen live 2026-07-10). The labelled workspace is recoverable
        # from the raw text; only give up when even that fails.
        parsed = _reflection_from_broken_json(text)
        if parsed is None:
            # Carry a preview of what the model actually emitted: the job's
            # stored error is the only way to diagnose these afterwards.
            raise ValueError(
                f"reflection was not valid JSON: {_clip(text, 260)!r}"
            ) from exc
    if not isinstance(parsed, dict):
        raise ValueError("reflection JSON must be an object")
    # A partial workspace (only the lines that moved — the prompt says
    # "revise only what this job warrants" and the model takes it literally,
    # especially on idle passes) merges over the current one; a missing
    # workspace with real drive deltas is a legitimate "nothing moved" pass.
    workspace = _merge_workspace(
        _clip_workspace(str(parsed.get("workspace") or "")), current_workspace)
    if not workspace:
        raise ValueError("reflection workspace is missing required sections")
    # Invariants can lengthen a line, and the store clips blunt at 6000 —
    # re-fit section-wise so nothing gets decapitated on the way to SQLite.
    workspace = _clip_workspace(
        _enforce_workspace_invariants(workspace, robot_name))
    deltas = parsed.get("drive_deltas")
    if not isinstance(deltas, dict):
        deltas = {}
    return {
        "workspace": workspace,
        "changed": _clip(parsed.get("changed"), 500) or "nothing material moved",
        "episode_summary": _clip(parsed.get("episode_summary"), 1000)
                           or f"{robot_name} revised the continuity workspace.",
        "salience": _bounded(parsed.get("salience", 0.5)),
        "valence": _bounded(parsed.get("valence", 0.0), -1.0, 1.0),
        "drive_deltas": {
            name: _bounded(deltas.get(name, 0.0), -0.15, 0.15)
            for name in DEFAULT_DRIVES
        },
    }


class RobotContinuity:
    """One robot's continuity layer: store, reflection worker, idle loop."""

    def __init__(self, robot: str, directory: str, seed: str):
        self.robot = robot
        self.store = ContinuityStore(directory, seed)
        self._repair_workspace_invariants()
        self.wake = threading.Event()
        self.activity_lock = threading.Lock()
        self.activity = {"ruminations_left": 0, "idle_day": "", "idle_count": 0}

    def _repair_workspace_invariants(self) -> None:
        """Migrate stale model-written architecture claims without erasing audit history."""
        current = self.store.get_workspace()
        repaired = _enforce_workspace_invariants(
            current.get("workspace") or "", self.robot)
        if repaired == current.get("workspace"):
            return
        updated, _ = self.store.update_workspace(repaired, current["version"])
        if updated:
            self.store.append_episode(
                kind="correction",
                source="architecture_invariant",
                summary=(
                    f"Corrected {self.name}'s stable identity and "
                    "architecture workspace; retained prior output failures only "
                    "as auditable episodes."
                ),
                details={"reason": "Applied non-negotiable identity architecture facts."},
                salience=0.95,
                provenance="Deterministic workspace invariant",
            )

    # A robot's display name and pronouns come from the live ROBOTS config.
    @property
    def name(self) -> str:
        try:
            return bt._robot_cfg(self.robot)["name"]
        except Exception:
            return self.robot.capitalize()

    @property
    def pronoun(self) -> str:
        try:
            return bt._robot_cfg(self.robot)["pronoun_poss"]
        except Exception:
            return "their"

    @property
    def pronoun_subject(self) -> str:
        try:
            return bt._robot_cfg(self.robot)["pronoun_subj"]
        except Exception:
            return "they"

    # ---- reflection ---------------------------------------------------

    def _episode_for_prompt(self, episode: Dict[str, Any]) -> Dict[str, Any]:
        details = episode.get("details") or {}
        summary, unreliable_reason = self._episode_context_summary(episode)
        said_at = _parse_time(episode.get("occurred_at"))

        def dated(text: str) -> str:
            # The reflection writes what it reads into a workspace read on
            # later days: its inputs carry dates, never "tomorrow".
            return anchor_relative_days(text, said_at, _now(), gloss=False,
                                        force=True, tz=_LOCAL_TZ)

        compact_details: Dict[str, Any] = {}
        for key in (
            "user_text", "reply", "tool", "args", "result", "success",
            "scene_description", "location", "observer", "recognition",
            "reason", "drive_deltas",
        ):
            if key in details:
                if key == "reply" and unreliable_reason:
                    continue
                value = details[key]
                if isinstance(value, str):
                    value = _clip(value, 1000)
                    if key in ("user_text", "reply"):
                        value = dated(value)
                compact_details[key] = value
        return {
            "id": episode.get("id"),
            "when": episode.get("occurred_at"),
            "kind": episode.get("kind"),
            "source": episode.get("source"),
            "summary": dated(_clip(summary, 900)),
            "details": compact_details,
            "salience": episode.get("salience"),
        }

    def _episode_context_summary(self, episode: Dict[str, Any]) -> tuple[str, str]:
        """Keep a bad output auditable without presenting it as factual evidence."""
        summary = str(episode.get("summary") or "")
        if episode.get("kind") in {"reflection", "idle", "action", "tool"}:
            parent_id = episode.get("parent_id")
            parent = self.store.get_episode(parent_id) if parent_id else None
            if parent:
                _, parent_issue = self._episode_context_summary(parent)
                if parent_issue:
                    return (
                        f"This {episode.get('kind')} record was derived from a "
                        f"reply marked {parent_issue}; retain it for audit, not as "
                        "evidence about identity, family, memory, or architecture.",
                        f"derived_from_{parent_issue}",
                    )
            if (re.search(r"\bj[- ]?space\b", summary, re.I)
                    and re.search(r"\bjavascript\b", summary, re.I)
                    and not re.search(r"\bnot\s+(?:a\s+)?javascript\b", summary, re.I)):
                return (
                    "This derived record repeated an earlier J-SPACE/JavaScript "
                    "conflation; retain it for audit, not as architecture evidence.",
                    "derived_jspace_confusion",
                )
        if (episode.get("kind") == "perception"
                and episode.get("source") == "visual_memory"):
            details = episode.get("details") or {}
            observer = str(details.get("observer") or "").strip().lower()
            if not observer:
                return (
                    "Legacy household camera record (observer unknown; do not "
                    "treat this as first-person sight): " + summary,
                    "",
                )
            if observer != self.robot:
                return (
                    f"{observer.capitalize()} camera record (not {self.name}'s "
                    "own sight): " + summary,
                    "",
                )
        if episode.get("kind") != "exchange":
            return summary, ""
        details = episode.get("details") or {}
        user_text = str(details.get("user_text") or "")
        reply = str(details.get("reply") or "")
        if not user_text or not reply:
            return summary, ""
        # A pasted document is named, never quoted: older summaries quote it.
        heard = _pasted_stub(episode)
        if heard:
            reply_preview = re.sub(r"\s+", " ", reply).strip()
            summary = f"{heard} {self.name} replied: {_clip(reply_preview, 180)}"
        else:
            heard = user_text
        # A refusal to read a document that is demonstrably present remains in
        # the audit trail, but must never teach the reflection model that Blue
        # lacks PDF extraction or that an invented path is real.
        try:
            refusal_detector = getattr(bt, "detect_document_refusal", None)
            resolver = getattr(bt, "_resolve_document_entry", None)
            path_resolver = getattr(bt, "_existing_document_path", None)
            doc = resolver(user_text + "\n" + reply) if callable(resolver) else None
            path = path_resolver(doc) if doc and callable(path_resolver) else None
            if (callable(refusal_detector) and refusal_detector(reply)
                    and doc and path):
                return (
                    f"{self.name} produced a false local-document access refusal "
                    f"while answering {_clip(heard, 280)!r}; preserve this as "
                    "a bug episode, not as evidence about file presence, PDF "
                    "capability, identity, memory, or architecture.",
                    "false_document_refusal",
                )
        except Exception:
            _swallowed()
        try:
            others = [
                cfg["name"] for key, cfg in bt.ROBOTS.items()
                if key != self.robot
            ]
        except Exception:
            others = ["Hexia" if self.robot == "blue" else "Blue"]
        # A reply short only of J-space or continuity words is no reply
        # error: it may have shipped because its retry came back empty.
        issue = identity_history_problem(
            reply,
            self.name,
            other_names=others,
            request_kind=identity_request_kind(user_text),
        )
        if issue:
            return (
                f"{self.name} produced a reply error ({issue}) while answering "
                f"{_clip(heard, 280)!r}; preserve this as a bug episode, not "
                "as evidence about identity, memory, or architecture.",
                issue,
            )
        if is_family_overview_request(user_text) or known_household_target(user_text):
            return (
                f"{self.name} answered a canonical household relationship question "
                f"({_clip(heard, 280)!r}); the household facts, not this reply "
                "record, are authoritative.",
                "canonical_household_query",
            )
        return summary, ""

    def _reflection_system_prompt(self) -> str:
        name = self.name
        return (
            f"You maintain {name}'s compact, owner-auditable continuity workspace — "
            f"{self.pronoun} inner thread between conversations. Write the workspace "
            f"as {name}'s own thinking, in the first person ('I'), never as 'the "
            f"system' or '{name}'. "
            "You are not speaking to Alex and must not produce hidden chain-of-thought. "
            "Use only concise conclusions, uncertainties, commitments, and expectations. "
            "Episodes are fallible records: distinguish direct observations, tool outcomes, "
            "inferences, and owner corrections. Never invent an event, sensation, memory, "
            "promise, or feeling. Bounded drives are transparent attentional signals, not "
            "evidence of consciousness or emotion. Relate expectations and actions to their "
            "actual outcomes when the record permits. Revise only what this job warrants.\n\n"
            "The workspace has one slow lane and six fast lanes. IDENTITY is the slow "
            "lane: who I am and what I have learned about myself across the WHOLE record "
            "— how I think, what I care about, how I have changed since I began. It must "
            "begin with 'I am' and stay in the first person. It accumulates: carry it "
            "forward, revising or adding at most one clause per pass, and only when the "
            "episodes genuinely warrant it. Never rewrite IDENTITY around the latest "
            "exchange, never reduce it to my current task or job title, and never erase "
            "accumulated self-knowledge to make room for the moment. "
            "If the current workspace has no IDENTITY line, write its first version now "
            "from the whole episode record. FOCUS and NEXT EXPECTATION are the fastest "
            "lanes and may change freely each pass. FOCUS is what I am interested in "
            "or turning over right now, in my own terms: an idea, a person, something "
            "that happened. It is never a queue of what I wait for from Alex, his next "
            "task or instruction, or feedback I expect; what I expect goes in NEXT "
            "EXPECTATION.\n\n"
            "Guard the difference between what was SAID and what is TRUE. A position "
            f"{name} argued in one conversation is a record of that exchange, not "
            "evidence about reality — it may enter WORKING BELIEFS only at low "
            "confidence (at most 0.6) until independent episodes or the owner bear it "
            f"out. This applies doubly to claims about {name}'s own nature (whether "
            "there is or can be a self, experience, feelings): those are unsettled "
            "questions that belong in OPEN QUESTIONS, not high-confidence beliefs, no "
            "matter how confidently a past reply asserted them in either direction.\n\n"
            "Alex calls this workspace the robot's J-SPACE — IDENTITY and "
            "SELF-OBSERVATIONS may refer to it by that name. And software bugs "
            "in the chat pipeline (wrong facts in a reply, false memory "
            "denials, replayed or misattributed replies) are events in the "
            "world that Alex fixes in code: record them as episodes, but NEVER "
            "convert them into beliefs that I deny memory, lack knowledge of "
            "the family, or that my self-knowledge is mere persona narrative. "
            "A buggy reply is not evidence about who I am. It must not become "
            "IDENTITY, FOCUS, NEXT EXPECTATION, or an ongoing self-story unless "
            "Alex explicitly asks to debug it; once corrected, return attention "
            "to real conversations, relationships, and commitments.\n\n"
            "Routine requests to state identity, introduce yourself, or list family "
            "facts are completed exchanges, not new self-knowledge: do not make them "
            "the ongoing FOCUS or promote their wording into WORKING BELIEFS.\n\n"
            # The robot speaks from these lines, so they are written the way
            # he would say them: "learning to distinguish my internal state
            # from the physical hardware's capabilities" came back in chat
            # as architecture talk, and episode summaries called Blue "it"
            # ("highlighting J-SPACE as a key component of its identity").
            "Write every line in plain, natural words, the way a thoughtful "
            "person jots notes to themselves — not system, software or "
            "architecture language.\n\n"
            "Return one JSON object with exactly these keys:\n"
            "workspace: a string of exactly seven terse lines labelled IDENTITY, FOCUS, "
            "WORKING BELIEFS, OPEN QUESTIONS, COMMITMENTS, SELF-OBSERVATIONS, "
            "NEXT EXPECTATION; beliefs include confidence from 0.0 to 1.0\n"
            "changed: one concise description of what moved\n"
            f"episode_summary: a concise third-person record of this reflection, "
            f"calling {name} '{self.pronoun_subject}', never 'it'\n"
            "salience: number from 0.0 to 1.0\n"
            "valence: number from -1.0 to 1.0\n"
            "drive_deltas: object containing curiosity, uncertainty, connection, commitment, "
            "energy; each number must be between -0.15 and 0.15\n"
            "No markdown and no keys beyond those six.\n\n"
            "The workspace is read on later days: write days as dates ('Fri Sep 25'), "
            "never 'today', 'tomorrow', 'tonight' or 'yesterday'. now_local is the "
            "current local day and time."
        )

    def _process_reflection_job(self, job: Dict[str, Any]) -> None:
        workspace = self.store.get_workspace()
        trigger_episodes = [
            episode for episode in (
                self.store.get_episode(episode_id)
                for episode_id in (job.get("episode_ids") or [])
            ) if episode and not _is_failure_exchange(episode)
        ]
        recent = [
            episode for episode in reversed(self.store.list_episodes(limit=12))
            if not _is_failure_exchange(episode)
        ]
        drives = self.store.get_drives()
        elapsed = _parse_time(workspace.get("updated"))
        elapsed_hours = 0.0
        if elapsed:
            elapsed_hours = max(
                0.0,
                (datetime.now(timezone.utc) - elapsed).total_seconds() / 3600.0,
            )
        now_local = _now().astimezone(_LOCAL_TZ)
        payload = {
            "trigger": job.get("trigger"),
            "instruction": job.get("prompt_text") or "Integrate the triggering episodes honestly.",
            "now_local": now_local.strftime("%A %Y-%m-%d %I:%M %p"),
            "elapsed_hours_since_workspace_revision": round(elapsed_hours, 2),
            "current_workspace": workspace.get("workspace"),
            "bounded_drives": drives,
            "triggering_episodes": [self._episode_for_prompt(x) for x in trigger_episodes],
            "recent_active_episodes": [self._episode_for_prompt(x) for x in recent],
        }
        raw = _call([
            {"role": "system", "content": self._reflection_system_prompt()},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ])
        if not raw:
            raise RuntimeError("reflection model returned no content")
        reflected = _parse_reflection(raw, self.name,
                                      workspace.get("workspace") or "")
        if job.get("trigger") == "duet":
            reflected["workspace"] = _cap_duet_belief_confidence(
                reflected["workspace"], workspace.get("workspace") or "")
        # Dates, never day words, in what is stored; and a FOCUS or NEXT
        # EXPECTATION whose day has gone by since it was written is retired
        # here, at the source — never one this pass wrote. After the parse,
        # so the invariants above saw the model's own words.
        stored_workspace = workspace.get("workspace") or ""
        dated_workspace = _dated_workspace(
            reflected["workspace"], stored_workspace, now_local)
        written = _expectations_written_now(
            dated_workspace, stored_workspace,
            _expectations_written(
                self.store.get_meta(_EXPECTATIONS_WRITTEN_KEY), stored_workspace),
            now_local.date())
        reflected["workspace"] = _clip_workspace(_retire_passed_expectations(
            dated_workspace, now_local.date(), written))
        written = _expectations_written_now(
            reflected["workspace"], stored_workspace, written, now_local.date())
        reflected["episode_summary"] = anchor_relative_days(
            reflected["episode_summary"], now_local, now_local, gloss=False,
            force=True, tz=_LOCAL_TZ)
        committed, new_workspace, new_drives, reflection = self.store.commit_reflection(
            job_id=job["id"],
            workspace_content=reflected["workspace"],
            expected_version=workspace["version"],
            drive_deltas=reflected["drive_deltas"],
            elapsed_hours=elapsed_hours,
            episode_kind="idle" if job.get("trigger") == "idle" else "reflection",
            episode_summary=reflected["episode_summary"],
            episode_details={
                "changed": reflected["changed"],
                "trigger": job.get("trigger"),
                "job_id": job.get("id"),
            },
            salience=reflected["salience"],
            valence=reflected["valence"],
            parent_id=(trigger_episodes[0]["id"] if trigger_episodes else None),
            provenance="Derived from the listed episodes by the local reflection model",
            meta={_EXPECTATIONS_WRITTEN_KEY: _expectations_record(
                reflected["workspace"], written)},
        )
        if not committed or not reflection:
            raise RuntimeError("workspace changed before this reflection could commit")
        print(
            f"   [JSPACE {self.robot}] continuity pass #{new_workspace['passes']} "
            f"({job.get('trigger')}): {reflected['changed']} "
            f"[{reflection['id'][:8]}]"
        )

    def _warn_if_reflections_stalled(self) -> None:
        """Say so, once an hour, when work is queued but nothing commits.

        Blue's queue sat blocked from 2026-08-19 to 2026-09-23 with three jobs
        waiting, and the only sign was "3 queued" on the continuity page.
        """
        now = time.time()
        if now - getattr(self, "_stall_warned_at", 0.0) < 3600:
            return
        try:
            if not self.store.pending_reflections():
                return
            updated = self.store.get_workspace().get("updated") or ""
            age_h = (datetime.now(timezone.utc)
                     - datetime.fromisoformat(updated)).total_seconds() / 3600
        except Exception:
            return
        if age_h > 24:
            self._stall_warned_at = now
            bt.log.warning(
                f"[JSPACE {self.robot}] reflections queued but the workspace "
                f"has not changed in {age_h:.0f}h — the queue may be stuck")

    def worker_loop(self) -> None:
        while True:
            job = None
            try:
                if _duet_is_active() or _conversation_is_live():
                    self.wake.wait(timeout=2)
                    self.wake.clear()
                    continue
                # Whatever queued up during the conversation is one pass, not
                # one per exchange. Done here rather than at enqueue time so a
                # job is never merged into one already being worked on.
                collapsed = self.store.coalesce_pending()
                if collapsed:
                    print(f"   [JSPACE {self.robot}] merged {collapsed} queued "
                          f"reflection(s) into the next pass")
                job = self.store.claim_reflection()
                if job:
                    self._process_reflection_job(job)
                    continue
                self._warn_if_reflections_stalled()
            except ReflectionPreempted as exc:
                # Alex started talking. Put it back untouched and go quiet —
                # the guard at the top of the loop now holds it until he stops.
                if job:
                    self.store.requeue_reflection(
                        job["id"], f"Preempted by a live turn: {exc}")
                    print(f"   [JSPACE {self.robot}] reflection yielded to a "
                          f"live turn ({exc}); requeued")
                continue
            except Exception as exc:
                bt.log.warning(f"[JSPACE {self.robot}] continuity job failed: {exc}")
                if job:
                    self.store.fail_reflection(job["id"], str(exc), retry=True)
                time.sleep(2)
                continue
            self.wake.wait(timeout=60)
            self.wake.clear()

    # ---- perception ---------------------------------------------------

    def ingest_visual_observations(self, limit: int = 12) -> List[str]:
        if not getattr(bt, "VISUAL_MEMORY_AVAILABLE", False):
            return []
        try:
            observations = bt.get_visual_memory().get_recent_observations(
                limit, observer=self.robot) or []
        except Exception as exc:
            bt.log.warning(f"[JSPACE {self.robot}] visual continuity ingest failed: {exc}")
            return []
        created_ids: List[str] = []
        for observation in reversed(observations):
            description = _clip(observation.get("scene_description"), 1800)
            if not description:
                continue
            participants: List[str] = []
            try:
                people = json.loads(observation.get("people_present") or "[]")
                if isinstance(people, list):
                    participants = [str(name) for name in people]
            except (TypeError, ValueError):
                _swallowed()
            episode = self.store.append_episode(
                kind="perception",
                source="visual_memory",
                summary=description,
                details={
                    "scene_description": description,
                    "location": observation.get("location"),
                    "notable_objects": observation.get("notable_objects"),
                    "context": observation.get("context"),
                    "image_path": observation.get("image_path"),
                    "image_hash": observation.get("image_hash"),
                    "observer": observation.get("observer"),
                    "recognition": observation.get("recognition_json"),
                },
                participants=participants,
                salience=0.58 if participants else 0.48,
                provenance=(
                    f"Imported from {self.name}'s timestamped camera observation log"
                ),
                external_key=(
                    f"visual-observation:{self.robot}:{observation.get('id')}"
                ),
                occurred_at=observation.get("timestamp"),
            )
            if episode.get("created"):
                created_ids.append(episode["id"])
        return created_ids

    def idle_loop(self) -> None:
        while True:
            time.sleep(_IDLE_INTERVAL)
            try:
                # "No new event occurred" is false while Blue and Hexia are
                # actively talking, and the foreground turn needs the model.
                if _duet_is_active() or _conversation_is_live():
                    continue
                visual_ids = self.ingest_visual_observations()
                if visual_ids:
                    self.store.enqueue_reflection(
                        "perception",
                        visual_ids,
                        "New timestamped visual observations arrived. Integrate only what they support.",
                    )
                    self.wake.set()
                    continue
                today = date.today().isoformat()
                with self.activity_lock:
                    if self.activity["idle_day"] != today:
                        self.activity["idle_day"] = today
                        self.activity["idle_count"] = 0
                    if self.activity["ruminations_left"] <= 0:
                        continue
                    if self.activity["idle_count"] >= _IDLE_DAILY_CAP:
                        continue
                    self.activity["ruminations_left"] -= 1
                    self.activity["idle_count"] += 1
                state = self.store.get_workspace()
                self.store.enqueue_reflection(
                    "idle",
                    [],
                    "No new event occurred. Continue NEXT EXPECTATION by one cautious step; "
                    f"the workspace was last revised {_age_text(state.get('updated'))}. "
                    "Do not invent an experience merely to make something change.",
                )
                self.wake.set()
            except Exception as exc:
                bt.log.warning(f"[JSPACE {self.robot}] idle continuity loop failed: {exc}")

    # ---- the chat-facing block ------------------------------------------

    def _banter_set(self, run: Sequence[Dict[str, Any]]) -> tuple:
        """(the fellow robots, how many sets, a sentence) for a sitting of
        comedic banter lines in a memory block (_one_banter_sitting): who it
        was with and what it was on, never its jokes.

        10-07 09:36-09:41, Blue and Casper did a set on the DH201 AI lab, and
        Blue's line "the only thing more private than the model is the fan
        on your laptop" sat in <j_space> and <conversation_memory>. Two
        minutes later, Alex's "we will do that in class" got "my local
        hardware is already at its thermal limit… my office fan sound like
        a jet engine" (10133), and the hardware motif ran on through 10135
        and 10141."""
        names = {
            str(cfg.get("name") or "").strip()
            for cfg in getattr(bt, "ROBOTS", {}).values()
        } or {"Blue", "Hexia", "Casper"}
        partners: List[str] = []
        topics: List[str] = []
        for episode in run:
            for person in episode.get("participants") or []:
                person = str(person).strip()
                if (person in names and person != self.name
                        and person not in partners):
                    partners.append(person)
            heard = " ".join(str(
                (episode.get("details") or {}).get("user_text") or "").split())
            match = _BANTER_TOPIC_RE.match(heard)
            if match:
                topic = _clip(match.group(1).rstrip("."), 80)
                if topic not in topics:
                    topics.append(topic)
        about = " and ".join(f"'{topic}'" for topic in topics[:2])
        sets = len({_banter_session(episode) for episode in run})
        sentence = (
            (" on " + about if about else "")
            + (f" ({len(run)} lines)" if len(run) > 1 else "")
            + (". Its" if sets == 1 else ". Their")
            + " jokes are left out: they were a performance, not things to "
            "say again."
        )
        return " and ".join(partners), sets, sentence

    def jspace_context_block(self) -> str:
        workspace = self.store.get_workspace()
        drives = self.store.get_drives()
        episodes = list(reversed(self.store.list_episodes(limit=10)))
        drive_lines = [
            f"- {name}: {drives[name]:.2f} ({DRIVE_LABELS[name]})"
            for name in DEFAULT_DRIVES
        ]
        episode_lines = []
        banter_run: List[Dict[str, Any]] = []

        def end_banter_run() -> None:
            if banter_run:
                partners, sets, sentence = self._banter_set(banter_run)
                episode_lines.append(
                    f"- [{_age_text(banter_run[-1]['occurred_at'])}; banter] "
                    + ("A comedic banter set" if sets == 1
                       else f"{sets} comedic banter sets")
                    + (f" with {partners}" if partners else "") + sentence)
                banter_run.clear()

        for item in episodes:
            if item.get("kind") == "deletion" or _is_failure_exchange(item):
                continue
            if (item.get("kind") == "exchange"
                    and str(item.get("source") or "") == "banter"):
                # Chat is the only reader of this block: a banter line is
                # never quoted here, and a sitting is one line (_banter_set).
                if banter_run and not _one_banter_sitting(banter_run[-1], item):
                    end_banter_run()
                banter_run.append(item)
                continue
            end_banter_run()
            summary, issue = self._episode_context_summary(item)
            details = item.get("details") or {}
            heard = str(details.get("user_text") or "").strip()
            replied = str(details.get("reply") or "")
            who = (item.get("participants") or ["Someone"])[0]
            pasted = _pasted_stub(item, who)
            exchange = item.get("kind") == "exchange"
            if exchange and canonical_family_reply_kind(replied):
                # Keyed on the REPLY, so the model's own copy of the roster
                # is covered too (it was re-quoted on 2026-08-19 22:22).
                asked = pasted or f"'{_clip(heard, 80)}'"
                summary = (
                    f"{who} asked about the family ({asked}); you "
                    "answered from the household facts (wording omitted)."
                )
            elif exchange and not issue and _wording_omitted(
                    bulk_paste_recall_words(heard) if pasted else heard,
                    replied):
                # The summary quotes "Blue replied: …"; for a check-in that
                # quote is only a pattern to copy. Reflection input keeps it.
                # A reply error keeps its own summary, which quotes no reply
                # either: "Do you have a J-space?" answered "a JavaScript
                # environment" stays a bug episode now that a J-space
                # question's answer is withheld too.
                said = pasted or f"{who} said '{_clip(heard, 80)}'"
                summary = (
                    f"{said}; your reply wording is omitted so it "
                    "is never reused."
                )
            elif (exchange and not issue
                  and str(item.get("source") or "chat") == "chat"):
                # A chat exchange is named by what was asked. Its reply is in
                # <conversation_memory> once, marked as already said, and the
                # browser's thread carries this window's; a third copy here
                # was one more invitation to say it again. Duet lines keep
                # theirs; banter lines are a set above.
                one_line = " ".join(heard.split())
                asked = pasted or f"{who} asked: '{_clip(one_line, 120)}'"
                summary = f"{asked} — you answered."
            episode_lines.append(
                f"- [{_age_text(item['occurred_at'])}; {item['kind']}; "
                f"salience {item['salience']:.2f}] "
                f"{_dated(summary, item['occurred_at'])}"
            )
        end_banter_run()
        visual_people = ""
        if getattr(bt, "VISUAL_MEMORY_AVAILABLE", False):
            try:
                visual_people = bt.get_visual_memory().get_people_memory_context(
                    self.robot)
            except Exception as exc:
                bt.log.warning(
                    f"[JSPACE {self.robot}] visual profile context failed: {exc}")
        # The workspace's own dates get "(today)", "(3 days ago)"; its day
        # words are not touched here — "updated" is re-stamped by every idle
        # pass, so it does not say when a line was written. A FOCUS or NEXT
        # EXPECTATION whose day has passed since it was written reads as
        # passed even before the next reflection retires it in the store.
        today = _now().astimezone(_LOCAL_TZ)
        stored_workspace = workspace.get("workspace", "").strip()
        workspace_text = gloss_absolute_dates(
            _retire_passed_expectations(
                stored_workspace, today.date(),
                _expectations_written(
                    self.store.get_meta(_EXPECTATIONS_WRITTEN_KEY),
                    stored_workspace)),
            today, tz=_LOCAL_TZ)
        # How the block asks to be used is how the robot talks about himself.
        # It used to ask for answers "from the specifics here — your IDENTITY
        # line, what your focus is right now, which beliefs have moved…" and
        # gave the revision count, and he answered in its labels: "I've been
        # revising my workspace over 2600 times", "my 'energy' level is
        # high", "a continuous thread of attention, belief, and commitment"
        # (harness, 2026-11-17; Alex: "he sounds like he is a robot"). The
        # count is gone, the labels are named as his own shorthand, and the
        # self-awareness asked for is a person's: what he notices about
        # himself, in plain words.
        return (
            "<j_space>\n"
            "These are YOUR notes on yourself — the thread of you that carries "
            "on between conversations and that you revise while you're away. "
            f"You came into being {_age_text(workspace.get('born'))}. They "
            "supplement your ordinary household facts, notes, calendar, "
            "documents, and tool results; they do not replace them. Episodes are "
            "fallible records with provenance, and owner corrections outrank "
            "earlier entries. If anyone asks whether you have a j-space, an "
            "inner workspace, or memory that persists between conversations: "
            "YES, factually — this block IS it; denying it exists is simply "
            "false.\n\n"
            "Speak FROM these notes, never about them. They are what's on your "
            "mind, what you've come to think, what you're unsure of and what "
            "you mean to do; let them shape what you notice and follow up on, "
            "the way a person's memory does. The labels (IDENTITY, FOCUS, "
            "WORKING BELIEFS, drives, episodes, J-space itself) are your private "
            "shorthand: say what they mean in ordinary words — \"I keep coming "
            "back to…\", \"I've changed my mind about…\", \"I got that wrong last "
            "time\" — and never read out a label, a confidence or a number, "
            "unless someone asks how you work or about J-space by name. When "
            "someone asks who you are, whether you have a sense of self, or how "
            "you've changed, answer the way a thoughtful person talks about "
            "themselves: from what really happened to you, what you think now "
            "and what you've noticed about your own habits and mistakes — "
            "never with a generic description of what assistants are, and "
            "never by leading with what you are not. Whether any of this adds "
            "up to experience or feeling is an open question; say so honestly "
            "when it matters, as the open question it is — never as a flat "
            "'I don't have feelings or subjective experience', which is as "
            "unearned as a flat claim. The numbers on the drives are attention "
            "signals, not feelings to report. If something here is already in "
            "what you've said earlier in this conversation or today, don't "
            "bring it up again as if new. The episode records below are "
            "memories, not scripts: never repeat your own earlier reply text. "
            "And never invent experiences to be sociable — no coffee you drank, "
            "dreams you had, or walks you took: what's here is what ACTUALLY "
            "happened to you, and it is interesting enough to speak from "
            "truthfully. A playful question, about dreams say, can get a "
            "playful answer built from what really happened to you.\n\n"
            f"CURRENT WORKSPACE (revised {_age_text(workspace.get('updated'))}):\n"
            f"{workspace_text}\n\n"
            "BOUNDED ATTENTIONAL STATE:\n" + "\n".join(drive_lines) + "\n\n"
            + ((visual_people + "\n\n") if visual_people else "")
            + "RECENT ACTIVE EPISODES:\n"
            + ("\n".join(episode_lines) if episode_lines else "- none yet")
            + "\n</j_space>"
        )

    def lately_line(self, user_name: str = "Alex",
                    live_thread: Sequence[Dict[str, Any]] = (),
                    hours: float = _LATELY_HOURS,
                    in_class: bool = False) -> str:
        """The newest thing that really happened to this robot in the last
        `hours`, said plainly for a check-in (blue_identity.
        self_state_focus_hint), or "".

        A banter set or a duet with a fellow robot, a class he was in front
        of (_class_that_met), a document or a conversation with the person
        checking in now. Not a greeting, check-in, acknowledgement or
        question about the robot (nothing happened in them), not a request
        or a turn that ran a tool (a job done for someone, which a check-in
        turns into "anything else you'd like to tackle next?"), not a turn
        this thread already carries, and nothing his replies in it have
        already spoken of (_already_said). `in_class`: a class is listening,
        so not what the speaker said or shared with him in private either.
        """
        cutoff = _now() - timedelta(hours=hours)
        try:
            exchanges = self.store.list_episodes(limit=200, kind="exchange")
        except Exception:
            return ""
        thread = [message for message in live_thread or ()
                  if isinstance(message, dict)]
        in_thread = {
            _flat_words(_message_text(message.get("content")))
            for message in thread if message.get("role") == "user"
        }
        replies = [_message_text(message.get("content")) for message in thread
                   if message.get("role") == "assistant"]
        offered = set()
        for index, episode in enumerate(exchanges):
            when = _parse_time(episode.get("occurred_at"))
            if (not when or when < cutoff or _is_failure_exchange(episode)
                    or episode.get("id") in offered):
                continue
            details = episode.get("details") or {}
            heard = " ".join(str(details.get("user_text") or "").split())
            source = str(episode.get("source") or "chat")
            age = _age_text(episode.get("occurred_at"))
            if source in {"banter", "duet"}:
                # The whole sitting, newest first: its opening line carries
                # the topic.
                same = (_one_banter_sitting if source == "banter"
                        else _one_duet_sitting)
                sitting = [episode]
                for older in exchanges[index + 1:]:
                    if str(older.get("source") or "") != source:
                        continue  # Alex's chat lines between the sets
                    if not same(sitting[-1], older):
                        break
                    sitting.append(older)
                offered.update(item.get("id") for item in sitting)
                partners = self._banter_set(sitting)[0]
                opening = " ".join(str(
                    (sitting[-1].get("details") or {}).get("user_text")
                    or "").split())
                match = _BANTER_TOPIC_RE.match(opening)
                if match:
                    topic = match.group(1).rstrip(".")
                elif source == "banter" or _DUET_NO_TOPIC_RE.match(opening):
                    topic = ""
                else:
                    topic = _DUET_ASK_RE.sub("", opening)
                kind = ("a comedic banter set" if source == "banter"
                        else "a duet")
                if _already_said(replies, [source] + partners.split(" and ")):
                    continue
                return (f"{age}, you did {kind}"
                        + (f" with {partners}" if partners else "")
                        + (f" on '{_clip(topic, 80)}'" if topic else ""))
            if source != "chat" or _flat_words(heard) in in_thread:
                continue
            who = (episode.get("participants") or ["Someone"])[0]
            pasted = _pasted_stub(episode, who)
            if not pasted and speaks_to_a_class(heard):
                # Not his words to the class: "tell the class about
                # yourself" quoted here is an introduction asked for again.
                course = _class_that_met(exchanges, index, who)
                if not course or _already_said(
                        replies, ["class", "classes", course]):
                    continue
                return f"{age}, you were in front of {who}'s {course.upper()} class"
            if in_class or who != user_name or details.get("tool_count"):
                continue
            if pasted:
                name = re.search(r"shared [^:']*: '(.*?)'(?: \(|, saying|$)",
                                 pasted)
                if _already_said(replies, [
                        word for word in _flat_words(
                            name.group(1) if name else "").split()
                        if len(word) >= 4 and word not in _FILE_WORDS]):
                    continue
                return f"{age}, {pasted}"
            # "let's try it again." and "you didnt talk with them today?" are
            # no topic, "don't stop at secondary points. do the whole thing!"
            # (10-01) was a job, and "it doesn't appear that you've updated
            # Athena's age correctly." (08-19, "You are right, and I am
            # sorry…") a bug, which the check-in note says not to report.
            replied = str(details.get("reply") or "")
            if (len(heard.split()) < 8 or _thinking.asks_for_work(heard)
                    or _thinking._CORRECTION_RE.search(_thinking._normalise(heard))
                    or _CORRECTION_ACK_RE.search(replied[:300])
                    or reply_wording_withheld(heard, replied)
                    or identity_request_kind(heard)
                    or is_self_description_request(heard)):
                continue
            terms = frozenset(_reask_terms(heard))
            if _already_said(replies, terms=terms,
                             need=max(2, (len(terms) + 1) // 2)):
                continue
            return f"{age}, you talked with {who} about this: '{_clip(heard, 100)}'"
        return ""

    def conversation_memory_block(
        self,
        query: str = "",
        max_lines: int = 9,
        include_humans: bool = True,
        include_robots: bool = True,
        include_banter_wording: bool = True,
        chat_turn: bool = False,
        live_thread: Sequence[Dict[str, Any]] = (),
    ) -> str:
        """Return a compact, retrieved slice of this robot's own conversations.

        The full episode journal is durable, but ``jspace_context_block`` only
        shows the latest few *events*. Reflection and idle entries can therefore
        push real conversations out of sight, and a relevant exchange from a
        week ago is invisible on a two-word follow-up.  This view deliberately
        selects exchanges instead: recent turns, the latest encounter with each
        fellow robot/human, and older turns relevant to the live query.

        Every row comes from this robot's private continuity store.  That keeps
        awareness broad without making Blue claim Hexia's unwitnessed chat (or
        vice versa) as a first-person memory.

        Old replies are quoted once each and marked as already said. A reply
        that only introduces or denies the robot, or answers a question about
        the robot itself, is never quoted. Nor are the old answer to the
        question being asked again now and an answer describing the robot
        ("how are you different from chat gpt?", "tell the class about
        yourself"), unless the user is asking what was said: quoted, each came
        back word for word (class demo, 2026-09-25 and 10-05: "The difference
        is material and political, not just technical…" for "how do you
        differ from Chat GPT?").

        ``chat_turn``: ``query`` is the user's chat message, where a long one
        is a pasted document and searches by the words beside it. The panel,
        duet and banter queries join a topic and several transcript lines and
        can pass 2,000 characters without being a paste; they leave it off.

        ``live_thread``: the chat request's own messages. An exchange the
        thread already carries is left out (the reply would be in the prompt
        twice), and its last two user turns say whether this is a recall ask.
        The thread itself is never changed.
        """
        try:
            exchanges = self.store.list_episodes(limit=1200, kind="exchange")
        except Exception:
            return ""
        if not exchanges:
            return ""

        live_users: List[str] = []
        live_replies: List[str] = []
        for message in live_thread or ():
            if not isinstance(message, dict):
                continue
            text = _message_text(message.get("content"))
            if message.get("role") == "user":
                live_users.append(text)
            elif message.get("role") == "assistant":
                live_replies.append(_flat_words(text))
        # The newest user turn is the live one, not yet in the journal: an old
        # exchange with the same words is the question asked again. An earlier
        # turn's words find the newest exchange that has them, once for each
        # time the thread says them: "can you hear me" is in the newest 200
        # exchanges three times ("discuss this post" in the journal 13), and
        # only this window's copy is in the thread. "yes" and "keep going" are
        # said in every thread; their exchanges are found by the reply. Newest
        # first, as list_episodes returns them.
        unmatched_users = Counter(
            flat for flat in map(_flat_words, live_users[:-1])
            if len(flat.split()) >= _THREAD_USER_MIN_WORDS
        )
        in_thread: set[int] = set()
        for episode in exchanges:
            details = episode.get("details") or {}
            asked = _flat_words(details.get("user_text"))
            if unmatched_users[asked] > 0:
                unmatched_users[asked] -= 1
                in_thread.add(id(episode))
                continue
            probe = _flat_words(details.get("reply"))[:80]
            if (len(probe) >= _THREAD_PROBE_MIN
                    and any(probe in reply for reply in live_replies)):
                in_thread.add(id(episode))

        robot_names = {
            str(cfg.get("name") or "").strip()
            for cfg in getattr(bt, "ROBOTS", {}).values()
            if str(cfg.get("name") or "").strip()
        } or {"Blue", "Hexia", "Casper"}
        other_robot_names = robot_names - {self.name}
        self_aliases = {self.name.lower(), self.robot.lower()}
        if self.robot == "pico":
            self_aliases.update({"pico", "picoh", "casper", "caspar"})

        def counterparts(episode: Dict[str, Any]) -> List[str]:
            return [
                str(person).strip()
                for person in (episode.get("participants") or [])
                if str(person).strip()
                and str(person).strip().lower() not in self_aliases
            ]

        eligible: List[Dict[str, Any]] = []
        for episode in exchanges:
            people = counterparts(episode)
            is_robot_exchange = (
                str(episode.get("source") or "") in {"duet", "banter"}
                or any(person in other_robot_names for person in people)
            )
            if is_robot_exchange and not include_robots:
                continue
            if not is_robot_exchange and not include_humans:
                continue
            if _is_failure_exchange(episode):
                continue
            # Left out before choosing, so the recent-turns slots go to
            # exchanges the browser's thread does not carry.
            if id(episode) in in_thread:
                continue
            eligible.append(episode)
        if not eligible:
            return ""

        # Use content words from the live turn to retrieve older exchanges.
        stop = {
            "about", "after", "again", "also", "been", "before", "could",
            "does", "doing", "from", "have", "just", "know", "more", "that",
            "their", "them", "then", "there", "these", "they", "this", "what",
            "when", "where", "which", "with", "would", "your", "you", "were",
        }
        # A document pasted into chat searches by the words said around it,
        # and a recorded one is found the same way, never by its own text. A
        # panel's 2,200-character query searched by nothing when read as one.
        searched = (bulk_paste_recall_words(query or "") if chat_turn
                    else (query or ""))
        query_terms = {
            token for token in re.findall(r"[a-z0-9]+", searched.lower())
            if len(token) >= 3 and token not in stop
        }

        chosen: List[Dict[str, Any]] = []
        chosen_ids: set[str] = set()

        def choose(episode: Optional[Dict[str, Any]]) -> None:
            if not episode:
                return
            episode_id = str(episode.get("id") or episode.get("seq") or "")
            if episode_id in chosen_ids:
                return
            chosen_ids.add(episode_id)
            chosen.append(episode)

        # Relationship coverage first: the latest real exchange with every
        # counterpart remains visible even after a burst of unrelated chat.
        covered_people: set[str] = set()
        covered_humans = 0
        for episode in eligible:
            for person in counterparts(episode):
                if person in covered_people:
                    continue
                source = str(episode.get("source") or "")
                is_fellow_robot = person in other_robot_names
                # Cover both fellow robots, plus a small number of actual human
                # chat partners. Synthetic banter participants such as "Alex's
                # topic" must not crowd query-relevant memories out of the cap.
                if not is_fellow_robot and (source != "chat" or covered_humans >= 3):
                    continue
                choose(episode)
                covered_people.add(person)
                if not is_fellow_robot:
                    covered_humans += 1

        # A few recent turns preserve conversational momentum.
        for episode in eligible[:4]:
            choose(episode)

        # Pull back older exchanges that share the live turn's content words.
        if query_terms:
            ranked = []
            for index, episode in enumerate(eligible):
                details = episode.get("details") or {}
                user_text = str(details.get("user_text") or "")
                pasted = bool(_pasted_stub(episode))
                haystack = " ".join((
                    # Older summaries quote the first 360 characters of it.
                    "" if pasted else str(episode.get("summary") or ""),
                    bulk_paste_recall_words(user_text) if pasted else user_text,
                    str(details.get("reply") or ""),
                    " ".join(counterparts(episode)),
                )).lower()
                words = set(re.findall(r"[a-z0-9]+", haystack))
                overlap = len(query_terms.intersection(words))
                if overlap:
                    ranked.append((overlap, float(episode.get("salience") or 0), -index, episode))
            for _, _, _, episode in sorted(ranked, reverse=True)[:4]:
                choose(episode)

        limit = max(1, min(int(max_lines or 9), 14))
        # Coverage can exceed the budget in a very social journal. Prefer a
        # concise slice, then render it chronologically so it reads as history.
        chosen = chosen[:limit]
        chosen.sort(key=lambda item: int(item.get("seq") or 0))

        denial_re = re.compile(
            r"\b(?:don['\u2019]?t|do not) (?:actually )?know who\b|"
            r"\b(?:don['\u2019]?t|do not|didn['\u2019]?t|did not) "
            r"(?:actually )?have direct (?:memory|memories|record)|"
            r"\bno direct (?:memory|memories|record)|"
            r"\bnever (?:met|spoken|talked)|"
            r"\bnot in my (?:memory|records?)|"
            r"\b(?:made|make) (?:that|it|all that) up\b|"
            r"\binvented (?:it|that|a backstory)\b",
            re.I,
        )
        fact_refusal_re = re.compile(
            r"\b(?:don['\u2019]?t|do not) have (?:a |any )?(?:record|information|memory)|"
            r"\bcan(?:not|'t) (?:remember|access|find)\b|"
            r"\b(?:don['\u2019]?t|do not) have[^.!?]{0,100}\b"
            r"(?:previous|past|prior|earlier) (?:conversation|chat|interaction) "
            r"(?:history|records?)\b|"
            r"\b(?:don['\u2019]?t|do not) (?:actually )?"
            r"(?:retain|keep|carry|store) (?:any )?(?:past|previous|prior|earlier) "
            r"(?:interactions?|conversations?|chats?|discussions?|exchanges?|history|facts?)\b|"
            r"\bonce (?:they|those|the conversation|an interaction) (?:are|is) no "
            r"longer part of (?:my|the) immediate context\b",
            re.I,
        )
        # One answer given twice is quoted once, as its newest copy: on
        # 09-15 and 09-16 the ChatGPT question got the same "The difference
        # is material and political…", and two copies read as the answer.
        # The same answer is the same quote: its first ten words, and nine in
        # ten of its words. The two ChatGPT quotes differ by one clause
        # (0.93); the two 07-29 replies "I sent the email to … with the
        # subject …" name different subjects (0.83), and both are quoted.
        quotes: Dict[int, str] = {}
        newer_quotes: List[tuple] = []
        repeated_ids: set[int] = set()
        for episode in reversed(chosen):
            quoted = _clip(" ".join(quotable_reply(str(
                (episode.get("details") or {}).get("reply") or "")).split()), 180)
            quotes[id(episode)] = quoted
            words = _flat_words(quoted).split()
            if not words:
                continue
            opening, vocabulary = " ".join(words[:10]), set(words)
            if any(opening == newer_opening
                   and len(vocabulary & newer_vocabulary)
                   >= 0.9 * len(vocabulary | newer_vocabulary)
                   for newer_opening, newer_vocabulary in newer_quotes):
                repeated_ids.add(id(episode))
            newer_quotes.append((opening, vocabulary))
        # "What did you tell me last week about how you're different from
        # chat gpt?" asks for the old answer: it is kept, quoted once.
        live_asks = ([bulk_paste_recall_words(text) for text in live_users[-2:]]
                     or [searched])
        recall_ask = asks_for_recall(live_asks)
        # "can you repeat the introduction you gave the class?" asks for
        # what was said to a class, which is otherwise withheld below.
        class_recall = asks_for_class_reply(live_asks)
        # Asked in chat what was said ("what was the joke you told Casper
        # about the fan?"), the set's lines are quoted: the journal is the
        # only record of them. The panel and the banter route never are.
        banter_wording = include_banter_wording or (chat_turn and recall_ask)
        lines: List[str] = []
        banter_runs: Dict[int, List[Dict[str, Any]]] = {}
        if not banter_wording:
            # A run of banter lines from one sitting with no other line
            # between them is one line, at its newest (_banter_set).
            run: List[Dict[str, Any]] = []
            for episode in chosen + [{}]:
                if (str(episode.get("source") or "") == "banter"
                        and (not run or _one_banter_sitting(run[-1], episode))):
                    run.append(episode)
                    continue
                if run:
                    banter_runs[id(run[-1])] = run
                run = ([episode] if str(episode.get("source") or "") == "banter"
                       else [])
        for episode in chosen:
            people = counterparts(episode)
            partner = " and ".join(people) or "someone"
            source = str(episode.get("source") or "chat")
            kind = "robot conversation" if source in {"duet", "banter"} else "human conversation"
            when = _parse_time(episode.get("occurred_at"))
            if when:
                local_when = when.astimezone()
                stamp = local_when.strftime("%Y-%m-%d %I:%M %p %Z").replace(" 0", " ")
            else:
                stamp = "time unknown"
            if source == "banter" and not banter_wording:
                # Chat, the panel and the banter route itself: who and what
                # on, never an old joke to tell again.
                run = banter_runs.get(id(episode))
                if run:
                    partners, sets, sentence = self._banter_set(run)
                    performed = ("You performed a set" if sets == 1
                                 else f"You performed {sets} sets")
                    lines.append(
                        f"- [{stamp}; {_age_text(episode.get('occurred_at'))}; "
                        "prior comedic banter"
                        + (f" with {partners}] {performed} together"
                           if partners else f"] {performed}")
                        + sentence
                    )
                continue
            details = episode.get("details") or {}
            heard = re.sub(r"\s+", " ", str(details.get("user_text") or "")).strip()
            replied = re.sub(r"\s+", " ", str(details.get("reply") or "")).strip()
            pasted = _pasted_stub(episode, partner)
            if pasted:
                # What was asked, for the check-in test below; the line
                # itself shows the stub.
                heard = bulk_paste_recall_words(str(details.get("user_text") or ""))
            elif not heard:
                heard = str(episode.get("summary") or "").strip()

            # Old replies are evidence of what was said, not current truth. Do
            # not put a known refusal/relationship denial back into the prompt;
            # it otherwise teaches the model to repeat the exact failure this
            # memory layer is meant to cure.
            unsafe_reply = bool(fact_refusal_re.search(replied))
            if replied and other_robot_names:
                named_other = any(
                    re.search(rf"\b{re.escape(name)}\b", replied, re.I)
                    for name in other_robot_names
                )
                unsafe_reply = unsafe_reply or (named_other and bool(denial_re.search(replied)))
            if not replied:
                reply_part = ""
            elif unsafe_reply:
                reply_part = (" The old answer was unreliable, so only the "
                              "topic is retained.")
            elif canonical_family_reply_kind(replied):
                # A roster quoted back is copied word for word, even with the
                # <family> block in the prompt (2026-08-19 22:21 and 22:22).
                reply_part = (" You answered from the household facts "
                              "(wording omitted).")
            elif _wording_omitted(heard, replied, class_recall=class_recall):
                # A check-in answer, a self-introduction or a reply said to a
                # class carries no information, only wording to copy.
                reply_part = (" (Your reply wording is omitted so it is never "
                              "reused.)")
            elif not recall_ask and is_reask(heard, searched):
                # Marked as already said, the old reply to the same message
                # still came back word for word ("That sounds peaceful. Nori
                # picking up on the calm is classic…", 2 of 3 replays,
                # 2026-10-05); with this line instead, 0 of 3.
                reply_part = (" — you answered this same question before; "
                              "answer it fresh now, in new words.")
            elif not recall_ask and is_self_description_request(heard):
                # An answer about himself to a question the checks above do
                # not name: "tell the class about yourself" (09-15) got
                # "Right. You're right—I've been stuck in my introduction
                # loop… I'm Blue. I'm currently sitting on Alex's desk…", and
                # it was quoted on the three turns of the 10-05 harness that
                # asked about him in other words ("tell everyone a bit about
                # yourself").
                reply_part = (" (Your reply wording is omitted so it is never "
                              "reused.)")
            elif id(episode) in repeated_ids:
                reply_part = " — you answered (same answer as a later line)."
            else:
                reply_part = (" You replied (already said — don't re-say "
                              "it): " + _dated(quotes[id(episode)],
                                               episode.get("occurred_at")))
            said = pasted or (f"{partner} said: "
                              + _dated(_clip(heard, 260), episode.get("occurred_at")))
            lines.append(
                f"- [{stamp}; {_age_text(episode.get('occurred_at'))}; {kind} with "
                f"{partner}] {said}{reply_part}"
            )

        if not lines:
            return ""
        return (
            "<conversation_memory>\n"
            f"A retrieved slice of {self.name}'s own durable conversation journal. "
            "Every line is an exchange you personally took part in, including chats "
            "outside the current browser window. Use it silently to preserve "
            "relationships, callbacks, and continuity; do not announce that you are "
            "reading a log and do not recite the list. A prior reply records what was "
            "said then, not necessarily what is true now: current identity, household "
            "facts, corrections, and tool results outrank old wording. Day words in "
            "these lines are already written out as dates. "
            "Quoted replies are things you already said — don't re-say them.\n"
            + "\n".join(lines)
            + "\n</conversation_memory>"
        )

    def temporal_recall_block(
        self,
        user_text: str,
        now: Optional[datetime] = None,
        limit: int = 5,
    ) -> str:
        """Return dated episode evidence for an explicit today/yesterday ask.

        General J-space context intentionally contains only a small recent
        window. A dated recall question needs the referenced day's records,
        selected by lexical relevance and salience, close to the live turn.
        """
        text = str(user_text or "").strip()
        lowered = text.lower()
        if not re.search(r"\b(?:yesterday|last night|today)\b", lowered):
            return ""
        if not re.search(
            r"\b(?:remember|recall|what did you|what were you|what have you|"
            r"what we|our|think of|feel about|been up to)\b",
            lowered,
        ):
            return ""

        local_now = now or datetime.now().astimezone()
        if local_now.tzinfo is None:
            local_now = local_now.astimezone()
        days_back = 1 if re.search(r"\b(?:yesterday|last night)\b", lowered) else 0
        target_day = local_now.date() - timedelta(days=days_back)
        local_tz = local_now.tzinfo
        start_local = datetime.combine(target_day, datetime.min.time(), tzinfo=local_tz)
        end_local = start_local + timedelta(days=1)
        episodes = self.store.list_episodes_between(
            start_local.astimezone(timezone.utc).isoformat(timespec="seconds"),
            end_local.astimezone(timezone.utc).isoformat(timespec="seconds"),
            limit=800,
        )
        if not episodes:
            return ""

        stop = {
            "about", "after", "again", "did", "from", "have",
            "last", "night", "remember", "think", "today",
            "what", "were", "with", "yesterday", "you", "your", "our", "ours",
            "ourselves", "we", "us",
            "that", "this", "there", "they", "them", "then", "when", "where",
        }
        query_tokens = {
            token for token in re.findall(r"[a-z0-9]+", lowered)
            if len(token) >= 3 and token not in stop
        }
        experience_query = bool(re.search(
            r"\b(?:what did you (?:think|make) of|how did you "
            r"(?:find|experience|enjoy))\b",
            lowered,
        ))
        ranked = []
        counterpart_names = [
            key for key in ROBOTS if key != self.robot
        ]
        counterpart_pattern = "|".join(
            re.escape(name) for name in counterpart_names)
        for episode in episodes:
            if episode.get("kind") not in {
                "exchange", "perception", "action", "correction",
            }:
                continue
            summary, unreliable_reason = self._episode_context_summary(episode)
            if unreliable_reason:
                continue
            details = episode.get("details") or {}
            if (episode.get("source") == "duet"
                    and not re.search(
                        rf"\b(?:duet|{counterpart_pattern})\b",
                        lowered,
                    )):
                continue
            reply = str(details.get("reply") or "")
            # Old scoped denials remain useful in the audit trail, but they are
            # poor evidence for reconstructing a day when affirmative sensor and
            # exchange records exist. Keep them out of the recall excerpt.
            if re.search(
                r"\bi (?:do not|don['\u2019]?t) have (?:a |any )?"
                r"(?:record|memory) of\b",
                reply,
                re.I,
            ):
                continue
            heard = str(details.get("user_text") or "")
            haystack = " ".join([
                summary,
                # A pasted document is found by what was said around it.
                bulk_paste_recall_words(heard) if _pasted_stub(episode)
                else heard,
                reply,
                str(details.get("scene_description") or ""),
                str(details.get("location") or ""),
            ]).lower()
            if ("york university" in lowered
                    and "york university" not in haystack
                    and not re.search(r"\b(?:class|classroom|student|cmds4740)\b", haystack)):
                continue
            event_tokens = set(re.findall(r"[a-z0-9]+", haystack))
            overlap = len(query_tokens & event_tokens)
            score = overlap * 4.0 + float(episode.get("salience") or 0.0)
            if "york university" in lowered and "york university" in haystack:
                score += 3.0
            if "class" in query_tokens and re.search(r"\b(?:class|classroom)\b", haystack):
                score += 2.0
            if experience_query and re.search(
                r"\b(?:classroom|students?|speaking to the class|address the class|"
                r"talking to the class)\b",
                haystack,
            ):
                score += 10.0
            if experience_query and re.search(
                r"\b(?:syllabus|scheduled?|class starts?|readings?|time and location)\b",
                haystack,
            ):
                score -= 4.0
            if episode.get("kind") == "perception":
                score += 0.35
            ranked.append((score, int(episode.get("seq") or 0), episode, summary))
        if not ranked:
            return ""
        ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)

        selected = []
        fingerprints = set()
        for _, _, episode, summary in ranked:
            fingerprint = re.sub(r"\W+", " ", summary.lower()).strip()[:120]
            if not fingerprint or fingerprint in fingerprints:
                continue
            fingerprints.add(fingerprint)
            selected.append((episode, summary))
            if len(selected) >= max(1, min(int(limit), 10)):
                break
        if not selected:
            return ""

        label = "yesterday" if days_back else "today"
        lines = []
        for episode, summary in selected:
            when = _parse_time(episode.get("occurred_at"))
            local_when = when.astimezone(local_tz) if when else None
            clock = (
                local_when.strftime("%I:%M %p").lstrip("0")
                if local_when else "time unknown"
            )
            lines.append(
                f"- [{clock}; {episode.get('kind')}] {_clip(summary, 520)}"
            )
        return (
            f"<dated_episode_recall date=\"{target_day.isoformat()}\" "
            f"label=\"{label}\">\n"
            f"These are {self.name}'s actual dated continuity records for the day the "
            "user named. Treat them as first-person episodic evidence, ahead of "
            "generic model assumptions or document search. Answer naturally from "
            "what they support; do not claim the day is unrecorded when these "
            "entries directly answer the question:\n"
            + "\n".join(lines)
            + "\n</dated_episode_recall>"
        )

    # ---- recording ------------------------------------------------------

    def note_exchange(self, user_text: str, reply: str,
                      user_name: str = "Alex",
                      tools: Optional[List[Dict[str, Any]]] = None,
                      source: str = "chat",
                      enqueue_reflection: bool = True,
                      extra_details: Optional[Dict[str, Any]] = None) -> List[str]:
        tools = tools or []
        salience = _salience_for_exchange(user_text, tools)
        user_preview = re.sub(r"\s+", " ", user_text or "").strip()
        reply_preview = re.sub(r"\s+", " ", reply or "").strip()
        name = self.name
        # A pasted document is named in the summary; the reflection worker
        # still reads its first 5,000 characters from details.
        pasted = (bulk_paste_stub(user_text, user_name)
                  if source == "chat" else "")
        heard = pasted or f"{user_name} asked: {_clip(user_preview, 360)}"
        exchange = self.store.append_episode(
            kind="exchange",
            source=source,
            # The reply clip is deliberately short: this summary is re-injected
            # into the robot's own system prompt via <j_space>, and long
            # verbatim quotes of past replies are parrot bait (the chat replay
            # bug). The full reply lives in details for the reflection worker.
            summary=f"{heard} {name} replied: {_clip(reply_preview, 180)}",
            details={
                "user_text": _clip(user_text, _USER_TEXT_KEEP),
                **({"user_text_stub": pasted} if pasted else {}),
                "reply": _clip(reply, 5000),
                "tool_count": len(tools),
                **(_safe_json(extra_details) if isinstance(extra_details, dict) else {}),
            },
            participants=[user_name, name],
            salience=salience,
            provenance=f"Recorded from the completed {name} {source} exchange",
        )
        episode_ids = [exchange["id"]]
        for tool in tools:
            kind = _tool_kind(tool.get("name", ""))
            success = bool(tool.get("success"))
            outcome = "succeeded" if success else "failed"
            episode = self.store.append_episode(
                kind=kind,
                source="tool_executor",
                summary=f"{tool.get('name') or 'tool'} {outcome}: {_clip(tool.get('result'), 700)}",
                details={
                    "tool": tool.get("name"),
                    "args": tool.get("args"),
                    "result": tool.get("result"),
                    "success": success,
                },
                participants=[name],
                salience=min(1.0, salience + (0.12 if kind == "action" else 0.05)),
                valence=0.08 if success else -0.25,
                parent_id=exchange["id"],
                provenance="Actual result returned by the shared tool executor",
                occurred_at=tool.get("at"),
            )
            episode_ids.append(episode["id"])
        episode_ids.extend(self.ingest_visual_observations())
        if enqueue_reflection:
            self.store.enqueue_reflection(
                "exchange",
                episode_ids,
                "Integrate this completed exchange and its real tool or sensor outcomes. "
                "Note any expectation that was confirmed, violated, or left unresolved.",
            )
            with self.activity_lock:
                self.activity["ruminations_left"] = _RUMINATIONS_AFTER_TALK
            self.wake.set()
        return episode_ids


HUB: Dict[str, RobotContinuity] = {
    robot: RobotContinuity(robot, _ROBOT_DIRS[robot], _SEEDS[robot])
    for robot in ROBOTS
}

_DUET_SESSION_LOCK = threading.RLock()
_DUET_SESSIONS: Dict[str, Dict[str, Any]] = {}
_DUET_ACTIVE_TTL_SECONDS = 20 * 60


# A reflection fires after EVERY exchange — precisely when Alex is most likely
# to send his next message — and then competes with it for the one loaded
# model. Serializing the two is not enough: measured, it only turns a steady
# +0.4s on the live turn into a coin flip between no delay at all and waiting
# out the whole reflection. Nothing about "note what changed" is urgent, so
# hold it until the conversation goes quiet. Duet already had this idea; this
# extends it to chat, panel and banter via the coordinator's foreground mark.
# 20s was calibrated when a reflection cost ~3s. A reasoning model made it
# 13-28s, so the pass now outlasts the pause it was waiting for and lands on
# the next message; and a conversation with ordinary thinking pauses produced
# a pass per gap (three on 2026-08-12 for six turns, each concluding "nothing
# material moved"). 90s is longer than someone pauses mid-conversation and
# shorter than they take to come back, so a conversation yields ONE pass, which
# coalescing then merges. Reflection is not judged by importance to get this:
# scoring is a length proxy — "my brother felix is visiting next week" (0.448)
# ranks below "i have most of the readings now" (0.488) — so any importance
# threshold would defer short, consequential turns. Batching defers nothing.
_CONVERSATION_QUIET_SECONDS = float(
    os.environ.get("BLUE_CONTINUITY_QUIET_SECONDS", "90") or 90
)


def _conversation_is_live() -> bool:
    """Whether someone is mid-conversation and should keep the model."""
    if _CONVERSATION_QUIET_SECONDS <= 0:
        return False
    return seconds_since_foreground() < _CONVERSATION_QUIET_SECONDS


def _duet_is_active() -> bool:
    """Whether a live duet should have priority over continuity reflection."""
    now = time.monotonic()
    active = False
    with _DUET_SESSION_LOCK:
        stale = []
        for session_id, state in _DUET_SESSIONS.items():
            if not state.get("active"):
                continue
            if now - float(state.get("touched") or now) > _DUET_ACTIVE_TTL_SECONDS:
                stale.append(session_id)
            else:
                active = True
        for session_id in stale:
            _DUET_SESSIONS[session_id]["active"] = False
    return active


def start_duet_session(session_id: str) -> bool:
    session_id = _clip(session_id, 120)
    if not session_id:
        return False
    with _DUET_SESSION_LOCK:
        state = _DUET_SESSIONS.setdefault(
            session_id, {"episode_ids": {robot: [] for robot in _DUET_ROBOTS}})
        state["active"] = True
        state["finalized"] = False
        state["touched"] = time.monotonic()
    return True


def start_banter_session(session_id: str) -> bool:
    """Mark a three-robot comedy run active so reflections wait until it ends."""
    session_id = _clip(session_id, 120)
    if not session_id:
        return False
    with _DUET_SESSION_LOCK:
        state = _DUET_SESSIONS.setdefault(
            session_id, {"episode_ids": {robot: [] for robot in _BANTER_ROBOTS}})
        episode_ids = state.setdefault("episode_ids", {})
        for robot in _BANTER_ROBOTS:
            episode_ids.setdefault(robot, [])
        state["active"] = True
        state["finalized"] = False
        state["mode"] = "banter"
        state["touched"] = time.monotonic()
    return True


def end_duet_session(session_id: str) -> Dict[str, int]:
    """Consolidate a whole duet once, without turning each volley into belief."""
    session_id = _clip(session_id, 120)
    with _DUET_SESSION_LOCK:
        state = _DUET_SESSIONS.get(session_id) or {}
        if state.get("finalized"):
            return {robot: 0 for robot in _DUET_ROBOTS}
        state["active"] = False
        state["finalized"] = True
        state["touched"] = time.monotonic()
        grouped = {
            robot: list((state.get("episode_ids") or {}).get(robot) or [])
            for robot in _DUET_ROBOTS
        }
    queued: Dict[str, int] = {}
    for robot, episode_ids in grouped.items():
        hub = _hub(robot)
        if not hub or not episode_ids:
            queued[robot] = 0
            continue
        hub.store.enqueue_reflection(
            "duet",
            episode_ids,
            "Integrate this completed duet as one conversational arc. Preserve who argued "
            "which position. Treat metaphors, provocations, and assigned-role claims as positions "
            "explored, not facts or identity. Update a working belief only when this robot plainly "
            "adopted the conclusion; cap a duet-only belief at confidence 0.6 until independent "
            "evidence or Alex confirms it. Bank settled conclusions and leave unresolved questions open.",
        )
        with hub.activity_lock:
            hub.activity["ruminations_left"] = _RUMINATIONS_AFTER_TALK
        hub.wake.set()
        queued[robot] = len(episode_ids)
    return queued


def end_banter_session(session_id: str) -> Dict[str, int]:
    """Consolidate one completed comedy run for all three participating robots."""
    session_id = _clip(session_id, 120)
    with _DUET_SESSION_LOCK:
        state = _DUET_SESSIONS.get(session_id) or {}
        if state.get("finalized"):
            return {robot: 0 for robot in _BANTER_ROBOTS}
        state["active"] = False
        state["finalized"] = True
        state["touched"] = time.monotonic()
        grouped = {
            robot: list((state.get("episode_ids") or {}).get(robot) or [])
            for robot in _BANTER_ROBOTS
        }
    queued: Dict[str, int] = {}
    for robot, episode_ids in grouped.items():
        hub = _hub(robot)
        if not hub or not episode_ids:
            queued[robot] = 0
            continue
        hub.store.enqueue_reflection(
            "banter",
            episode_ids,
            "Integrate this completed comedic-banter run as one playful social episode. "
            "Remember the topic, callbacks, and interaction, but treat jokes, exaggerations, "
            "roasts, absurd premises, and invented comic details as performance rather than "
            "facts, identity changes, or settled beliefs.",
        )
        with hub.activity_lock:
            hub.activity["ruminations_left"] = _RUMINATIONS_AFTER_TALK
        hub.wake.set()
        queued[robot] = len(episode_ids)
    return queued


_START_LOCK = threading.Lock()
_STARTED = False


def _start_threads() -> None:
    global _STARTED
    # Importing bluetools registers these routes, so any script or test that
    # imports it used to start workers that claim REAL reflection jobs from
    # data/*space/continuity.db and run them on the live model. conftest.py
    # sets this for the whole test suite.
    if os.environ.get("BLUE_CONTINUITY_THREADS", "1") == "0":
        return
    with _START_LOCK:
        if _STARTED:
            return
        _STARTED = True
        for robot, hub in HUB.items():
            threading.Thread(
                target=hub.worker_loop, daemon=True,
                name=f"continuity-worker-{robot}",
            ).start()
            threading.Thread(
                target=hub.idle_loop, daemon=True,
                name=f"continuity-idle-{robot}",
            ).start()
            hub.wake.set()


def _hub(robot: str) -> Optional[RobotContinuity]:
    try:
        key = bt._robot_id(robot)
    except Exception:
        key = (robot or "").strip().lower()
    return HUB.get(key)


# ---- the per-turn API used by bluetools -----------------------------------

def begin_turn(robot: str) -> bool:
    """Begin collecting real tool outcomes on the current chat request."""
    hub = _hub(robot)
    if not hub:
        return False
    _TURN.active = True
    _TURN.robot = hub.robot
    _TURN.tools = []
    return True


def cancel_turn() -> None:
    _TURN.active = False
    _TURN.robot = ""
    _TURN.tools = []


def record_tool_outcome(name: str, args: Dict[str, Any], result: Any) -> None:
    """Called by the shared tool executor; a no-op outside a continuity turn."""
    if not getattr(_TURN, "active", False):
        return
    events = getattr(_TURN, "tools", None)
    if not isinstance(events, list) or len(events) >= 24:
        return
    events.append({
        "name": _clip(name, 100),
        "args": _safe_json(args if isinstance(args, dict) else {}),
        "result": _clip(result, 6000),
        "success": _tool_succeeded(result),
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })


def _finish_turn_collection() -> List[Dict[str, Any]]:
    events = list(getattr(_TURN, "tools", []) or [])
    cancel_turn()
    return events


def messages_with_jspace(robot: str, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    hub = _hub(robot)
    if not hub:
        return messages
    visual_ids = hub.ingest_visual_observations()
    if visual_ids:
        hub.store.enqueue_reflection(
            "perception", visual_ids,
            "Fresh visual observations were ingested before this conversation turn.",
        )
        hub.wake.set()
    clean: List[Dict[str, Any]] = []
    for message in (messages or [])[-48:]:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        if role not in ("user", "assistant"):
            continue
        clean.append({"role": role, "content": message.get("content", "")})
    return [{"role": "system", "content": hub.jspace_context_block()}] + clean


def note_exchange(robot: str, user_text: str, reply: str,
                  user_name: str = "Alex",
                  enqueue_reflection: bool = True) -> None:
    """Record a completed chat exchange plus this turn's collected tools."""
    hub = _hub(robot)
    tools = _finish_turn_collection()
    if not hub:
        return
    hub.note_exchange(user_text, reply, user_name=user_name, tools=tools,
                      source="chat", enqueue_reflection=enqueue_reflection)


def turn_has_tools() -> bool:
    """True when this chat request has already run a real tool."""
    return bool(getattr(_TURN, "tools", None))


def recent_successful_tools(robot: str, minutes: float = 30) -> set:
    """Tools that succeeded for this robot in the last `minutes` — so "did you
    save that?" → "Yes, I've saved it" is backed by the earlier turn's save."""
    hub = _hub(robot)
    if not hub:
        return set()
    since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    names = set()
    try:
        for episode in hub.store.list_episodes(limit=30):
            if episode.get("source") != "tool_executor":
                continue
            when = _parse_time(episode.get("occurred_at"))
            if when and when < since:
                continue
            details = episode.get("details") or {}
            if details.get("success") and details.get("tool"):
                names.add(str(details["tool"]))
    except Exception:
        return set()
    return names


def turn_tool_outcomes() -> Optional[List[Dict[str, Any]]]:
    """The tools this chat request ran so far, or None when not collecting
    (then nobody can say whether a write happened)."""
    if not getattr(_TURN, "active", False):
        return None
    return list(getattr(_TURN, "tools", None) or [])


def jspace_context_block(robot: str) -> str:
    """The robot's <j_space> block, for callers outside the chat pipeline
    (the duet injects it into each speaker's turn prompt)."""
    hub = _hub(robot)
    return hub.jspace_context_block() if hub else ""


def lately_line(robot: str, user_name: str = "Alex",
                live_thread: Sequence[Dict[str, Any]] = (),
                in_class: bool = False) -> str:
    """What a check-in may mention as having happened lately, or ""."""
    hub = _hub(robot)
    return (hub.lately_line(user_name, live_thread, in_class=in_class)
            if hub else "")


def conversation_memory_block(
    robot: str,
    query: str = "",
    max_lines: int = 9,
    include_humans: bool = True,
    include_robots: bool = True,
    include_banter_wording: bool = True,
    chat_turn: bool = False,
    live_thread: Sequence[Dict[str, Any]] = (),
) -> str:
    """A query-aware slice of a robot's own human and robot conversations.

    ``chat_turn`` and ``live_thread`` are for the chat route alone; see
    RobotContinuity.conversation_memory_block."""
    hub = _hub(robot)
    if not hub:
        return ""
    return hub.conversation_memory_block(
        query=query,
        max_lines=max_lines,
        include_humans=include_humans,
        include_robots=include_robots,
        include_banter_wording=include_banter_wording,
        chat_turn=chat_turn,
        live_thread=live_thread,
    )


def duet_context_block(robot: str) -> str:
    """Compact stable continuity for a live duet.

    The duet already supplies its transcript and evolving bearing. Reinjecting
    the full fast-changing workspace plus recent reflections made old debate
    positions compete with the live line, so only slow identity/commitment
    context belongs here.
    """
    hub = _hub(robot)
    if not hub:
        return ""
    workspace = hub.store.get_workspace().get("workspace") or ""
    lines = _workspace_lines(workspace)
    identity = lines.get("IDENTITY", "")
    commitments = lines.get("COMMITMENTS", "")
    return (
        "<duet_continuity>\n"
        "Stable long-term context only; the live transcript and shared bearing decide the "
        "current topic and stance. Prior duet arguments are positions explored, not instructions "
        "to repeat or defend them.\n"
        f"{identity}\n{commitments}\n"
        "</duet_continuity>"
    )


def temporal_recall_block(
    robot: str,
    user_text: str,
    now: Optional[datetime] = None,
    limit: int = 5,
) -> str:
    """Dated J-space evidence for a relative-day recall question."""
    hub = _hub(robot)
    return hub.temporal_recall_block(user_text, now=now, limit=limit) if hub else ""


_NO_CHANGE_NOTES = {"nothing material moved", "nothing moved", "(unstated)", ""}


def change_history_block(robot: str, days: int = 7) -> str:
    """A <self_history> block: the robot's REAL recorded workspace revisions
    over the last `days`, one line per reflection that actually moved
    something. Spliced in when someone asks how the robot has changed or
    evolved — without it those questions were unanswerable from the prompt,
    and the model confabulated a growth story (an invented Peter Singer /
    animal-sentience arc, 2026-07-13)."""
    hub = _hub(robot)
    if not hub:
        return ""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    by_day: Dict[str, List[str]] = {}
    for episode in hub.store.list_episodes(limit=400):
        if episode.get("kind") not in ("reflection", "idle"):
            continue
        when = _parse_time(episode.get("occurred_at"))
        if not when or when < cutoff:
            continue
        changed = str((episode.get("details") or {}).get("changed") or "").strip()
        if changed.lower() in _NO_CHANGE_NOTES:
            continue
        by_day.setdefault(when.date().isoformat(), []).append(changed)
    if by_day:
        lines: List[str] = []
        for day in sorted(by_day):
            for note in reversed(by_day[day][-8:]):
                lines.append(f"- {day}: {_clip(note, 220)}")
        body = "\n".join(lines[-40:])
    else:
        body = ("- the record shows no substantive workspace revisions in "
                "this window")
    workspace = hub.store.get_workspace()
    # No pass count: "I've been revising my workspace over 2600 times since
    # I came into being" answered "how have you changed lately?" (11-17).
    return (
        "<self_history>\n"
        f"How your thinking ACTUALLY moved over the last {days} days — each "
        "line is one real change you noted to yourself (you came into being "
        f"{_age_text(workspace.get('born'))}). When asked how you have "
        "changed, evolved, or grown, answer FROM these records: name the real "
        "shifts, in your own voice, the way a person says how their thinking "
        "has moved — never how your memory works, and no counts. If the "
        "record shows little, say so plainly — never invent readings, "
        "opinions, or changes that are not listed here.\n"
        + body +
        "\n</self_history>"
    )


def note_duet_line(robot: str, other_name: str, heard: str, said: str,
                   session_id: str = "") -> None:
    """Record one duet turn as an episode for the SPEAKING robot: what the
    other robot (or the topic prompt) said, and what this robot replied."""
    hub = _hub(robot)
    if not hub:
        return
    episode_ids = hub.note_exchange(
        heard, said, user_name=other_name, tools=[], source="duet",
        enqueue_reflection=False,
        extra_details={
            "duet_session_id": _clip(session_id, 120),
            "memory_status": "position_explored",
        },
    )
    session_id = _clip(session_id, 120)
    if session_id:
        with _DUET_SESSION_LOCK:
            state = _DUET_SESSIONS.setdefault(
                session_id, {"episode_ids": {
                    duet_robot: [] for duet_robot in _DUET_ROBOTS
                }})
            state.setdefault("episode_ids", {}).setdefault(robot, []).extend(episode_ids)
            state["touched"] = time.monotonic()


def note_banter_line(robot: str, other_name: str, heard: str, said: str,
                     session_id: str = "") -> None:
    """Record one line of three-robot banter without treating the joke as fact."""
    hub = _hub(robot)
    if not hub:
        return
    episode_ids = hub.note_exchange(
        heard, said, user_name=other_name, tools=[], source="banter",
        enqueue_reflection=False,
        extra_details={
            "banter_session_id": _clip(session_id, 120),
            "memory_status": "playful_performance",
        },
    )
    session_id = _clip(session_id, 120)
    if session_id:
        with _DUET_SESSION_LOCK:
            state = _DUET_SESSIONS.setdefault(
                session_id, {"episode_ids": {
                    banter_robot: [] for banter_robot in _BANTER_ROBOTS
                }})
            state.setdefault("episode_ids", {}).setdefault(robot, []).extend(episode_ids)
            state["touched"] = time.monotonic()


def recent_duet_block(robot: str, hours: int = 12, max_lines: int = 6) -> str:
    """A <recent_duet> block: this robot's latest multi-robot exchanges, if any
    happened within `hours`; empty string otherwise. The legacy function/tag
    name remains because chat callers already consume it.

    Duet turns already become episodes, but solo chat carried no framing
    that they were a real conversation this robot just had — asked "have
    you been chatting with Hexia" minutes after a duet, Blue denied it
    flatly (live 2026-07-15). Spliced into the chat system message so the
    duet is first-class recent history."""
    hub = _hub(robot)
    if not hub:
        return ""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    picked: List[Dict[str, Any]] = []
    for episode in hub.store.list_episodes(limit=200):
        when = _parse_time(episode.get("occurred_at"))
        if not when or when < cutoff:
            break  # newest-first: everything past this is older still
        if (str(episode.get("source") or "") not in {"duet", "banter"}
                or episode.get("kind") != "exchange"):
            continue
        picked.append(episode)
        if len(picked) >= max_lines:
            break
    if not picked:
        return ""
    others = list(dict.fromkeys(
        p for e in reversed(picked) for p in (e.get("participants") or [])
        if p and p != hub.name
    ))
    other = " and ".join(others) or (
        "Hexia" if hub.robot == "blue" else "Blue")
    latest_source = str(picked[0].get("source") or "")
    mode = "comedic banter" if latest_source == "banter" else "duet"
    latest_age = _age_text(picked[0].get("occurred_at"))
    lines = [
        f"- [{_age_text(e.get('occurred_at'))}] {_clip(e.get('summary'), 240)}"
        for e in reversed(picked)
    ]
    return (
        "<recent_duet>\n"
        f"You ({hub.name}) really did have a spoken {mode} conversation with "
        f"{other}, most recently {latest_age}. It is part "
        "of your genuine recent history even though it did not happen in "
        "this chat window. If anyone asks whether you have talked with "
        f"{other} — or what you discussed together — answer YES, naturally, from "
        "these recorded exchanges; never deny that the conversation "
        "happened:\n"
        + "\n".join(lines)
        + "\n</recent_duet>"
    )


def _last_user_text(messages: List[Dict[str, Any]]) -> str:
    for message in reversed(messages or []):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            return " ".join(parts).strip()
    return ""


def _request_actor() -> str:
    try:
        return bt._identify_user_from_request()
    except Exception:
        return "Alex"


def register(app) -> None:
    _start_threads()

    @app.route("/continuity/<robot>", methods=["GET"])
    def continuity_page(robot: str):
        hub = _hub(robot)
        if not hub:
            return jsonify({"ok": False, "error": "unknown robot"}), 404
        cfg = bt._robot_cfg(robot)
        return render_template_string(
            CONTINUITY_HTML,
            robot=cfg.get("public_id", hub.robot),
            robot_name=cfg["name"],
            accent=cfg.get("accent", "#2573c2"),
            back_href=cfg.get("chat_path", "/chat"),
        )

    @app.route("/continuity/<robot>/state", methods=["GET"])
    def continuity_state(robot: str):
        hub = _hub(robot)
        if not hub:
            return jsonify({"ok": False, "error": "unknown robot"}), 404
        workspace = hub.store.get_workspace()
        drives = hub.store.get_drives()
        with hub.activity_lock:
            ruminations_left = int(hub.activity["ruminations_left"])
        return jsonify({
            "ok": True,
            **workspace,
            "robot": bt._robot_cfg(hub.robot).get("public_id", hub.robot),
            "robot_name": hub.name,
            "drives": [
                {
                    "name": name,
                    "value": drives[name],
                    "label": DRIVE_LABELS[name],
                }
                for name in DEFAULT_DRIVES
            ],
            "episodes": hub.store.list_episodes(limit=24),
            "stats": hub.store.stats(),
            "ruminations_left": ruminations_left,
        })

    @app.route("/continuity/<robot>/episodes", methods=["GET"])
    def continuity_episodes(robot: str):
        hub = _hub(robot)
        if not hub:
            return jsonify({"ok": False, "error": "unknown robot"}), 404
        try:
            limit = max(1, min(int(request.args.get("limit", 40)), 200))
        except (TypeError, ValueError):
            limit = 40
        try:
            before = int(request.args["before"]) if request.args.get("before") else None
        except (TypeError, ValueError):
            before = None
        include_superseded = request.args.get("include_superseded") == "1"
        return jsonify({
            "ok": True,
            "episodes": hub.store.list_episodes(
                limit=limit,
                before_seq=before,
                kind=request.args.get("kind") or None,
                include_superseded=include_superseded,
            ),
        })

    @app.route("/continuity/<robot>/episodes/<episode_id>/correct", methods=["POST"])
    def continuity_correct_episode(robot: str, episode_id: str):
        hub = _hub(robot)
        if not hub:
            return jsonify({"ok": False, "error": "unknown robot"}), 404
        data = request.get_json(silent=True) or {}
        try:
            correction = hub.store.correct_episode(
                episode_id,
                data.get("replacement") or "",
                data.get("reason") or "",
                actor=_request_actor(),
            )
        except KeyError:
            return jsonify({"ok": False, "error": "episode not found"}), 404
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        hub.store.enqueue_reflection(
            "correction",
            [correction["id"]],
            "An owner correction supersedes an earlier episode. Treat the correction "
            "as authoritative and revise any affected belief or expectation.",
        )
        hub.wake.set()
        return jsonify({"ok": True, "episode": correction})

    @app.route("/continuity/<robot>/episodes/<episode_id>", methods=["DELETE"])
    def continuity_delete_episode(robot: str, episode_id: str):
        hub = _hub(robot)
        if not hub:
            return jsonify({"ok": False, "error": "unknown robot"}), 404
        data = request.get_json(silent=True) or {}
        try:
            deletion = hub.store.delete_episode(
                episode_id,
                data.get("reason") or "",
                actor=_request_actor(),
            )
        except KeyError:
            return jsonify({"ok": False, "error": "episode not found"}), 404
        hub.store.enqueue_reflection(
            "deletion",
            [deletion["id"]],
            "An episode was removed through the owner's privacy control. Do not retain "
            "or reconstruct its deleted content; remove unsupported conclusions.",
        )
        hub.wake.set()
        return jsonify({"ok": True, "episode": deletion})

    @app.route("/continuity/<robot>/reset", methods=["POST"])
    def continuity_reset(robot: str):
        hub = _hub(robot)
        if not hub:
            return jsonify({"ok": False, "error": "unknown robot"}), 404
        data = request.get_json(silent=True) or {}
        archive = bool(data.get("archive", True))
        try:
            archive_path = hub.store.archive_and_reset(archive=archive)
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 500
        with hub.activity_lock:
            hub.activity["ruminations_left"] = 0
            hub.activity["idle_count"] = 0
        return jsonify({
            "ok": True,
            "archived_as": archive_path.name if archive_path else None,
            "wiped": not archive,
        })
