"""
Detector for Blue reading his own code (read_own_code).

Fires on a request about Blue's code in the speaker's own words: "read your
bluetools.py", "how does your memory work in the code", "look at
blue/head.py lines 1000-1100", "search your code for _intent_text". The
selector feeds it the user's ask only (bluetools._intent_text), never an
attached document, so a pasted file naming bluetools.py cannot start a read.

What it must NOT fire on:
  * "my code", "this code" — the speaker's code, not Blue's;
  * zip/postal/area codes, a dress code, a code of conduct, a code word;
  * "your source" — a question about where a claim came from;
  * statements with no ask in them ("I love your code");
  * negated asks ("don't look at your code").

`asks_for_own_code` is the same test as a yes/no, which the chat route uses
to decide whether Alex himself asked for the code on this turn
(blue/server/code_reader.py).
"""

import re
from typing import Dict, List, Optional

from ..constants import ToolPriority
from ..models import ToolIntent
from .base import BaseDetector

TOOL = "read_own_code"

# "your code", "your source code", "your own codebase", "your repo",
# "your python files", "your agentic harness".
_YOUR_CODE_RE = re.compile(
    r"\byour\s+(?:own\s+)?(?:"
    r"(?:python\s+|source\s+)?(?:code\s*base|codebase|code|repo|repository)"
    r"|(?:python|source)\s+(?:files?|modules?|scripts?)"
    r"|(?:agentic\s+|agent\s+|ai\s+|software\s+)?(?:harness|scaffold(?:ing)?)"
    r")(?!\s+(?:of|word|words|name|names|phrase)\b)\b")

# Files named by what they are to him, not by "code" (2026-12-16: "look at
# the files that comprise your agentic harness" went to the library search):
# "the files that make you up", "the modules that run you", "the files
# you're made of". Only what is him counts: "the files that make up your
# library" is the document library.
_HIM = (r"(?:you|yourself|your\s+(?:own\s+)?(?:agentic\s+|agent\s+)?"
        r"(?:harness|scaffold(?:ing)?|system|brain|mind|body|self|program|software"
        r"|code\s*base|codebase|code|architecture|framework|internals))\b")
_FILES_OF_HIM_RE = re.compile(
    r"\b(?:files?|modules?|scripts?|source)\s+(?:that\s+|which\s+)?"
    r"(?:(?:comprise|compose|constitute|make\s+up|define|run|power|drive|implement)\s+" + _HIM
    + r"|make\s+you\s+(?:up|work|tick|run)\b"
    + r"|(?:you(?:'re|\s+are)|you\s+were)\s+(?:made|built|written|coded)\s+(?:of|from|in)\b"
    + r"|you\s+run\s+on\b)")

# "in the code", "inside your code", "from the source code" — about Blue's
# code when the same message is about him ("how does your memory work in
# the code", "where in the code do you handle email").
_IN_THE_CODE_RE = re.compile(
    r"\b(?:in|inside|within|from|through)\s+(?:the|your)\s+(?:source\s+)?code(?:\s*base)?\b")
_ABOUT_YOU_RE = re.compile(r"\b(?:you|your|yourself|blue|hexia)\b")
# Code the speaker brought: "my code", "this code", "the code I sent you",
# "the code you wrote for me" (a snippet in the chat, not his source).
_THEIR_CODE_RE = re.compile(
    r"\b(?:my|this|that|our|his|her|their)\s+code\b"
    r"|\bcode\s+(?:i|we|you|he|she|they)\s+(?:just\s+)?"
    r"(?:sent|wrote|pasted|attached|shared|gave|posted|typed|uploaded)\b")

# "how are you coded", "how is your memory implemented".
_HOW_CODED_RE = re.compile(
    r"\bhow\s+(?:are|were|is|was)\s+(?:you|blue|hexia|(?:your|blue's|hexia's)\s+[\w' -]{1,40}?)"
    r"\s+(?:coded|programmed|implemented)\b")

# An ask, not a remark: a question, a wh-word, an auxiliary that opens a
# question, or a verb asking to see something said as a request ("read…",
# "can you read…", "I want you to look at…") — "I find your code
# confusing" and "your code is a mess" ask for nothing.
_LEAD = r"(?:^|[.!;,:]\s*|\b(?:please|you|to|and|then|now|blue|hexia|let's|lets|go)\s+)"
_ASK_RE = re.compile(
    r"\?|\b(?:how|what|what's|whats|where|which|why|when)\b"
    r"|" + _LEAD + r"(?:does|do|did|is|are|can|could|would|will|should|have|has)\b"
    r"|" + _LEAD + r"(?:read|open|show|look|check|search|grep|find|explain|walk"
    r"|review|scan|go\s+through|dig|peek|print|display|list|view|tell|describe"
    r"|summari[sz]e|inspect|examine|audit|study|pull\s+up|bring\s+up|compare"
    r"|debug|trace|analy[sz]e|take\s+a\s+(?:\w+\s+){0,4}?look)\b")

# "don't look through your camera but at your code": the negation governs
# what comes before the "but", and the "but at" is itself the ask.
_TURN_RE = re.compile(r"\b(?:but|instead|rather)\b")
_REDIRECT_RE = re.compile(
    r"\b(?:look|looking|read|reading|search|searching|check|checking|peek|peeking"
    r"|go\s+through)\b[^.?!;]{0,80}?\b(?:but|instead|rather)\s+(?:rather\s+|instead\s+)?"
    r"(?:at|into|inside|through)\b")

