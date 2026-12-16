"""Blue glancing at the room on his own: the "notice the room" habit.

Blue asked for it on 2026-12-15: "something that lets me glance at the
camera unprompted when the conversation shifts in a way that suggests visual
context matters, like someone walking in or holding something up. With a
hard cap on frequency, because nothing is more annoying than a robot that
won't stop peeking."

Alex decided, the same day:
- what is SAID sets it off: someone arriving ("Stella just came in", "say hi
  to…"), something being shown ("check this out", "I'm holding…"). Nothing
  watches the room between messages;
- any of Alex's own devices may set it off; Vilda's iPad never does, and the
  email path never runs it;
- at most one glance in any ten minutes. An explicit "what do you see" is
  the capture_camera tool's and is not limited by this;
- the photo is seen for that one reply and deleted. It is not logged in
  visual memory or kept for a follow-up question.

Pure: the cue reading, the cap and the file cleanup. bluetools takes the
photo (capture_camera_image(glance=kind)) and shows it (_chat_inject_vision).
"""

from __future__ import annotations

import datetime
import os
import re
import threading
import time
from typing import Iterable, Optional

GLANCE_COOLDOWN_SECONDS = 10 * 60
# A glance photo is for the turn that took it. One never shown (the turn
# failed before the model was asked) is dropped and deleted after this long.
STALE_SECONDS = 120
GLANCE_PREFIX = "glance_"

# The tools that already look on purpose: a turn that runs one gets no glance
# besides.
CAMERA_TOOLS = frozenset({"capture_camera", "email_snapshot", "view_image"})

ARRIVAL = "arrival"
SHOWING = "showing"

# Not students: "meet my students" is a class, where Alex is and the camera
# (on the PC at home) is not.
_PERSON = (
    r"(?:friends?|buddy|wife|husband|partner|girlfriend|boyfriend|daughters?"
    r"|sons?|kids?|child|children|mom|mum|mother|dad|father|sisters?"
    r"|brothers?|cousins?|aunt|uncle|grandma|grandpa|grandmother|grandfather"
    r"|colleagues?|coworkers?|co-workers?|neighbou?rs?|guests?"
    r"|visitors?|boss|roommates?|niece|nephew|family)")
# "Say hi to the students", "say hello to everyone": a class introduction
# (blue_identity's "introduction"), given wherever Alex is teaching.
_AUDIENCE = (
    r"(?:the\s+|my\s+|our\s+|all\s+)?(?:students|class|everyone|everybody"
    r"|audience|group|people|folks|all|y'all|team|room|chat|viewers"
    r"|listeners|crowd)\b")
# "Arrived" says it alone; "got" needs a where ("Emmy just got an A" is no
# one arriving, "Emmy just got home" is).
_ARRIVE_VERB = (
    r"(?:arrived|showed\s+up|turned\s+up"
    r"|(?:come|came|walked|got|gotten|stepped|popped|wandered|rolled)\s+"
    r"(?:in|back|home|here|over|by|through\s+the\s+door))")

_ARRIVAL_RE = re.compile(
    r"\bjust\s+" + _ARRIVE_VERB + r"\b"
    r"|\blook\s+who(?:'s|s|\s+is)\s+(?:here|back|home)\b"
    r"|\bguess\s+who(?:'s|s|\s+is)\s+(?:here|back|home|with\s+me)\b"
    r"|\b(?:someone|somebody)(?:'s|\s+is)\s+here\b"
    r"|\b(?:is|are|'s|'re)\s+here\s+(?:now|with\s+(?:me|us))\b"
    r"|\bsay\s+(?:hi|hello|hey)\s+to\s+(?!" + _AUDIENCE + r")"
    r"|\b(?:meet|this\s+is)\s+(?:my|our)\s+(?:new\s+)?" + _PERSON + r"\b(?!['’]s)"
    r"|\bwe(?:'ve|\s+have|\s+got)\s+(?:a\s+)?(?:visitors?|guests?|company)\b"
    r"|\b(?:walked|came|comes|coming)\s+in(?:to\s+the\s+room)?\s+(?:right\s+)?now\b")
