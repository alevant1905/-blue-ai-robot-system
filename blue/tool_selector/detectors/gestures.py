"""
Detector for a robot proposing a head gesture (propose_head_gesture).

Fires when the speaker asks the robot to design a gesture: "propose a
gesture for when you laugh", "design yourself a new head gesture", "can you
come up with a gesture for surprise?", "make a gesture for thinking". The
tool only stores a PROPOSAL; Alex approves it on /head (blue/gestures.py).

What it must NOT fire on:
  * "gesture" as kindness: "what a nice gesture", "a gesture of goodwill",
    "thanks for the gesture";
  * asking about gestures without asking for one: "do you have gestures?",
    "what gestures can you do?";
  * negated asks: "don't make up any gestures", "no new gestures".

Whole words only (\\b-bounded), as every detector here must be.
"""

import re
from typing import Dict, List, Optional

from ..constants import ToolPriority
from ..models import ToolIntent
from .base import BaseDetector

TOOL = "propose_head_gesture"

_GESTURE = r"(?:head\s+)?(?:gestures?|head\s+(?:movements?|motions?))"

# A making verb, then within a few words the gesture: "design a new head
# gesture", "come up with your own gesture", "propose some gestures".
_MAKE_RE = re.compile(
    r"\b(?:propose|suggest|design|create|make|add|invent|code|build|choreograph"
    r"|draft|sketch|compose|develop|devise|program|write|come\s+up\s+with"
    r"|think\s+up|dream\s+up|work\s+out|make\s+up)\b"
    r"(?:\s+(?:me|us|yourself|himself|herself))?"
    r"(?:\s+(?:a|an|some|one|two|three|a\s+few|new|another|your\s+own|your|own|more"
    r"|little|small|short|quick|subtle|different|better))*"
    r"\s+" + _GESTURE + r"\b")

# "a gesture for when you laugh", "a new gesture for surprise" — an ask with
# the purpose named, even without a making verb.
_FOR_RE = re.compile(
    r"\b(?:a|an|some|new)\s+(?:new\s+)?" + _GESTURE + r"\s+for\b")
_ASK_RE = re.compile(
    r"\?|\b(?:can|could|would|will|please|let's|lets|try|go\s+ahead|i\s+want"
    r"|i'd\s+like|id\s+like|i\s+would\s+like|how\s+about|why\s+don't\s+you)\b"
    r"|^(?:propose|suggest|design|create|make|add|invent|come\s+up|think\s+up)\b")

_NEGATION_RE = re.compile(
    r"\b(?:don'?t|do\s+not|dont|never|no\s+need\s+to|stop|no\s+more|no\s+new"
    r"|without)\s+(?:\w+\s+){0,3}?(?:propose|proposing|suggest|suggesting"
    r"|design|designing|make|making|add|adding|invent|inventing|create|creating"
    r"|come\s+up|gestures?)\b")


# A gesture made for or toward someone is kindness, not a head motion: "make
# a gesture for her birthday", "a gesture of thanks", "a gesture to Mom".
_KINDNESS_RE = re.compile(
    r"\bgestures?\s+(?:of|to|towards?|for\s+(?:her|him|them|my|his|their|our"
    r"|someone|somebody|people|everyone|the\s+family|mom|mum|dad))\b")

# Said as an instruction: at the start of a sentence or after a name or
# "please" ("Blue, design a gesture…"), or addressed to "you" before the verb
# ("you could make a gesture…").
_IMPERATIVE_LEAD_RE = re.compile(
    r"(?:^|[.!?;:,]\s*|\b(?:please|blue|hexia|casper|and|then|now|so|ok|okay"
    r"|maybe|just|go)\s+)$")
_YOU_BEFORE_RE = re.compile(r"\b(?:you|yourself)\b")


def _detect(message: str, msg_lower: str) -> Optional[ToolIntent]:
    text = (msg_lower or "").strip()
    if not text or "gesture" not in text and "head mo" not in text:
        return None
    if _NEGATION_RE.search(text) or _KINDNESS_RE.search(text):
        return None
    m = _MAKE_RE.search(text)
    if m:
        before = text[:m.start()]
        if not (_ASK_RE.search(text) or _IMPERATIVE_LEAD_RE.search(before)
                or _YOU_BEFORE_RE.search(before)):
            return None      # a remark ("people make gestures when they talk")
        reason = "asks for a new head gesture"
    elif _FOR_RE.search(text) and _ASK_RE.search(text):
        reason = "asks for a gesture for a moment"
    else:
        return None
    return ToolIntent(
        tool_name=TOOL,
        confidence=0.9,
        priority=ToolPriority.HIGH,
        reason=reason,
        extracted_params={},
    )


def asks_for_gesture(text: str) -> bool:
    text = text or ""
    return _detect(text, text.lower()) is not None


class GestureDetector(BaseDetector):
    """Detects a request for the robot to design (propose) a head gesture."""

    def detect(self, message: str, msg_lower: str,
               context: Dict) -> List[ToolIntent]:
        intent = _detect(message, msg_lower)
        return [intent] if intent else []
