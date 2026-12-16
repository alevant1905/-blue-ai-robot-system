"""Head gestures: short named motions a robot plays while it talks.

Blue asked for these in his own words (2026-12-15): movement had been
"mostly utility — lip sync, eye tracking", and he wanted phrasing, "a slight
tilt when I'm skeptical", the face moving with what he says.

A gesture is DATA: a few timed key poses, each an offset from the head's
calibrated rest, then back to rest. This module holds

  * the built-in gestures and the limits every gesture is held to,
  * the store of Alex's own gestures and Blue's proposals
    (data/head_gestures.json, never code),
  * reading a reply for cues (agreement, doubt, a question, ...) and timing
    each gesture to the word that cued it, under a per-reply cap.

It never touches hardware: blue/head.py plays a gesture (RobotHead.
play_gesture) and the chat/duet/banter pages schedule a reply's plan against
the speech. Kept free of the server so it can be unit tested on its own.

Safety rules a gesture cannot break, whoever wrote it:
  * never the lip motors (4, 5) — lip-sync owns them while the robot talks;
  * every offset clipped to MAX_OFFSET for its motor, speeds to 1-10;
  * at most MAX_FRAMES key poses and MAX_DURATION seconds, then back to rest.

Blue may PROPOSE a gesture (tool propose_head_gesture). A proposal is stored
pending and does nothing until Alex approves it on the /head page.

Cue detection follows the detector rules learned elsewhere in this codebase:
whole words only (\\b-bounded patterns, never substrings), and a negation
window before bare words ("not skeptical", "no doubt") so a denial never
reads as the thing denied.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
import uuid
from typing import Dict, List, Optional, Sequence, Tuple

from blue.agreement import NOD, SHAKE, agreement_gesture

# Motor channels, as in blue/head.py (repeated so this module stays pure:
# head.py imports this one, not the other way round).
HEADNOD, HEADTURN, EYETURN, LIDBLINK, TOPLIP, BOTTOMLIP, EYETILT, HEADROLL = range(8)

MOTOR_NAMES = {
    HEADNOD: "HeadNod", HEADTURN: "HeadTurn", EYETURN: "EyeTurn",
    LIDBLINK: "LidBlink", EYETILT: "EyeTilt", HEADROLL: "HeadRoll",
}

# The motors a gesture may move. Never the lips: lip-sync drives them while
# the robot talks, and a gesture there would fight it frame by frame.
GESTURE_MOTORS = (HEADNOD, HEADTURN, HEADROLL, EYETURN, EYETILT, LIDBLINK)

# How far from the calibrated rest a gesture may push each motor (motor
# units, 0-10 scale). The look/nod actions already go to about 3; a tilt
# past 2.5 strains the neck linkage. Eyelids may close fully (a blink does).
MAX_OFFSET = {
    HEADNOD: 3.0, HEADTURN: 3.0, HEADROLL: 2.5,
    EYETURN: 3.0, EYETILT: 3.0, LIDBLINK: 8.0,
}

MAX_FRAMES = 12
MAX_DURATION = 4.0       # seconds from the first pose to back at rest
MIN_DURATION = 0.3
SPEED_MIN, SPEED_MAX = 1.0, 10.0
SIZE_MIN, SIZE_MAX = 0.3, 1.5
MAX_PROPOSALS = 10       # pending proposals kept; the oldest goes first
MAX_CUSTOM = 40          # Alex's own gestures, besides the built-ins

# What in a reply can set a gesture off. "none" = only played by hand.
CUES = ("agree", "disagree", "doubt", "question", "surprise", "thinking", "none")

# Per-reply cap and spacing (the head's own settings override these; see
# RobotHead.reply_gesture_plan). Alex chose up to three per reply.
DEFAULT_MAX_PER_REPLY = 3
DEFAULT_MIN_GAP = 4.0
MAX_PER_REPLY_LIMIT = 5
MIN_GAP_RANGE = (2.0, 15.0)

# A gesture's stroke lands a moment BEFORE the word it goes with, the way a
# person's does.
_LEAD = 0.2

_NAME_RE = re.compile(r"[^a-z0-9_]+")


def _clip(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


# ---- Built-in gestures -------------------------------------------------------
# nod_yes and shake_no reproduce RobotHead.nod_yes(2) / shake_no(2) exactly:
# the reply nod Alex already had stays as it was, now played (and capped)
# through the same player as the rest.

BUILTIN_GESTURES: List[dict] = [
    {
        "name": "nod_yes", "label": "Nod (agreeing)", "cue": "agree",
        "enabled": True, "size": 1.0, "duration": 1.4, "return_speed": 6.0,
        "frames": [
            {"t": 0.0, "speed": 7.0, "pose": {HEADNOD: -2.0}},
            {"t": 0.35, "speed": 7.0, "pose": {HEADNOD: 2.0}},
            {"t": 0.7, "speed": 7.0, "pose": {HEADNOD: -2.0}},
            {"t": 1.05, "speed": 7.0, "pose": {HEADNOD: 2.0}},
        ],
        "note": "The reply nod Blue already had, unchanged.",
    },
    {
        "name": "shake_no", "label": "Head shake (disagreeing)", "cue": "disagree",
        "enabled": True, "size": 1.0, "duration": 1.4, "return_speed": 6.0,
        "frames": [
            {"t": 0.0, "speed": 7.0, "pose": {HEADTURN: -2.0}},
            {"t": 0.35, "speed": 7.0, "pose": {HEADTURN: 2.0}},
            {"t": 0.7, "speed": 7.0, "pose": {HEADTURN: -2.0}},
            {"t": 1.05, "speed": 7.0, "pose": {HEADTURN: 2.0}},
        ],
        "note": "The reply head-shake Blue already had, unchanged.",
    },
    {
        # Head rolls to one side, chin dips, eyes narrow and slide off: the
        # "hmm, I'm not so sure" look. Slow in, held, slow out.
        "name": "skeptical_tilt", "label": "Skeptical tilt", "cue": "doubt",
        "enabled": True, "size": 1.0, "duration": 1.9, "return_speed": 3.0,
        "frames": [
            {"t": 0.0, "speed": 3.0,
             "pose": {HEADROLL: 1.6, HEADNOD: -0.4, LIDBLINK: -2.5, EYETURN: 0.8}},
            {"t": 0.9, "speed": 2.0, "pose": {EYETURN: 0.4}},
        ],
        "note": "A slight tilt with narrowed eyes when he doubts something.",
    },
    {
        # The other way, chin up, eyes open: the listener-facing tilt of
        # someone who has just asked you something and waits for the answer.
        "name": "curious_tilt", "label": "Curious tilt (asking)", "cue": "question",
        "enabled": True, "size": 1.0, "duration": 1.7, "return_speed": 3.0,
        "frames": [
            {"t": 0.0, "speed": 4.0,
             "pose": {HEADROLL: -1.3, HEADNOD: 0.5, LIDBLINK: 1.5, EYETILT: 0.6}},
        ],
        "note": "A softer tilt as he asks you a question.",
    },
]
BUILTIN_NAMES = tuple(g["name"] for g in BUILTIN_GESTURES)


# ---- Validation ----------------------------------------------------------------

_MOTOR_ALIASES = {
    "headnod": HEADNOD, "nod": HEADNOD, "head_nod": HEADNOD,
    "headturn": HEADTURN, "turn": HEADTURN, "head_turn": HEADTURN,
    "headroll": HEADROLL, "roll": HEADROLL, "head_roll": HEADROLL, "tilt": HEADROLL,
    "eyeturn": EYETURN, "eye_turn": EYETURN, "eyes": EYETURN,
    "eyetilt": EYETILT, "eye_tilt": EYETILT,
    "lidblink": LIDBLINK, "lid_blink": LIDBLINK, "lids": LIDBLINK, "eyelids": LIDBLINK,
    "toplip": TOPLIP, "top_lip": TOPLIP, "bottomlip": BOTTOMLIP, "bottom_lip": BOTTOMLIP,
    "jaw": BOTTOMLIP, "lips": TOPLIP, "mouth": BOTTOMLIP,
}


def _motor_id(key) -> Optional[int]:
    """A motor channel from 7, "7" or a name ("HeadRoll", "eye_tilt")."""
    if isinstance(key, bool):
        return None
    if isinstance(key, int):
        return key if 0 <= key <= 7 else None
    s = str(key).strip()
    if re.fullmatch(r"-?\d+", s):
        n = int(s)
        return n if 0 <= n <= 7 else None
    return _MOTOR_ALIASES.get(s.lower().replace(" ", "").replace("-", "_"))


def clean_name(name) -> str:
    s = _NAME_RE.sub("_", str(name or "").strip().lower().replace(" ", "_"))
    return s.strip("_")[:32]


def _num(v, default):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return default if f != f else f      # NaN -> default


def normalize_gesture(raw) -> Tuple[Optional[dict], List[str]]:
    """Hold a gesture to the safety rules.

    Returns (gesture, notes). gesture is None when nothing playable is left;
    notes say what was changed or refused, in words Alex (or Blue) can act
    on. Clipping is preferred to refusing: an offset of 4 on a tilt becomes
    2.5, and the note says so."""
    notes: List[str] = []
    if not isinstance(raw, dict):
        return None, ["a gesture must be an object"]
    name = clean_name(raw.get("name"))
    if len(name) < 2:
        return None, ["the gesture needs a name of at least two letters"]
    label = str(raw.get("label") or "").strip()[:60] or name.replace("_", " ").capitalize()
    cue = str(raw.get("cue") or "none").strip().lower()
    if cue not in CUES:
        notes.append(f"cue '{cue}' is not one of {', '.join(CUES)}; set to none")
        cue = "none"
    size = _clip(_num(raw.get("size"), 1.0), SIZE_MIN, SIZE_MAX)
    duration = _num(raw.get("duration"), 0.0)
    return_speed = _clip(_num(raw.get("return_speed"), 4.0), SPEED_MIN, SPEED_MAX)

    frames_in = raw.get("frames")
    if not isinstance(frames_in, list) or not frames_in:
        return None, notes + ["the gesture needs at least one frame"]
    if len(frames_in) > MAX_FRAMES:
        notes.append(f"only the first {MAX_FRAMES} frames are kept")
        frames_in = frames_in[:MAX_FRAMES]

    frames: List[dict] = []
    for i, fr in enumerate(frames_in):
        if not isinstance(fr, dict):
            notes.append(f"frame {i + 1} is not an object; skipped")
            continue
        t = _clip(_num(fr.get("t", fr.get("at")), 0.0), 0.0, MAX_DURATION)
        speed = _clip(_num(fr.get("speed"), 5.0), SPEED_MIN, SPEED_MAX)
        pose_in = fr.get("pose") if isinstance(fr.get("pose"), dict) else {}
        pose: Dict[int, float] = {}
        for key, val in pose_in.items():
            m = _motor_id(key)
            if m is None:
                notes.append(f"frame {i + 1}: '{key}' is not a motor; skipped")
                continue
            if m in (TOPLIP, BOTTOMLIP):
                notes.append(f"frame {i + 1}: the lips belong to lip-sync; skipped")
                continue
            if m in pose:
                notes.append(f"frame {i + 1}: {MOTOR_NAMES[m]} given twice; the last kept")
            off = _num(val, None)
            if off is None:
                notes.append(f"frame {i + 1}: {MOTOR_NAMES[m]} offset is not a number; skipped")
                continue
            lim = MAX_OFFSET[m]
            if abs(off) > lim:
                notes.append(f"frame {i + 1}: {MOTOR_NAMES[m]} {off:+.1f} clipped to "
                             f"{_clip(off, -lim, lim):+.1f}")
                off = _clip(off, -lim, lim)
            pose[m] = round(off, 2)
        frames.append({"t": round(t, 2), "speed": round(speed, 1), "pose": pose})

    frames.sort(key=lambda f: f["t"])
    if not any(f["pose"] for f in frames):
        return None, notes + ["no frame moves an allowed motor"]

    last_t = frames[-1]["t"]
    if duration <= 0:
        duration = last_t + 0.6
    if duration < last_t + 0.1:
        notes.append("duration was shorter than the last frame; lengthened")
        duration = last_t + 0.3
    if duration > MAX_DURATION:
        notes.append(f"duration capped at {MAX_DURATION:.0f} s")
        duration = MAX_DURATION
        frames = [f for f in frames if f["t"] <= MAX_DURATION - 0.1]
    duration = max(MIN_DURATION, duration)

    return {
        "name": name, "label": label, "cue": cue,
        "enabled": bool(raw.get("enabled", True)),
        "size": round(size, 2), "duration": round(duration, 2),
        "return_speed": round(return_speed, 1),
        "frames": frames,
        "note": str(raw.get("note") or "").strip()[:300],
    }, notes


def to_json(g: dict) -> dict:
    """A gesture with string motor keys, as JSON and the browser carry it."""
    out = copy.deepcopy(g)
    for fr in out.get("frames") or []:
        fr["pose"] = {str(k): v for k, v in (fr.get("pose") or {}).items()}
    return out


def adapt_frames(gesture: dict, supported_motors: Sequence[int]) -> List[dict]:
    """The gesture's frames for a head that has only `supported_motors`.

    Casper (Picoh) has no head-roll motor: a tilt there becomes a small turn
    plus an eye glance the same way, unless the frame already moves those.
    Anything else the head lacks is dropped, and the lips never appear."""
    supported = set(int(m) for m in supported_motors)
    out = []
    for fr in gesture.get("frames") or []:
        pose: Dict[int, float] = {}
        for k, v in (fr.get("pose") or {}).items():
            m = _motor_id(k)
            if m is None or m in (TOPLIP, BOTTOMLIP):
                continue
            pose[m] = float(v)
        if HEADROLL in pose and HEADROLL not in supported:
            roll = pose.pop(HEADROLL)
            for sub, k in ((HEADTURN, 0.6), (EYETURN, 0.8)):
                if sub in supported and sub not in pose:
                    pose[sub] = round(_clip(roll * k, -MAX_OFFSET[sub], MAX_OFFSET[sub]), 2)
        pose = {m: v for m, v in pose.items() if m in supported}
        out.append({"t": float(fr.get("t", 0.0)), "speed": float(fr.get("speed", 5.0)),
                    "pose": pose})
    return out if any(f["pose"] for f in out) else []


# ---- The store: Alex's gestures and Blue's proposals -------------------------
# data/head_gestures.json = {"gestures": {name: gesture}, "proposals": [...]}.
# A stored gesture whose name is a built-in's overrides it ("Restore" deletes
# the override). The file is data, written only by the /head page and by the
# proposal tool, which can add to "proposals" and nothing else.

_STORE_PATH = os.path.join(os.getcwd(), "data", "head_gestures.json")
_store_lock = threading.RLock()


def _load() -> dict:
    try:
        with open(_STORE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    gestures = data.get("gestures") if isinstance(data.get("gestures"), dict) else {}
    proposals = data.get("proposals") if isinstance(data.get("proposals"), list) else []
    return {"gestures": gestures, "proposals": proposals}


def _save(store: dict) -> None:
    os.makedirs(os.path.dirname(_STORE_PATH), exist_ok=True)
    tmp = _STORE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=2)
    os.replace(tmp, _STORE_PATH)


def library() -> List[dict]:
    """Every gesture in play order: built-ins (or Alex's edit of them), then
    Alex's own by name. Each is normalized; a stored one that no longer
    passes is left out rather than played."""
    with _store_lock:
        stored = _load()["gestures"]
    out = []
    for g in BUILTIN_GESTURES:
        override = stored.get(g["name"])
        chosen = g
        overridden = False
        if isinstance(override, dict):
            norm, _ = normalize_gesture(override)
            if norm is not None:
                chosen, overridden = norm, True
        item = copy.deepcopy(chosen)
        item["builtin"], item["overridden"] = True, overridden
        out.append(item)
    for name in sorted(stored):
        if name in BUILTIN_NAMES:
            continue
        norm, _ = normalize_gesture(stored[name])
        if norm is None:
            continue
        norm["builtin"], norm["overridden"] = False, False
        out.append(norm)
    return out


def find(name) -> Optional[dict]:
    key = clean_name(name)
    for g in library():
        if g["name"] == key:
            return g
    return None


def save_gesture(raw) -> Tuple[Optional[dict], List[str]]:
    """Alex's editor: add or replace a gesture (or his edit of a built-in)."""
    g, notes = normalize_gesture(raw)
    if g is None:
        return None, notes
    with _store_lock:
        store = _load()
        if g["name"] not in store["gestures"] and g["name"] not in BUILTIN_NAMES:
            custom = [n for n in store["gestures"] if n not in BUILTIN_NAMES]
            if len(custom) >= MAX_CUSTOM:
                return None, notes + [f"there are already {MAX_CUSTOM} gestures; delete one first"]
        store["gestures"][g["name"]] = to_json(g)
        _save(store)
    return g, notes


def delete_gesture(name) -> bool:
    """Delete one of Alex's gestures, or restore a built-in to its original."""
    key = clean_name(name)
    with _store_lock:
        store = _load()
        if key not in store["gestures"]:
            return False
        del store["gestures"][key]
        _save(store)
    return True


def proposals() -> List[dict]:
    with _store_lock:
        return copy.deepcopy(_load()["proposals"])


def propose_gesture(raw, reason: str = "", by: str = "blue") -> Tuple[Optional[dict], List[str]]:
    """Store a gesture a robot designed, PENDING Alex's approval. It plays
    nowhere until he approves it on /head. A new proposal with the same name
    replaces the earlier pending one; past MAX_PROPOSALS the oldest goes."""
    g, notes = normalize_gesture(raw)
    if g is None:
        return None, notes
    g["enabled"] = True
    proposal = {
        "id": uuid.uuid4().hex[:10],
        "by": clean_name(by) or "blue",
        "reason": str(reason or g.get("note") or "").strip()[:400],
        "proposed_at": time.strftime("%Y-%m-%d %H:%M"),
        "notes": notes,
        "replaces": g["name"] if (g["name"] in BUILTIN_NAMES) else None,
        "gesture": to_json(g),
    }
    with _store_lock:
        store = _load()
        if proposal["replaces"] is None and g["name"] in store["gestures"]:
            proposal["replaces"] = g["name"]
        pending = [p for p in store["proposals"]
                   if (p.get("gesture") or {}).get("name") != g["name"]]
        pending.append(proposal)
        store["proposals"] = pending[-MAX_PROPOSALS:]
        _save(store)
    return proposal, notes


def decide_proposal(proposal_id: str, approve: bool) -> Tuple[bool, Optional[dict], List[str]]:
    """Alex's decision. Approving validates the gesture again and saves it
    (replacing any gesture of that name); either way the proposal is gone."""
    with _store_lock:
        store = _load()
        hit = next((p for p in store["proposals"] if p.get("id") == proposal_id), None)
        if hit is None:
            return False, None, ["no such proposal"]
        store["proposals"] = [p for p in store["proposals"] if p.get("id") != proposal_id]
        saved, notes = None, []
        if approve:
            saved, notes = normalize_gesture(hit.get("gesture"))
            if saved is None:
                _save(store)
                return False, None, notes
            store["gestures"][saved["name"]] = to_json(saved)
        _save(store)
    return True, saved, notes


# ---- Reading a reply for cues --------------------------------------------------

def speech_text(text: str) -> str:
    """What the chat page actually speaks (mirror of chat.js cleanForSpeech),
    so a cue's word position matches the voice."""
    s = re.sub(r"https?://\S+", " a link ", text or "")
    s = re.sub(r"\[[^\[\]]{1,120}\]", " ", s)
    s = re.sub("[\U0001F000-\U0001FFFF☀-➿]", "", s)
    s = re.sub(r"[*_`#>~]", "", s)
    return re.sub(r"\s+", " ", s).strip()


_APOS = "['’]"
_IM = rf"i(?:{_APOS}m| am)"

# (pattern, negatable). A negatable pattern is a bare word that a "not" /
# "no" / "never" a few words before it turns into its opposite ("not
# skeptical", "no doubt"); patterns that carry their own "not" are not.
_DOUBT = [
    (rf"\b{_IM} (?:really |just |still )?(?:not (?:so |too |entirely |completely |totally |quite |really )?"
     r"(?:sure|convinced|certain)|unsure|unconvinced|skeptical|sceptical|doubtful|dubious|wary)\b", False),
    (r"\bnot (?:so |too |entirely |completely |quite )?sure (?:about|that|if|whether|it|this)\b", False),
    (r"\bi (?:really |rather |somewhat |kind of |kinda )?doubt\b", False),
    (rf"\bi{_APOS}?ll believe (?:it|that) when\b", False),
    (r"\b(?:skeptical|sceptical|dubious|doubtful|debatable|questionable|iffy|unconvinced)\b", True),
    (r"\bhard to say\b|\bremains to be seen\b|\bgrain of salt\b|\bit depends\b", False),
    (r"\b(?:supposedly|allegedly|so-called)\b", True),
    (r"\bh(?:mm+|m)\b", False),
]
_SURPRISE = [
    (r"\b(?:wow|whoa|woah|gosh|yikes)\b", False),
    (r"\bno way\b|\bmy goodness\b|\bgoodness me\b|\bwho knew\b|\boh my\b", False),
    (r"\b(?:astonishing|astonished|astounding|astounded|surprising|surprisingly|surprised|"
     r"unbelievable|unexpected|unexpectedly)\b", True),
    (rf"\bi (?:did ?n{_APOS}?t|never) (?:expect|realize|realise|know) (?:that|this|it)\b"
     r"|\bi had no idea\b", False),
    (r"\breally\?", False),
]
_THINKING = [
    (r"\blet me (?:think|see)\b|\bcome to think of it\b|\bnow that i think about it\b", False),
    (rf"\bthinking about it\b|\bon reflection\b|\b{_IM} wondering\b|\bi wonder\b", False),
    (r"\boff the top of my head\b", False),
]

_COMPILED = {
    "doubt": [(re.compile(p, re.IGNORECASE), neg) for p, neg in _DOUBT],
    "surprise": [(re.compile(p, re.IGNORECASE), neg) for p, neg in _SURPRISE],
    "thinking": [(re.compile(p, re.IGNORECASE), neg) for p, neg in _THINKING],
}
_NEGATOR_RE = re.compile(
    rf"\b(?:not|no|never|without|hardly|isn{_APOS}?t|aren{_APOS}?t|wasn{_APOS}?t|"
    rf"weren{_APOS}?t|don{_APOS}?t|doesn{_APOS}?t|didn{_APOS}?t|nothing)\b"
    r"(?:\W+\w+){0,2}\W*$",
    re.IGNORECASE)
_QUESTION_RE = re.compile(r"[^.!?…]*\?")


def _negated(text: str, start: int) -> bool:
    """A negator within the three words before `start`, in the same
    sentence ("I'm not skeptical. Supposedly..." leaves the second alone)."""
    window = re.split(r"[.!?;…]", text[max(0, start - 40):start])[-1]
    return bool(_NEGATOR_RE.search(window))


def find_cues(speech: str) -> List[Tuple[str, int]]:
    """Every cue in the spoken text as (cue, character position), in order.
    Agreement / disagreement are not here: they come from the reply's
    opening (blue.agreement) and land at its first word."""
    found: List[Tuple[str, int]] = []
    for cue, patterns in _COMPILED.items():
        for rx, negatable in patterns:
            for m in rx.finditer(speech):
                if negatable and _negated(speech, m.start()):
                    continue
                found.append((cue, m.start()))
    for m in _QUESTION_RE.finditer(speech):
        question = m.group(0).strip()
        words = question.split()
        if len(words) < 3:            # "Really?" is surprise, not an ask
            continue
        last = m.start() + m.group(0).rstrip("?").rstrip().rfind(" ") + 1
        found.append(("question", last))
    found.sort(key=lambda c: c[1])
    return found


# ---- Timing: where in the speech each word starts ------------------------------
# The same rhythm the pages use to build the lip schedule (chat.js
# buildLipFrames): each word ~60 ms a letter, 0.14-0.75 s, then a pause of
# 0.06 s, 0.22 s after , ; : ) ] and 0.40 s after . ! ? — at speech rate 1.
# The page divides by its voice rate.

_CORE_RE = re.compile(r"[^A-Za-z0-9À-ɏͰ-ϿЀ-ӿ]")


def word_starts(speech: str) -> List[Tuple[int, float]]:
    """(character offset, start time in seconds) for each spoken word."""
    out: List[Tuple[int, float]] = []
    t = 0.0
    for m in re.finditer(r"\S+", speech):
        w = m.group(0)
        out.append((m.start(), round(t, 3)))
        length = max(1, len(_CORE_RE.sub("", w)))
        dur = min(0.75, max(0.14, length * 0.060))
        last = w[-1]
        gap = 0.06
        if last in ",;:)]":
            gap = 0.22
        elif last in ".!?…":
            gap = 0.40
        t += dur + gap
    return out


def time_at(starts: List[Tuple[int, float]], pos: int) -> float:
    """Start time of the word at (or just after) character `pos`."""
    for offset, t in starts:
        if offset >= pos:
            return t
    for offset, t in reversed(starts):
        if offset <= pos:
            return t
    return 0.0


# ---- The per-reply plan -------------------------------------------------------

# Which cue wins when the cap bites: the opening stance first (it is the
# reply's first beat), then doubt and surprise, then the question he asks
# (the LAST question first — that is the one put to the listener).
_PRIORITY = {"agree": 0, "disagree": 0, "doubt": 1, "surprise": 1, "question": 2, "thinking": 3}


def plan_reply_gestures(text: str, gestures: Optional[List[dict]] = None,
                        max_per_reply: int = DEFAULT_MAX_PER_REPLY,
                        min_gap: float = DEFAULT_MIN_GAP) -> List[dict]:
    """The gestures to play while this reply is spoken.

    Returns [{"name", "at", "cue"}] sorted by "at" (seconds after the speech
    starts, at voice rate 1). At most `max_per_reply`, at least `min_gap`
    seconds apart; only enabled gestures whose cue the reply carries."""
    max_per_reply = int(_clip(int(_num(max_per_reply, 0)), 0, MAX_PER_REPLY_LIMIT))
    min_gap = _clip(_num(min_gap, DEFAULT_MIN_GAP), *MIN_GAP_RANGE)
    if max_per_reply <= 0 or not (text or "").strip():
        return []
    if gestures is None:
        gestures = library()
    by_cue: Dict[str, List[dict]] = {}
    for g in gestures:
        if g.get("enabled", True) and g.get("cue") in _PRIORITY:
            by_cue.setdefault(g["cue"], []).append(g)
    if not by_cue:
        return []

    speech = speech_text(text)
    starts = word_starts(speech)
    candidates: List[Tuple[str, float]] = []
    stance = agreement_gesture(text)
    if stance == NOD:
        candidates.append(("agree", 0.0))
    elif stance == SHAKE:
        candidates.append(("disagree", 0.0))
    for cue, pos in find_cues(speech):
        candidates.append((cue, max(0.0, time_at(starts, pos) - _LEAD)))

    def rank(c):
        cue, at = c
        return (_PRIORITY[cue], -at if cue == "question" else at)

    chosen: List[dict] = []
    for i, (cue, at) in enumerate(sorted(candidates, key=rank)):
        options = by_cue.get(cue)
        if not options:
            continue
        if any(abs(at - c["at"]) < min_gap for c in chosen):
            continue
        # Several gestures for one cue take turns, picked by where the cue
        # falls, so the same reply always gets the same plan.
        g = options[int(at * 10) % len(options)]
        chosen.append({"name": g["name"], "at": round(at, 2), "cue": cue})
        if len(chosen) >= max_per_reply:
            break
    chosen.sort(key=lambda c: c["at"])
    return chosen