# "I just got home", "we just came back": the speaker arriving is no one new.
_SELF_ARRIVAL_RE = re.compile(
    r"\b(?:i|we)(?:'ve|\s+have)?\s+just\s+" + _ARRIVE_VERB + r"\b")
# A message passed on, or somebody expected or remembered, is not someone
# here now: "say hi to Emmy for me", "we have guests tomorrow", "my friend
# came by yesterday".
_NOT_NOW_RE = re.compile(
    r"\b(?:for\s+me|from\s+me|from\s+us|tomorrow|tonight|later|soon"
    r"|next\s+(?:time|week|weekend|month|year)|will|'ll|going\s+to|gonna"
    r"|coming\s+over|yesterday|earlier|last\s+night|last\s+week"
    r"|this\s+(?:weekend|evening|afternoon|morning)"
    r"|on\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    r"|when|if)\b")

_WEARABLE = (
    r"(?:haircut|hair|shirt|t-shirt|tshirt|dress|glasses|shoes|sneakers|boots"
    r"|jacket|coat|hat|cap|sweater|jumper|hoodie|outfit|look|earrings"
    r"|necklace|watch|tattoo|beard|bag|backpack|scarf|tie|suit)")
_SHOWING_RE = re.compile(
    r"\bcheck\s+(?:this|these)\s+out\b"
    r"|\blook\s+at\s+(?:this|these|what\s+i(?:'ve|'m|\s+have|\s+am|\s+got"
    r"|\s+made|\s+found|\s+bought|\s+drew|\s+built))\b"
    r"|\b(?:i'm|im|i\s+am)\s+(?:holding(?:\s+up)?|showing\s+you|wearing)\b"
    r"|\bholding\s+(?:it|this|these|them)\s+up\b"
    r"|\bhow\s+do\s+i\s+look\b"
    r"|\bhow\s+does\s+(?:this|it)\s+look\s+on\s+me\b"
    r"|\b(?:does|do)\s+(?:this|these|it)\s+look\s+(?:good|ok|okay|nice|right)"
    r"\s+on\s+me\b"
    r"|\b(?:can|do)\s+you\s+see\s+(?:this|these|what\s+i(?:'m|\s+am)\s+"
    r"(?:holding|wearing|showing))\b"
    r"|\bwhat\s+do\s+you\s+think\s+(?:of|about)\s+my\s+new\s+" + _WEARABLE + r"\b")
# "Look at this article", "check this out: https://…": something on a screen,
# which the camera cannot help with.
_ON_A_SCREEN_RE = re.compile(
    r"https?://|\bwww\.|\b(?:link|url|article|post|tweet|video|clip|song|track"
    r"|paper|page|site|website|e-?mail|message|text|sentence|paragraph|quote"
    r"|code|file|document|doc|pdf|list|draft|essay|chart|graph|screenshot"
    r"|spreadsheet|report|thread|comment|function|error|bug|log|reading"
    r"|slide|slides|recipe|book|poem|story)\b")
# "Don't look", "no need to look at me", "stop watching": the camera stays off.
_NO_LOOK_RE = re.compile(
    r"\b(?:don'?t|do\s+not|no\s+need\s+to|never|stop|without)\b[^.!?]{0,30}"
    r"\b(?:look\w*|glanc\w*|peek\w*|camera|watch\w*|see)\b")
_SENTENCE_RE = re.compile(r"[^.!?\n]+")

_PROMPTS = {
    ARRIVAL: (
        "[A GLANCE: from what was just said, someone may have arrived, so you "
        "glanced at the room through your camera on your own; nobody asked "
        "you to look. If you can see who it is, greet them naturally, by name "
        "only when face recognition gives one. If no one new is in view, carry "
        "on without mentioning the glance. Don't describe the room.]"),
    SHOWING: (
        "[A GLANCE: from what was just said, you're being shown something, so "
        "you glanced at the room through your camera on your own; nobody "
        "asked you to look. React to what's being shown if you can make it "
        "out; if you can't, say so in a few words. Don't describe the rest of "
        "the room.]"),
}
LABEL = "[What you glanced at just now:]"


def _normalized(text: str) -> str:
    return re.sub(r"[‘’]", "'", (text or "").lower())


