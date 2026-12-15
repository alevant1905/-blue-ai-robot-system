"""Where each robot is: learned from Alex's own statements, kept per robot.

Nothing in chat wrote data/place.json: its only writer was POST /place from
the chat Context panel. Alex told Blue where he was five times or more
("actually your home is now in my office at laurier", 09-15; "You're in my
office at Laurier", 09-24), and five times Blue answered "I've updated my
location context" with nothing written. On 10-05 the harness drew "I've got
it locked in so I don't drift back to 'home' again" after a remember_fact the
location block never read.

learn_place_statement reads one owner message and returns (scope, place):
"base" for where a robot lives ("your home is now in my office at laurier",
"i'm keeping you here for teaching this year"), "current" for where it is
right now ("you're in my office at laurier", "we are in DH21 right now").
Blue is course material, so "you're in my lecture slides today" and "you're
in the DH399 syllabus as an example" must write nothing (11 of 31 such lines
wrote a place in the first draft): the place phrase's head noun has to be a
place (office, classroom, hall, a room code such as DH21) and not slides,
notes or a syllabus, and a question, a negation or a hypothetical ("imagine
you are in my class", "i will bring you to sb107 tomorrow") writes nothing.

place.json keeps its old shape, the shared base that the running server and
the Context panel read ({"home", "city", "current", "current_set_at"}), and
gains "robots": {"blue": {...}, "hexia": {...}, "pico": {...}}, each robot's
own base and current place over the shared one (robot_place). The heads
travel separately (one on the cart to class, one on the Mac), so a place told
on Hexia's page must not move Blue.

Stdlib only: bluetools and the tests use it, and the log sweep loads it by
file path.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

# The shared base, exactly the keys the running server reads, plus when Alex
# last set or confirmed a base.
PLACE_DEFAULT: Dict[str, Any] = {
    "home": "home", "city": "", "current": None, "current_set_at": None,
    "base_set_at": None,
}

_YOU = r"(?:you(?:['’]re| are)|u(?:['’]re| are| r)|ur|you r)"
_WE = r"(?:we(?:['’]re| are))"
_PHRASE = r"(?P<place>[^.!?\n,;]{2,80})"
_ADVERBS = r"(?:(?:now|right now|currently|physically|actually|still|already|all) )*"

# "for teaching this year", "from now on": a base, not where he is today.
_DURATION_RE = re.compile(
    r"\b(?:this|the|for the) (?:whole |entire )?(?:year|term|semester|school year"
    r"|teaching year|academic year|fall|winter)\b|\bfor (?:teaching|good|the year)\b"
    r"|\bfrom now on\b|\bpermanently\b", re.I)
# Not "your place is in the classroom": that is a role, not an address.
_BASE_RES = (
    re.compile(r"\byour (?:new )?(?:home base|home|base) is (?:now )?(?:in|at) "
               + _PHRASE, re.I),
    re.compile(r"\byou(?:['’]ll)? (?:now )?live (?:now )?(?:in|at) " + _PHRASE, re.I),
    re.compile(r"\b" + _YOU + r" (?:now )?(?:living|based|stationed) (?:in|at) "
               + _PHRASE, re.I),
)
_KEEP_RE = re.compile(
    r"\b(?:i(?:['’]m| am)|we(?:['’]re| are)) (?:going to )?keep(?:ing)? (?:you|u) "
    r"(?:(?P<here>here|there)\b|(?:in|at) " + _PHRASE + r")", re.I)
_YOU_AT_RE = re.compile(
    r"\b" + _YOU + r" " + _ADVERBS + r"(?:here )?(?:in|at) " + _PHRASE, re.I)
_WE_AT_RE = re.compile(
    r"\b" + _WE + r" " + _ADVERBS + r"(?:here )?(?:in|at) " + _PHRASE, re.I)

_QUESTION_START_RE = re.compile(
    r"^\s*(?:(?:so|and|but|ok(?:ay)?|hey|blue|hexia|casper)[, ]+)*"
    r"(?:are|is|am|do|did|does|can|could|will|would|where|what|why|how|when"
    r"|who|should|have|has)\b", re.I)
# Just before the statement, in the same sentence: not said as a fact.
_NOT_ASSERTED_RE = re.compile(
    r"\b(?:not|no longer|never|will|going to|gonna|tomorrow|next|if|maybe"
    r"|might|should|could|would|wish|want|imagine|pretend|suppose|practi[cs]e"
    r"|as if|who|what|whether|where|when|how|why|unless|until|once)\b"
    r"|n['’]t\b|['’]ll\b", re.I)
_NEGATED_RE = re.compile(r"\bnot\b|\bnever\b|n['’]t\b", re.I)

# What follows the place and is not part of it. Spoken messages come without
# punctuation: "we're here in CS101 in front of the class at wilford Laurie
# university I would like you to introduce yourself" (04-01) is CS101.
_TAIL_RE = re.compile(
    r"\s+(?:(?:and|so|but)\s+)?(?:can|could|would|will|please|introduce|tell"
    r"|show|ask|who|what|where|when|how|why|while|because|since|and i|and we"
    r"|and you|for (?:teaching|the|this|good|now)|this (?:year|term|semester"
    r"|morning|afternoon|evening|week)|from now on|now|today|tonight|right now"
    r"|at the moment|not|again|in front of|i|i['’]m|you|you['’]re|u|we"
    r"|we['’]re|he|she|they|it['’]s|let['’]s|do|did|say|wanna|want)\b.*$", re.I)

_DETERMINERS = {"the", "a", "an", "my", "your", "our", "his", "her", "their",
                "this", "that", "these", "those"}
_ADJECTIVES = {"new", "old", "usual", "same", "own", "main", "big", "little",
               "small", "second", "first", "other", "regular"}
# The noun group ends at the first of these: "office at laurier" → office.
_GROUP_BREAKS = {"at", "in", "on", "of", "from", "for", "about", "with", "near",
                 "by", "to", "as", "and", "or", "but", "so", "because", "when",
                 "while", "where", "which", "that", "who", "until", "since",
                 "after", "before", "during", "like", "than"}
# The head noun must be one of these. "class" and "lecture" count only as
# the head: "my class notes" is notes, "my lecture slides" slides.
_PLACE_NOUNS = {"office", "room", "classroom", "class", "lecture", "lab",
                "laboratory", "hall", "building", "campus", "house", "home",
                "cottage", "kitchen", "library", "department", "desk",
                "university", "college", "bedroom", "basement", "studio",
                "theatre", "theater", "garage"}
_PROPER_PLACES = {"laurier": "Laurier", "york": "York", "waterloo": "Waterloo",
                  "kitchener": "Kitchener", "toronto": "Toronto", "dawb": "DAWB"}
# Where "we" are says where Blue is only for a room he is carried to: "we're
# at home" is Alex at home, talking to Blue in his office from the phone.
# A base is a room, not a meeting: "you're in my class this term" is no
# home base.
_EVENT_NOUNS = {"class", "lecture"}
_TEACHING_PLACES = {"office", "room", "classroom", "class", "lecture", "lab",
                    "laboratory", "hall", "building", "campus", "library",
                    "department", "university", "college", "theatre", "theater",
                    "laurier", "york", "dawb"}
# Never a place, wherever it sits in the group: "you're in good hands",
# "you're in the photo from the lab", "the heart of my research".
_NOT_PLACES = {"slides", "notes", "syllabus", "paper", "photo", "picture",
               "video", "book", "chapter", "news", "email", "head", "heart",
               "hands", "best", "way", "front", "middle", "trouble", "charge"}
# "DH21", "SB107", "DAWB 2-138"; not "week 5" or "unit 3".
_ROOM_CODE_RE = re.compile(
    r"^(?:[a-z]{2,5}\d{2,4}[a-z]?|[a-z]{2,5} \d{1,4}-\d{1,4}|dawb \d[\d-]*)$", re.I)
_SENTENCE_RE = re.compile(r"[^.!?;\n]+[.!?]*")
_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’-]*")
_MAX_TEXT = 240
_MAX_PLACE = 60


def _noun_group(place: str) -> list:
    """The words of the place phrase's first noun group, lower-cased, without
    its determiners, possessives and a few adjectives."""
    words = [w.lower() for w in _WORD_RE.findall(place or "")]
    i = 0
    while i < len(words) and (words[i] in _DETERMINERS
                              or re.fullmatch(r"\w+['’]s", words[i])):
        i += 1
    while i < len(words) and words[i] in _ADJECTIVES:
        i += 1
    group = []
    for word in words[i:]:
        if word in _GROUP_BREAKS:
            break
        group.append(word)
    return group


def is_place_phrase(place: str, teaching_only: bool = False,
                    base: bool = False) -> bool:
    """True when `place` names a place: its head noun is a place noun, a
    known place name or a room code ("DH21", "DAWB 2-138"). `teaching_only`:
    one Blue is carried to (where "we" are); `base`: one he can live in."""
    group = _noun_group(place)
    if not group or any(word in _NOT_PLACES for word in group):
        return False
    if _ROOM_CODE_RE.match(" ".join(group[-2:])) or _ROOM_CODE_RE.match(group[-1]):
        return True
    head = group[-1]
    if re.match(r"^\d", head) and len(group) >= 2:   # "room 2-138"
        head = group[-2]
    if base and head in _EVENT_NOUNS:
        return False
    if teaching_only:
        return head in _TEACHING_PLACES
    return head in _PLACE_NOUNS or head in _PROPER_PLACES


def _clean(place: str) -> str:
    """The place as Blue should say it: no trailing clause, "my" → "Alex's",
    room codes in capitals, at most 60 characters on a word boundary."""
    p = _TAIL_RE.sub("", place or "").strip(" \t\"'“”‘’")
    p = re.sub(r"\b(?:my|our)\b", "Alex's", p, flags=re.I)
    p = re.sub(r"\b[a-z]{1,5}\d{1,4}[a-z]?\b", lambda m: m.group(0).upper(), p,
               flags=re.I)
    for low, proper in _PROPER_PLACES.items():
        p = re.sub(rf"\b{low}\b", proper, p, flags=re.I)
    if len(p) > _MAX_PLACE:
        p = p[:_MAX_PLACE].rsplit(" ", 1)[0]
    return p.strip()


def _asserted(sentence: str, match: "re.Match") -> bool:
    before = sentence[max(0, match.start() - 30):match.start()]
    return not (_NOT_ASSERTED_RE.search(before) or _NEGATED_RE.search(match.group(0)))


def _sentence_place(sentence: str, earlier: Iterable[str]) -> Optional[Tuple[str, str]]:
    s = sentence.strip()
    if not s or s.endswith("?") or _QUESTION_START_RE.match(s):
        return None
    for rx in _BASE_RES:
        m = rx.search(s)
        if m and _asserted(s, m):
            place = _clean(m.group("place"))
            if is_place_phrase(place, base=True):
                return "base", place
    m = _KEEP_RE.search(s)
    if m and _asserted(s, m) and _DURATION_RE.search(s):
        if m.group("here"):
            # "here" is only what an earlier message said.
            for prev in reversed(list(earlier)[-6:]):
                got = learn_place_statement(prev)
                if got:
                    return "base", got[1]
            return None
        place = _clean(m.group("place"))
        if is_place_phrase(place, base=True):
            return "base", place
    m = _YOU_AT_RE.search(s)
    if m and _asserted(s, m):
        place = _clean(m.group("place"))
        if _DURATION_RE.search(s):
            if is_place_phrase(place, base=True):
                return "base", place
        elif is_place_phrase(place):
            return "current", place
    m = _WE_AT_RE.search(s)
    if m and _asserted(s, m):
        place = _clean(m.group("place"))
        if is_place_phrase(place, teaching_only=True):
            return "current", place
    return None


def _place_words(place: str) -> set:
    return {w for w in (x.lower().replace("’", "'") for x in _WORD_RE.findall(place or ""))
            if w not in _DETERMINERS and w not in _GROUP_BREAKS
            and w not in {"alex's", "alex"}}


def place_covers(fuller: str, place: str) -> bool:
    """`fuller` names `place` and says at least as much: "Alex's office at
    Wilfrid Laurier University (DAWB 2-138)" covers "Alex's office at
    Laurier"."""
    words = _place_words(place)
    return bool(words) and words <= _place_words(fuller)