# Asked NOT to: a negation that governs a reading verb ("don't read your
# code", "no need to look at the code") — not "I don't know how your memory
# works in the code", which is an ask.
_NEGATION_RE = re.compile(
    r"\b(?:don'?t|do\s+not|dont|never|no\s+need\s+to|stop|without)\s+"
    r"(?:\w+\s+){0,3}?(?:read|reading|open|opening|look|looking|show|showing"
    r"|search|searching|check|checking|touch|touching|dig|digging|go\s+through"
    r"|going\s+through|peek|peeking|bother)\b")

_LINES_RE = re.compile(
    r"\blines?\s+(\d{1,6})\s*(?:-|–|—|to|through|thru|until|and)\s*(\d{1,6})\b")
_LINE_RE = re.compile(r"\bline\s+(\d{1,6})\b")


# Only a message that could name a file asks git for the file list: one with
# an extension ("head.py"), a module name ("tool_handlers") or "bluetools".
_MAY_NAME_A_FILE_RE = re.compile(r"\.[a-z]{1,4}\b|[a-z0-9]_[a-z0-9]|bluetools", re.I)


def _file_mentions(message: str) -> List[str]:
    if not _MAY_NAME_A_FILE_RE.search(message or ""):
        return []
    try:
        from blue.server.code_reader import find_file_mentions
    except Exception:
        return []
    try:
        return find_file_mentions(message)
    except Exception:
        return []


def _params(message: str, msg_lower: str, files: List[str]) -> Dict:
    """What the request names, for the log and the forced call's context."""
    params: Dict = {}
    if files:
        params["path"] = files[0]
    m = _LINES_RE.search(msg_lower)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        params["start_line"], params["end_line"] = min(a, b), max(a, b)
    else:
        m = _LINE_RE.search(msg_lower)
        if m:
            n = int(m.group(1))
            params["start_line"], params["end_line"] = max(1, n - 20), n + 20
    if params.get("path"):
        params["action"] = "read"
    return params


def _outside_negations(msg_lower: str) -> Optional[str]:
    """The message without what it says NOT to do, or None when a negation
    may govern the rest of it. A negation runs to the next "but", "instead"
    or "rather" ("don't look through your camera but at your code"). With no
    such turn after it, it may govern the whole message ("what's in your
    code? don't read it"), so the message asks for nothing."""
    kept, pos = [], 0
    for m in _NEGATION_RE.finditer(msg_lower):
        if m.start() < pos:
            continue
        turn = _TURN_RE.search(msg_lower, m.end())
        if not turn:
            return None
        kept.append(msg_lower[pos:m.start()])
        pos = turn.start()
    kept.append(msg_lower[pos:])
    return " ".join(kept)


def _detect(message: str, msg_lower: str) -> Optional[ToolIntent]:
    if not msg_lower.strip():
        return None
    said = _outside_negations(msg_lower)
    if said is None or not said.strip():
        return None
    if said != msg_lower:
        # A file named only inside "don't read X but…" is not asked for.
        redirected = bool(_REDIRECT_RE.search(msg_lower))
        message = msg_lower = said
    else:
        redirected = False
    reason = None

    if _YOUR_CODE_RE.search(msg_lower):
        reason = "asks about Blue's own code"
    elif _FILES_OF_HIM_RE.search(msg_lower):
        reason = "asks about the files he is made of"
    elif _THEIR_CODE_RE.search(msg_lower):
        # The speaker's own code, and no "your code" beside it.
        return None
    elif _IN_THE_CODE_RE.search(msg_lower) and _ABOUT_YOU_RE.search(msg_lower):
        reason = "asks how Blue works in the code"
    elif _HOW_CODED_RE.search(msg_lower):
        reason = "asks how Blue is coded"

    files = _file_mentions(message)
    if reason is None and files:
        # A file of his, named in a request: a reading verb, a question,
        # or a line number ("bluetools.py line 1834").
        if _ASK_RE.search(msg_lower) or _LINE_RE.search(msg_lower) \
                or _LINES_RE.search(msg_lower):
            return ToolIntent(
                tool_name=TOOL, confidence=0.92, priority=ToolPriority.HIGH,
                reason=f"names his file {files[0]}",
                extracted_params=_params(message, msg_lower, files))
        return None

    if reason is None or not (_ASK_RE.search(msg_lower) or redirected):
        return None
    return ToolIntent(
        tool_name=TOOL,
        confidence=0.92,
        priority=ToolPriority.HIGH,
        reason=reason,
        extracted_params=_params(message, msg_lower, files),
    )


def asks_for_own_code(text: str) -> bool:
    """True when these words, the speaker's own, ask about Blue's code."""
    text = text or ""
    return _detect(text, text.lower()) is not None


class CodeDetector(BaseDetector):
    """Detects a request to read, list or search Blue's own source code."""

    def detect(self, message: str, msg_lower: str,
               context: Dict) -> List[ToolIntent]:
        intent = _detect(message, msg_lower)
        return [intent] if intent else []