def glance_cue(text: str) -> Optional[str]:
    """ARRIVAL or SHOWING when what was said suggests something to see,
    None otherwise. Run it on the user's own words (bluetools._intent_text),
    never on an attached or pasted document."""
    t = _normalized(text)
    if not t.strip() or _NO_LOOK_RE.search(t):
        return None
    for sentence in _SENTENCE_RE.findall(t):
        arriving = _SELF_ARRIVAL_RE.sub(" ", sentence)
        if _ARRIVAL_RE.search(arriving) and not _NOT_NOW_RE.search(sentence):
            return ARRIVAL
    for sentence in _SENTENCE_RE.findall(t):
        if _SHOWING_RE.search(sentence) and not _ON_A_SCREEN_RE.search(sentence):
            return SHOWING
    return None


def should_glance(text: str, *, owner: bool, outside_text: bool = False,
                  explicit_camera: bool = False, images_pending: bool = False,
                  no_model: bool = False) -> Optional[str]:
    """The cue kind when this turn should glance, None otherwise. Does not
    take the cap: claim() does, once the turn is going to look.

    `owner`: Alex on one of his devices (never Vilda, never email).
    `outside_text`: the message carried an attached or pasted document, which
    is what "check this out" then means. `explicit_camera`: the turn already
    looks on purpose. `images_pending`: a photo was already attached.
    `no_model`: the reply is answered without the model (a zero-LLM tool or a
    grounded fact), so a photo would never be seen."""
    if not owner or explicit_camera or images_pending or no_model:
        return None
    kind = glance_cue(text)
    if kind == SHOWING and outside_text:
        return None
    return kind


def prompt_for(kind: str) -> str:
    return _PROMPTS.get(kind, _PROMPTS[SHOWING])


# ---------------------------------------------------------------- the cap

_lock = threading.Lock()
_last_glance: Optional[float] = None


def claim(now: Optional[float] = None) -> bool:
    """Take the one glance the cap allows, or say no. Taken when the camera
    is tried, not when a photo comes back, so a camera that fails is not
    retried on every message."""
    global _last_glance
    now = time.monotonic() if now is None else now
    with _lock:
        if _last_glance is not None and now - _last_glance < GLANCE_COOLDOWN_SECONDS:
            return False
        _last_glance = now
        return True


def seconds_since(now: Optional[float] = None) -> Optional[float]:
    now = time.monotonic() if now is None else now
    with _lock:
        return None if _last_glance is None else now - _last_glance


def reset() -> None:
    """Forget the last glance (tests)."""
    global _last_glance
    with _lock:
        _last_glance = None


# ---------------------------------------------------------------- the photo

def glance_filename(stamp: str) -> str:
    return f"{GLANCE_PREFIX}{stamp}.jpg"


def is_glance_path(path: str) -> bool:
    return os.path.basename(path or "").startswith(GLANCE_PREFIX)


def discard(paths: Iterable[str]) -> int:
    """Delete glance photos (and nothing else). Returns how many went."""
    gone = 0
    for path in paths or ():
        if not is_glance_path(path):
            continue
        try:
            os.remove(path)
            gone += 1
        except FileNotFoundError:
            pass
        except OSError as e:
            print(f"   [GLANCE] could not delete {os.path.basename(path)}: {e}")
    return gone


def sweep(folder: str, now: Optional[float] = None,
          older_than: float = STALE_SECONDS) -> int:
    """Delete glance photos left in `folder` by a turn that never showed
    them. Returns how many went."""
    now = time.time() if now is None else now
    try:
        names = os.listdir(folder)
    except OSError:
        return 0
    stale = []
    for name in names:
        if not name.startswith(GLANCE_PREFIX):
            continue
        path = os.path.join(folder, name)
        try:
            if now - os.path.getmtime(path) >= older_than:
                stale.append(path)
        except OSError:
            continue
    return discard(stale)


def is_stale(added_at: str, now: Optional[datetime.datetime] = None) -> bool:
    """A queued glance taken more than STALE_SECONDS ago (or with no
    readable time) belongs to a turn that is over."""
    now = now or datetime.datetime.now()
    try:
        taken = datetime.datetime.fromisoformat(added_at)
    except (TypeError, ValueError):
        return True
    return (now - taken).total_seconds() > STALE_SECONDS