def learn_place_statement(text: str, prior_user_texts: Iterable[str] = ()
                          ) -> Optional[Tuple[str, str]]:
    """("base" | "current", place) when `text` states where the robot is, else
    None. `text` is the owner's own words (no attachment); `prior_user_texts`
    his earlier messages, oldest first, which resolve "here" and supply the
    fuller name ("Alex's office" after "you're in my office at laurier")."""
    t = (text or "").strip()
    if not t or len(t) > _MAX_TEXT:
        return None
    prior = [p for p in (prior_user_texts or ()) if isinstance(p, str)]
    found = None
    sentences = [m.group(0) for m in _SENTENCE_RE.finditer(t)]
    for i, sentence in enumerate(sentences):
        got = _sentence_place(sentence, prior + sentences[:i])
        if got:
            found = got
    if not found:
        return None
    scope, place = found
    for prev in reversed(prior[-6:]):
        other = learn_place_statement(prev)
        if other and len(other[1]) > len(place) and place_covers(other[1], place):
            place = other[1]
            break
    return scope, place


def _is_default_home(home: Any) -> bool:
    return not str(home or "").strip() or str(home).strip().lower() == "home"


def robot_place(data: Mapping[str, Any], robot: str) -> Dict[str, Any]:
    """One robot's view of place.json: its own entry over the shared base.

    Its own base, when it has one, replaces the shared home and city. Its own
    current place (or its own "not anywhere special", current None) wins
    when it was set after the shared one: the Context panel without a robot
    and the old server still write the shared one.
    """
    data = data if isinstance(data, Mapping) else {}
    view = {k: data.get(k, PLACE_DEFAULT[k]) for k in PLACE_DEFAULT}
    robots = data.get("robots")
    own = robots.get(robot) if isinstance(robots, Mapping) else None
    if not isinstance(own, Mapping):
        return view
    if str(own.get("home") or "").strip():
        view["home"] = own["home"]
        view["city"] = own.get("city") or ""
    if own.get("base_set_at"):
        view["base_set_at"] = own["base_set_at"]
    stamp = own.get("current_set_at")
    if stamp and str(stamp) >= str(view.get("current_set_at") or ""):
        view["current"] = own.get("current")
        view["current_set_at"] = stamp
    return view


def base_is_set(view: Mapping[str, Any]) -> bool:
    """Alex has said (or the panel set) where this robot lives."""
    return bool(view.get("base_set_at")) or not _is_default_home(view.get("home"))


def apply_learned_place(data: Mapping[str, Any], robot: str, scope: str,
                        place: str, now_iso: str) -> Tuple[Dict[str, Any], str]:
    """place.json with a learned place written to `robot`'s own entry, and
    what happened: "set", "confirmed" (the base on file already names it) or
    "at base" (he is at his base right now).

    A base keeps the fuller wording on file: "your home is in my office at
    laurier" confirms "Alex's office at Wilfrid Laurier University (DAWB
    2-138)" rather than replacing it. A new base clears the current place.
    """
    out = copy.deepcopy(dict(data)) if isinstance(data, Mapping) else {}
    robots = out.get("robots") if isinstance(out.get("robots"), dict) else {}
    out["robots"] = robots
    own = dict(robots.get(robot) or {})
    view = robot_place(out, robot)
    home = str(view.get("home") or "")
    named = base_is_set(view) and place_covers(home, place)
    if scope == "base":
        if not named:
            own["home"] = place
            # The city goes with the base it belonged to.
            own["city"] = (view.get("city") or "") if (
                base_is_set(view) and place_covers(place, home)) else ""
        own["base_set_at"] = now_iso
        own["current"] = None
        own["current_set_at"] = now_iso
        what = "confirmed" if named else "set"
    else:
        own["current"] = None if named else place
        own["current_set_at"] = now_iso
        what = "at base" if named else "set"
    robots[robot] = own
    return out, what
