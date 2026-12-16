"""Finishing a turn: checking the reply, then delivering and recording it.

The 424 lines that run after the model has answered. Detection first — wrong
ages, a dropped family member, a replayed answer, a broken self-description —
then the guards in blue/server/reply_guards.py decide what is actually said,
then the reply is styled, spoken, and written to memory.

Lifted whole out of chat_completions, which is now a readable sequence:
identify the speaker, build the context, generate, finish. The nested helpers
the detection uses (_parrot_norm, _identity_broken, _verbatim_fraction and
friends) came with it — they are only used here.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List

import bluetools as bt
from blue.server import runaway as _runaway
from blue_identity import _ASKS_OR_GREETS_RE
from blue_reply_text import (cut_self_talk, has_tool_markup,
                             strip_block_citations, strip_reasoning_tags)


def _without_written_call(text):
    """The reply with any tool call written out as text taken out: its other
    words, or one honest sentence when there are none. process_with_tools
    settles a written call (tool_pipeline.settle_written_call); this is the
    backstop for a reply it never saw, such as a guard's regeneration."""
    if not has_tool_markup(text):
        return text
    from blue.server.tool_pipeline import written_call_fallback
    kept = written_call_fallback(text)
    print(f"   [WRITTEN-CALL] dropped a tool call written as text "
          f"({len(text)} -> {len(kept)} chars)")
    return kept


# A regeneration with no model turn behind it (a grounded reply) has the
# persona line alone for its system message, and since 10-07 Blue's sets no
# length: "Keep responses brief and natural" left it for the closing note
# and the turn cap (S2), neither of which that retry has. It says it here.
# Hexia's and Casper's lines carry their own length words.
_PERSONA_ONLY_LENGTH = "Keep the reply brief and natural."
_PERSONA_LENGTH_RE = re.compile(r"\b(?:brief|concise|short|too long)\b", re.I)


# Compiled once. These were rebuilt on every single turn, and living inside
# finish() meant the only way to check one was to drive a whole request.
_family_refusal_re = re.compile(
            r"(?:do (?:not|n['’]?t) (?:\w+ )?(?:have|store|keep|retain|access)"
            r"|have no|don['’]?t (?:\w+ )?have)[^.!?]{0,60}"
            r"(?:personal (?:details|information|memor)|"
            r"persistent memor|memor[a-z]* of past|"
            r"(?:real[- ]?world )?facts about (?:you|your)|"
            r"memor[a-z]* (?:of|about) (?:your |the )?(?:family|you)|"
            # "no record of your family" is the phrasing the models
            # actually reach for, and it was not covered — the guard
            # only knew "memory of" and "information about". The same
            # miss showed up in Panel Mode for a named relative
            # ("I don't have any record of a Felix", 2026-08-04).
            r"record[a-z]* (?:of|about|on) "
            r"(?:your |the |a |an )?(?:family|relatives?|brother|sister|parents?|"
            # recorded: "I don't have a record of your dog's name yet" —
            # the pet is in the facts table under pet_name.
            r"dogs?|pets?|cats?|daughters?|sons?|wife|husband|partner)|"
            r"information about (?:your |the )?family)"
            r"|i (?:respect your privacy and|do(?:n['’]?t| not))"
            r"[^.!?]{0,40}store personal"
            r"|do(?:n['’]?t| not) (?:truly |really |actually )?know "
            r"who you are"
            r"|i (?:couldn['’]?t|could not) find[^.!?]{0,60}"
            r"(?:information|records?|contacts?)"
            r"|(?:might|may|could) have been a hallucination"
            r"|was (?:just )?a hallucination"
            # Recorded, and false — the facts table had all of these:
            #   "I don't have the names of other family members yet"
            #   "I don't actually have their ages stored in my permanent memory"
            r"|(?:do(?:n['’]?t| not)|have no) [^.!?]{0,40}"
            r"names? of (?:the )?(?:other )?(?:family|household) members?"
            r"|(?:do(?:n['’]?t| not)) [^.!?]{0,40}"
            r"(?:stored|saved|kept) in my (?:permanent|persistent|long[- ]?term) memor",
            re.I)


def denies_a_known_person(text: str) -> bool:
    """A memory denial that names someone Blue actually has on record.

    Regexes can enumerate words like "family" or "brother"; they cannot
    enumerate people. "I don't have any record of a Felix in our shared
    history" slipped past every pattern because Felix is a name — which is
    exactly the failure that opened the 2026-08-04 investigation. So this
    checks the household roster instead of guessing.

    Deliberately scoped to MEMORY denials. "I don't see Stella's name in the
    syllabus" is an honest answer about a document and must not be touched.
    """
    body = str(text or "")
    if not _MEMORY_DENIAL_RE.search(body):
        return False
    # "I don't know who Howl Satina is — did you mean how old is Athena?" is
    # the check-back a misheard turn should get, not a denial of Athena.
    if bt._CHECKBACK_RE.search(body):
        return False
    if _ABOUT_A_DOCUMENT_RE.search(body):
        return False
    # "I don't know who Chatsubt is ... Alex Levant's hardware" denies
    # Chatsubt, not Alex: look only in the clause the denial governs.
    names = [n for n in _people_on_record() if n]
    for match in _MEMORY_DENIAL_RE.finditer(body):
        clause = re.split(r"[.!?;]|\bbut\b|\u2014", body[match.start():],
                          maxsplit=1)[0]
        head = body[:match.start()]
        # "Felix? I don't have any record of him." / "As for Felix, I don't
        # have anything stored": the name comes first in the same sentence,
        # or the denied clause points back to it with a pronoun.
        # "I don't have any record of that \u2014 Felix hasn't come up": the
        # unnamed object is named after the dash.
        rest = body[match.start() + len(clause):]
        if rest.startswith("\u2014") and _UNNAMED_OBJ_RE.search(clause.strip()):
            clause += " " + re.split(r"[.!?;]", rest[1:], maxsplit=1)[0]
        if _BACKREF_RE.search(clause):
            scope = " ".join(re.split(r"[.!?;]|\u2014", head)[-3:]) + " " + clause
        else:
            scope = re.split(r"[.!;]|\u2014", head)[-1] + " " + clause
            # "Sorry Alex, I don't have any record of a Chatsubt": addressed,
            # not denied.
            for n in names:
                scope = re.sub(rf"(?:^|\b(?:sorry|hi|hey|okay|ok|well|hmm|yes|no|so)\b)"
                               rf",?\s*{re.escape(n)}\s*,", " ", scope.strip(), flags=re.I)
                scope = re.sub(rf",\s*{re.escape(n)}\s*(?=[.!?]|$)", " ", scope, flags=re.I)
        scope = scope.lower()
        if any(re.search(rf"\b{re.escape(n.lower())}\b", scope) for n in names):
            return True
    return False


_BACKREF_RE = re.compile(r"\b(?:him|her|them|he|she|they)\b", re.I)
_UNNAMED_OBJ_RE = re.compile(
    r"\b(?:that|this|it|anything|anyone|anybody|someone|him|her|them)\s*$", re.I)


def _people_on_record() -> List[str]:
    """Everyone Blue has a name for — not the same as the household roster.

    `bt._canonical_household_names()` answers "who lives here", and is used to
    check a roster is complete. That deliberately excludes the brother, his
    wife, and the partner's parents — which is why "I don't have any record of
    a Felix" was invisible to a check built on it. This answers the different
    question: whose name would Blue be wrong to deny knowing.
    """
    try:
        if not (bt.ENHANCED_MEMORY_AVAILABLE and bt.memory_system):
            return []
        facts = bt.memory_system.load_facts() or {}
    except Exception:
        return []
    names: List[str] = []
    for key, value in facts.items():
        if not str(key).endswith(("_name", "_names", "_spouse")):
            continue
        if bt.memory_system._is_bot_fact(key):
            continue
        for piece in re.split(r"[,|;]|\sand\s", str(value or "")):
            piece = piece.strip()
            if len(piece) > 1 and piece.lower() not in (n.lower() for n in names):
                names.append(piece)
    return names


# "no record of", "don't remember", "not in my memory" — the memory-shaped
# denials, as opposed to a denial about what a document contains.
_MEMORY_DENIAL_RE = re.compile(
    r"\b(?:do(?:n['’]?t| not)|have no|haven['’]?t)\b[^.!?]{0,50}"
    r"(?:record|memor|recollection|stored|saved|on file|know who|met)"
    r"|\bnot in my (?:memory|records?)\b",
    re.I)

_ABOUT_A_DOCUMENT_RE = re.compile(
    r"\b(?:in (?:the |your |that )?(?:document|documents|syllabus|file|files|"
    r"pdf|paper|reading|folder|library)|search (?:results?|snippets?))\b", re.I)

# Compiled once. These were rebuilt on every single turn, and living inside
# finish() meant the only way to check one was to drive a whole request.
_flat_denial_re = re.compile(
            r"\bi (?:don['’]?t|do not) have (?:consciousness|a sense of self|"
            r"subjective experience|feelings|an? inner life|"
            r"an? (?:\w+ )?['\"“”‘’]?j[-_ ]?space|any form of internal|"
            r"an? (?:internal|inner) (?:mental )?(?:space|workspace)|"
            r"a persistent (?:inner )?workspace)", re.I)




def _parrot_norm(s):
    """Text reduced to comparable words, for the repetition checks."""
    return re.sub(r'\W+', ' ', (s or '').lower()).strip()


def _verbatim_fraction(reply_text, source_norm, min_sents):
    """How much of a reply's substance is lifted word for word.

    Only long sentences count, and only once there are `min_sents` of them:
    a short reply that happens to share a phrase is not a recitation.
    """
    if not source_norm:
        return 0.0
    sentences = re.split(r'(?<=[.!?])\s+', reply_text or '')
    long_sents = [s for s in sentences if len(_parrot_norm(s)) >= 40]
    if len(long_sents) < min_sents:
        return 0.0
    hits = sum(1 for s in long_sents if _parrot_norm(s) in source_norm)
    return hits / len(long_sents)

# The daily briefing and reminder alerts (blue_proactive) around a reply. The
# page thread still carries them in the displayed text, and older log rows
# carry them in front; neither is something the model said.
_PROACTIVE_RE = re.compile(
    r"(?:Here's your day — (?:one thing|\d+ things) on the calendar: .*?(?:AM|PM)\."
    r"(?: Heads up — \".*?\" and \".*?\" (?:overlap on your schedule|are scheduled "
    r"at the same time|are only \d+ min apart)\.)*"
    r"|Heads up, [^—\n]{1,40} — '.*?' (?:is starting now|started at [^.\n]*"
    r"|in \d+ minutes?|(?:today|tomorrow) at [^.\n]*|on \w+ at [^.\n]*)\.)\s*",
    re.S)


def _without_proactive(text):
    return _PROACTIVE_RE.sub("", text or "").strip()


def _lcp(a, b):
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def _shared_opening(reply, norms):
    """A reply that opens with a long stretch of an earlier one.

    The 2026-08-10 agenda reply came back as the 180-character clip the
    prompt quoted plus a new ending ("…before you all adjourn."): neither an
    exact match nor two recycled sentences, so no net caught it.
    """
    norm = _parrot_norm(reply)
    if len(norm) < 40:
        return False
    for earlier in norms:
        if len(earlier) < 40:
            continue
        shared = _lcp(norm, earlier)
        if shared >= 100 and shared >= 0.6 * len(norm):
            return True
    return False


# Asked to hear it again: a verbatim repeat is then the right answer. The
# negative list keeps "Don't repeat yourself", "one more time, briefly"-style
# retries and "repeat that in French" from being taken as a request for the
# same words.
_REPEAT_ASK_RE = re.compile(
    r"\b(?:(?:say|read|play) (?:that|it|this) (?:one more time|again|back)"
    r"|say again\s*[?.!]*$"
    r"|repeat (?:that|it|this|what you (?:just )?said|the last (?:part|bit|line|sentence))"
    r"|(?:can|could|would) you repeat\b"
    r"|come again\s*[?.!]*$"
    r"|what did you (?:just )?say"
    r"|did(?:n['’]?t| not) (?:quite )?(?:hear|catch) (?:you|that|it|what you said"
    r"|the (?:first|last) (?:time|part))"
    r"|(?:want|like|need) to hear (?:it|that) again"
    r"|one more time\s*[?.!]*$)", re.I)
_SHOW_AGAIN_RE = re.compile(
    r"\b(?:let(?:['’]?s| me)|can i|show me|give me)\s+(?:see|read|have)?\s*"
    r"(?:the|that|your)\s+(?:script|draft|intro(?:duction)?|speech|text|version)\b",
    re.I)
# "redo the intro", "try again": a new version, never permission to replay.
_REDO_RE = re.compile(r"\b(?:re-?do|do (?:it|that) (?:again|over)|try (?:it |that )?again)\b", re.I)
# "change the date to Friday and show me the draft" asks for an EDITED draft.
_EDIT_ASK_RE = re.compile(
    r"\b(?:change|fix|edit|update|revise|rewrite|add|remove|drop|replace|move|swap|"
    r"shorten|lengthen|make it|new|revised|updated|corrected|with the)\b", re.I)


def _explicit_repeat(text):
    """This message plainly asks for the same words again."""
    t = bt._intent_text(text) if isinstance(text, str) else ""
    if not t or _REPEAT_NOT_RE.search(t):
        return False
    if _REPEAT_ASK_RE.search(t):
        return True
    return bool(_SHOW_AGAIN_RE.search(t) and not _REDO_RE.search(t)
                and not _EDIT_ASK_RE.search(t))
_DELIVER_RE = re.compile(
    r"\b(?:tell|introduce|present|read|say|give)\b[^.!?]{0,40}\b(?:to |for )?"
    r"(?:the|this|my) (?:class|students|audience|room)\b", re.I)
_SELF_INTRO_ASK_RE = re.compile(
    r"\b(?:introduce yourself|about yourself|who you are|what you are)\b", re.I)
_REHEARSAL_RE = re.compile(r"\b(?:practi[cs]e|rehearse|rehearsal|draft|script)\b", re.I)
_REPEAT_NOT_RE = re.compile(
    r"\b(?:do(?:n['’]?t| not)|dont|stop|never|quit|not when you)\b[^.!?]{0,25}\brepeat"
    r"|\bin (?:french|english|danish|russian|greek|spanish|german|another language"
    r"|other words)\b"
    r"|\bdifferent(?:ly| way)\b|\bbriefly\b|\bshorter\b", re.I)


# "I have updated my records", "I've locked that in" — first-person, past
# tense, about Blue's memory. Measured on the log it matches claims only, not
# requests ("tell me what it is so I can lock it in") or recall ("here is what
# I have stored in my memory").
_WRITE_CLAIM_HEAD = (r"(?<!what )\bi(?:['’]ve| have| just| now)\s+(?:now\s+|just\s+|also\s+)?"
                     r"(?:updated|corrected|fixed|changed|saved|stored|recorded|logged"
                     r"|committed|locked)\b")
_MEMORY_WRITE_CLAIM_RE = re.compile(
    _WRITE_CLAIM_HEAD +
    r"(?:[^.!?]{0,30}\b(?:records?|memory|memories|notes?|facts?|profile)\b"
    r"|\s+(?:that|this|it)\s+in\b)", re.I)
# "I've saved a description of Clover" (09-23) said what was kept, not where.
# Judged only when the user asked for something to be kept: on "what does
# clover look like?", "I've stored her appearance as short dark hair" is
# recall, and remember_person does keep a description (its `appearance`
# becomes typical_appearance). Faces are the face check's.
_LOOK_WRITE_CLAIM_RE = re.compile(
    _WRITE_CLAIM_HEAD + r"[^.!?]{0,30}\b(?:description|appearance|look)\b", re.I)
# "I've saved her features to my visual memory, so I should be able to
# recognize Clover next time she's in view" (09-23): no photo was enrolled,
# and remember_person never stores a face. A stored face, someone's photo, or
# a promise to recognize someone later. `who` is the claim's subject: only a
# subject with a reference photo backs it, never a name elsewhere in the
# sentence ("Got it, Alex — I've saved her features so I'll recognize Clover").
_FACE_SAVED = (r"\bi(?:['’]ve| have| just| now)\s+(?:now\s+|just\s+|also\s+)?"
               r"(?:saved|stored|recorded|logged|kept|captured|memori[sz]ed|locked in)\s+")
_FACE_WHOSE = r"(?P<who>her|his|their|your|[a-z]+(?=['’]s\b))(?:['’]s)?\s+"
# Features only as someone's: "I've stored the main features of each tool" is
# no face.
_FACE_STORED_RE = re.compile(
    _FACE_SAVED + r"(?:" + _FACE_WHOSE + r"(?:\w+\s+){0,2}?(?:face|features)"
    r"|(?:\w+\s+){0,2}?(?:face|facial features))\b", re.I)
# A photo only as someone's, or a reference photo: "I've saved the photo
# locally, but the email failed" and "I just captured a picture: you're at
# your desk" are the camera. Not someone's photo of something: "I've saved
# your picture of Biscuit to the shared folder".
_PHOTO_STORED_RE = re.compile(
    _FACE_SAVED + r"(?:" + _FACE_WHOSE + r"(?:\w+\s+)?(?:photo|picture|image)\b(?!\s+of\b)"
    r"|(?:a|the)\s+reference\s+(?:photo|picture|image)\b)", re.I)
# A look or appearance is what remember_person keeps ("I've stored her
# appearance — short dark hair and round glasses"); it is a face claim only
# when it is someone's and the sentence promises to recognize them ("… for
# future recognition", 03-21). "I've saved the assignment description, so I
# can help you identify the key requirements" is no face, and "I've saved her
# description, but I can't identify people from a description alone" is the
# honest answer.
_LOOK_STORED_RE = re.compile(
    _FACE_SAVED + _FACE_WHOSE + r"(?:\w+\s+){0,2}?"
    r"(?:look|appearance|description)\b", re.I)
_RECOGNITION_PROMISE_RE = re.compile(
    r"\bfor (?:(?:future|later|face|facial)\s+)?recognition\b"
    r"|\b(?:to|helps? me|lets? me)\s+(?:recogni[sz]e|identify|spot)\s+"
    r"(?:her|him|them|(?-i:[A-Z][a-z]+))\b", re.I)
# "… but I won't be able to recognize her by face".
_NEGATION_RE = re.compile(r"\b(?:not|never|cannot|unable)\b|n['’]t\b", re.I)
# Not "match" or "again": "so I can match her when you bring her up again" is
# about conversation, not the camera.
_FACE_PROMISE_RE = re.compile(
    r"\bso (?:that )?i(?:['’]ll| will| can| should be able to| am able to)\s+"
    r"(?:be able to\s+)?(?:recogni[sz]e|identify|spot)\s+"
    r"(?P<who>her|him|them|(?-i:[A-Z][a-z]+))\b[^.!?]{0,40}"
    r"\b(?:next time|in the future|automatically|by face|by sight)", re.I)
_FACE_CLAIM_RES = (_FACE_STORED_RE, _PHOTO_STORED_RE, _LOOK_STORED_RE, _FACE_PROMISE_RE)
_FACE_PRONOUNS = {"her", "his", "their", "your", "him", "them"}
# The honest version: the photo is still to come, or is an upload. "To
# recognize her face automatically in the future, I need a clear reference
# photo"; "I've saved his photo with the rest of your uploads". It makes a
# promise or someone's photo honest, never a face, features or reference
# photo Blue says he has saved: "I've saved her features, and once you add a
# photo I'll recognize her" is still a claim.
_FACE_COND_RE = re.compile(
    r"\bupload|\benrol"
    r"|\b(?:need|needs|require[sd]?|without|until|getting|get)\b[^.!?]{0,40}"
    r"\b(?:photo|picture|image)"
    r"|\b(?:once|if|after)\b[^.!?]{0,60}\b(?:add|give|send|share)\b", re.I)
# Or no claim at all: a question, or a photo someone else added ("the
# reference photo you added for him").
_FACE_ASIDE_RE = re.compile(
    r"\?\s*$|\bphoto (?:you|he|she|alex|they) (?:added|uploaded)\b", re.I)
# Or telling the user how to add one, which the prompt asks for: "Add a
# reference photo on my Visual Memory page so I can recognize her next time",
# "Snap a picture of her for my Visual Memory page", "I'd suggest adding a
# reference photo of her". Advice only when the clause has no subject or "you"
# as its last one, once a suggestion ("I'd suggest", "we could") is set
# aside: "I'll add her photo", "let me snap her picture" and "I've put her on
# my Visual Memory page, so I'll recognize her" are Blue saying he did it.
# The -ing form only after a suggestion: "Thanks for sharing her photo, so
# I'll recognize her" is not advice.
_PHOTO_ADVICE_RE = re.compile(
    r"(?:\b(?:add|take|snap|pop|grab|put|drop|send|share|upload|use|open"
    r"|(?:go|head) (?:over )?to)"
    r"|\b(?:try|consider|suggest|recommend|about|mind)\s+(?P<ing>adding|taking"
    r"|snapping|popping|grabbing|putting|dropping|sending|sharing|uploading"
    r"|using|opening))\b"
    r"[^.!?]{0,40}?\b(?:photo|picture|image|selfie|visual memory page)\b", re.I)
_SUGGESTS_RE = re.compile(
    r"\b(?:i(?:['’]d| would)?\s+(?:suggest|recommend|advise)"
    r"|we\s+(?:can|could|should|might|may))\b", re.I)
_CLAUSE_BREAK_RE = re.compile(r"[,;:(—–]|\s-\s")
_CLAUSE_SUBJECT_RE = re.compile(r"\b(?:i|we|you|he|she|they|let me)\b", re.I)
# Only a face-enrolment tool backs a face claim. None exists in chat yet.
_FACE_WRITE_TOOLS = {"remember_face"}
# The camera's own photo is no face on file: "I've saved your photo" after a
# capture is true. A capture is never a reference photo, though, and puts
# no photo in visual memory: "I've saved a reference photo of Clover from the
# camera" is the claim the fallback corrects.
_CAMERA_TOOLS = {"capture_camera", "email_snapshot", "take_screenshot"}
_NOT_A_CAPTURE_RE = re.compile(r"\breference\b|\bvisual memory\b", re.I)
_FACE_FALLBACK = ("I can't recognise a face until a reference photo is added "
                  "on my Visual Memory page.")
# "I've updated my location context: I'm currently based in your office at
# Laurier" (09-15 twice, 09-16, 09-24): each followed a plain statement, which
# the save-claim check never judges, and nothing had been written.
_LOCATION_CLAIM_RE = re.compile(
    r"\bi(?:['’]ve| have)\s+(?:now\s+)?(?:updated|changed|set|saved|noted)\s+"
    r"(?:my\s+)?(?:location|whereabouts|where i am)(?:\s+context)?\b", re.I)
_PLACE_WRITE_TOOLS = {"set_place"}
_REMINDER_CHANGE_CLAIM_RE = re.compile(
    r"\bi(?:['’]ve| have| just)\s+(?:just\s+)?(?:cleared|cancel+ed|deleted|removed"
    r"|ended|archived)\b[^.!?]{0,40}\breminders?\b"
    r"|\bfinished clearing\b[^.!?]{0,40}\breminders?\b", re.I)
_MEMORY_WRITE_TOOLS = {"remember_fact", "remember_person", "remember_place",
                       "add_contact", "create_note", "update_note",
                       "create_document"}
_REMINDER_WRITE_TOOLS = {"cancel_reminder", "reschedule_reminder",
                         "complete_reminder", "create_reminder"}
# Any real write backs a "…locked it in / saved that in…" claim: "I've
# locked it in for Friday at 3 PM" after create_reminder is true.
_ANY_WRITE_TOOLS = (_MEMORY_WRITE_TOOLS | _REMINDER_WRITE_TOOLS
                    | {"create_task", "complete_task", "write_file"})
# The user asked for something to be kept.
_STORE_REQUEST_RE = re.compile(
    r"\b(?:remember|update (?:your|my) (?:memory|records?)|save (?:that|this|it)"
    r"|don['’]?t forget|lock (?:that|it|this) in|make a note|note (?:that|this))\b",
    re.I)
# "All I have saved in my memory about Felix is…", "The only address I have
# saved in my records is…" — recall, not a claim of a new save.
_RECALL_BEFORE_RE = re.compile(
    r"\b(?:all|everything|anything|nothing|only|what|that|which|the \w+)\s*$", re.I)
_RECALL_AFTER_RE = re.compile(
    r"^[^.!?]{0,40}?\b(?:is|are|was|says|shows|include[sd]?)\b", re.I)


_BARE_ACK_RE = re.compile(
    r"(?:got it|okay|ok|done|sure|understood|right|noted|all set|"
    r"my (?:mistake|bad|apologies)|thanks?(?: you)?)[.!,]*"
    r"(?:\s*(?:alex|dr\.? levant|doctor levant))?[.!,]*", re.I)


def _substantive(text):
    """More than an acknowledgement: "She's 11 now." is; "Got it." is not."""
    text = (text or "").strip()
    return len(text.split()) >= 3 and not _BARE_ACK_RE.fullmatch(text)


def _claim_matches(pattern, sentence):
    """The matches of `pattern` in `sentence` that are not recall."""
    for m in pattern.finditer(sentence):
        if _RECALL_BEFORE_RE.search(sentence[:m.start()]):
            continue
        if _RECALL_AFTER_RE.search(sentence[m.end():]):
            continue
        yield m


def _claims(pattern, sentence):
    return next(_claim_matches(pattern, sentence), None) is not None


def _first_advice(sentence):
    """Where `sentence` first tells the user how to add a photo, rather than
    saying Blue has one (None: it never does). The last subject before the
    advice in its clause is "you", or there is none (an imperative)."""
    for m in _PHOTO_ADVICE_RE.finditer(sentence):
        verb = m.start("ing") if m.group("ing") else m.start()
        clause = _CLAUSE_BREAK_RE.split(sentence[:verb])[-1]
        subjects = _CLAUSE_SUBJECT_RE.findall(_SUGGESTS_RE.sub(" ", clause))
        if not subjects or subjects[-1].lower() == "you":
            return m.start()
    return None


def _camera_photo(m, sentence, camera):
    """`m`, a _PHOTO_STORED_RE match, is the camera's own picture: someone's
    photo after a camera tool ran this turn, or "your photo" after one in the
    last half hour ("did you save it?" → "I've saved your photo")."""
    who = (m.group("who") or "").lower()
    if not camera or not who or _NOT_A_CAPTURE_RE.search(sentence):
        return False
    return camera == "turn" or who == "your"


def _face_claim(sentence, enrolled_names=(), camera=""):
    """`sentence` says a face is on file, or promises to recognize someone,
    and nothing makes it true.

    True of it only when its subjects all have a reference photo: "I've
    saved his photo, so I'll recognize Felix next time" with Felix enrolled.
    A name elsewhere in the sentence ("Got it, Alex — …") backs nothing.
    `camera`: "turn" when a camera tool ran this turn, "recent" when one
    succeeded in the last half hour; its photo is the capture.

    A photo still to come or advice on adding one makes a promise honest
    ("Add a reference photo … so I can recognize her next time"), never what
    Blue says he has done: "I've saved her features so I'll recognize her
    next time; feel free to add a photo too" is still a claim.
    """
    advice = _first_advice(sentence)

    def advised(m):
        return advice is not None and m.start() > advice

    def promised(m):
        clause = _CLAUSE_BREAK_RE.split(sentence[:m.start()])[-1]
        return not advised(m) and not _NEGATION_RE.search(clause)

    conditional = bool(_FACE_COND_RE.search(sentence))
    found = list(_claim_matches(_FACE_STORED_RE, sentence))
    # Someone's photo may be an upload or the camera's; a reference photo
    # Blue says he saved never is.
    found += [m for m in _claim_matches(_PHOTO_STORED_RE, sentence)
              if not (m.group("who") and conditional)
              and not _camera_photo(m, sentence, camera)]
    if not conditional:
        promises = [m for m in _claim_matches(_FACE_PROMISE_RE, sentence)
                    if not advised(m)]
        found += promises
        if promises or any(promised(m) for m in
                           _RECOGNITION_PROMISE_RE.finditer(sentence)):
            found += list(_claim_matches(_LOOK_STORED_RE, sentence))
    if not found or _FACE_ASIDE_RE.search(sentence):
        return False
    named = {m.group("who").lower() for m in found if m.group("who")} - _FACE_PRONOUNS
    enrolled = {str(n).lower() for n in enrolled_names or () if n}
    return not (named and named <= enrolled)


def _enrolled_face_names():
    """Who has a reference photo on disk — the people a face claim may name.

    Empty when visual memory is unavailable, which judges every face claim.
    """
    try:
        people = bt.get_visual_memory().entities_with_images("person")
    except Exception:
        return set()
    names = set()
    for person in people:
        for key in ("name", "source_name"):
            name = str(person.get(key) or "").strip()
            if name:
                # "Alex (Doctor Levant)" is named in a reply as "Alex".
                names.update({name, name.split(" (")[0].strip()})
    return names


def _scrub_unbacked_write_claims(reply, outcomes, user_text="", recent=(),
                                 enrolled_names=()):
    """Remove claims of a save, a stored face, a moved location or a cleared
    reminder that cannot be true.

    "How old is athena" → "She's 11 now. I've updated my records so it sticks
    this time" (2026-08-15): nothing was written. "Just finished clearing out
    those last CMDS4740 reminders" (08-11): no reminder tool ran.

    Judged narrowly, because a wrong "not saved" is as false as a wrong
    "saved": `outcomes` is this turn's tool record (None: nobody collecting,
    judge nothing) and `recent` the tools that succeeded in the last half
    hour. A save claim is judged only when the user asked a question (a save
    does not answer one) or asked for a save that no tool made; a plain
    statement may still be saved by the background extractor after the reply.

    Two claims are judged on every turn, statements included, because nothing
    that runs after the reply can make them true: a stored face or a promise
    to recognize someone, unless its subject is someone in `enrolled_names`
    (who has a reference photo) or a face tool ran this turn; and "I've
    updated my location", unless set_place ran this turn. A recent
    remember_person backs neither: it stores a name, role and description,
    never a face (09-23, "that's Clover, she's a TA" → "I've saved her
    features … so I should be able to recognize Clover next time"). Its
    description is true, though: "I've stored her appearance" is judged as a
    face claim only beside a promise to recognize her. Kept: a promise that
    rests on a photo still to come or on advice to add one ("Add a reference
    photo on my Visual Memory page so I can recognize her next time"), and
    someone's photo after a camera tool, which is never a reference photo.
    """
    if outcomes is None or not reply:
        return reply
    this_turn = {o.get("name") for o in outcomes if o.get("success")}
    succeeded = this_turn | set(recent or ())
    # Run this turn, not only succeeded: a failed email_snapshot still saved
    # its photo. Or earlier: "did you save it?" → "I've saved your photo".
    if {o.get("name") for o in outcomes} & _CAMERA_TOOLS:
        camera = "turn"
    else:
        camera = "recent" if set(recent or ()) & _CAMERA_TOOLS else ""
    user = user_text or ""
    checks = []
    # The face check goes first: "remember what she looks like" answered
    # with a saved face should get the photo fallback, not "say remember
    # that … and I'll keep it", which no saying can make true.
    if not this_turn & _FACE_WRITE_TOOLS:
        checks.append(("face", lambda s: _face_claim(s, enrolled_names, camera),
                       _FACE_FALLBACK))
    if not this_turn & _PLACE_WRITE_TOOLS:
        checks.append(("location", lambda s: bool(_LOCATION_CLAIM_RE.search(s)),
                       "Got it."))
    store_asked = bool(_STORE_REQUEST_RE.search(user))
    if (not succeeded & _ANY_WRITE_TOOLS
            and (_ASKS_OR_GREETS_RE.search(user) or store_asked)):
        checks.append(("save", lambda s: (
                           _claims(_MEMORY_WRITE_CLAIM_RE, s)
                           or (store_asked and _claims(_LOOK_WRITE_CLAIM_RE, s))),
                       "Got it — though that isn't saved to my long-term "
                       "memory yet. Say “remember that …” and I'll keep it."))
    if not succeeded & _REMINDER_WRITE_TOOLS:
        checks.append(("reminder", lambda s: _claims(_REMINDER_CHANGE_CLAIM_RE, s),
                       "I haven't changed any reminders yet — tell me which "
                       "one and I'll do it."))
    out = reply
    for label, claimed, fallback in checks:
        # Split keeping the whitespace, so the paragraph breaks survive.
        parts = re.split(r"(?<=[.!?])(\s+)", out.strip())
        sentences, gaps = parts[0::2], parts[1::2] + [""]
        if not any(claimed(s) for s in sentences):
            continue
        kept = []
        for s, gap in zip(sentences, gaps):
            if not claimed(s):
                kept.append([s, gap])
            elif kept and "\n" in gap:
                kept[-1][1] = gap   # a dropped paragraph end still ends one
        remainder = "".join(s + gap for s, gap in kept).strip()
        if label == "location":
            # "Got it. I've updated my location context: ..." — whatever
            # acknowledgement is left is enough.
            out = remainder or fallback
        else:
            out = remainder if _substantive(remainder) else fallback
        print(f"   [MEMORY] removed a claim nothing backs ({label})")
    return out


# "not in kitchener. in waterloo at laurier": the right answer is the same
# reply with the detail fixed, and most of its sentences come back verbatim.
_REISSUE_CUE_RE = re.compile(r"\bnot (?:in|at|a|an|my|the|on)\b", re.I)
# A write confirmation: short, and says what was done.
_CONFIRMATION_RE = re.compile(
    r"\b(?:done|saved|added|set|scheduled|created|updated|cancel{1,2}ed|removed|"
    r"deleted|cleared|marked|noted|locked (?:it|that) in|on your (?:calendar|list)|"
    r"reminder)\b", re.I)


_REISSUE_STOPWORDS = frozenset(
    "that this with what your from have they them their there then than "
    "about just like when were will would could should also into only".split())


def _corrected_reissue(text, earlier, reply, recents):
    """The reply re-issues an earlier one with a detail the user replaced.

    "not in kitchener. in waterloo at laurier": the replaced word was in the
    reply being re-issued and is gone from this one, and a new word from the
    same correction, which that reply lacked, is in it. A complaint ("I didn't ask about GPS") is not a
    correction, and must not switch the near-replay check off. The correction
    is the last user message, or the one before a bare "redo the intro".
    """
    if not reply:
        return False
    t = bt._intent_text(text) if isinstance(text, str) else ""
    candidates = [t]
    if _REDO_RE.search(t) and earlier and isinstance(earlier[-1], str):
        candidates.append(bt._intent_text(earlier[-1]))
    # The reply being re-issued: the recent one it shares most sentences with.
    def _sents(x):
        return {re.sub(r"\W+", " ", p.lower()).strip()
                for p in re.split(r"(?<=[.!?])\s+", x or "") if len(p.strip()) >= 20}
    mine = _sents(reply)
    source = max((r or "" for r in recents), key=lambda r: len(mine & _sents(r)),
                 default="")
    if not mine & _sents(source):
        return False
    said = source.lower()
    low_reply = reply.lower()
    in_reply = set(re.findall(r"[a-z][a-z'’-]{3,}", low_reply))
    has = lambda word, hay: re.search(rf"\b{re.escape(word)}\b", hay) is not None
    for c in candidates:
        low = c.lower()
        for m in _REISSUE_CUE_RE.finditer(low):
            old = re.match(r"\s*([a-z][a-z'’-]{3,})", low[m.end():])
            if not old or not has(old.group(1), said) or has(old.group(1), low_reply):
                continue
            new = {w for w in re.findall(r"[a-z][a-z'’-]{3,}", low)
                   if w not in _REISSUE_STOPWORDS and w != old.group(1)}
            if any(w in in_reply and not has(w, said) for w in new):
                return True
    return False


def _rehearsed_source(reply, messages, lenient=False):
    """True when `reply` mostly reuses an earlier reply that answered a
    rehearsal ("let's practice. introduce yourself to the class")."""
    if not reply or not messages:
        return False

    def sents(s):
        return {x for x in (re.sub(r"\W+", " ", p.lower()).strip()
                            for p in re.split(r"(?<=[.!?])\s+", s or "")) if len(x) >= 25}

    mine = sents(reply)
    if not mine:
        return False
    prior_user = ""
    for m in (messages or [])[-24:]:
        content = m.get("content") if isinstance(m.get("content"), str) else ""
        if m.get("role") == "user":
            prior_user = bt._intent_text(content)
        elif m.get("role") == "assistant" and content:
            # The reply must BE the rehearsed piece, nothing added: "tell the
            # class what we'll cover next week" answered with the intro plus
            # a new sentence is the 2026-07-09 replay bug.
            if ((not (mine - sents(content)) or (
                    lenient and len(mine & sents(content)) >= max(2, len(mine) // 2)))
                    and (_DELIVER_RE.search(prior_user) or _REHEARSAL_RE.search(prior_user))):
                return True
    return False


def _repeat_requested(text, earlier=(), messages=None, reply=""):
    """Asked to hear it again, in THIS message.

    "lets see the script" asks for the prepared text; a rehearsed piece asked
    for "for the class" is a delivery, not a replay. The replay guards fought
    both in September and regenerated the script away. Only the current
    message counts: an earlier "say that again", once answered, must not
    exempt the next replay.
    """
    if _explicit_repeat(text):
        return True
    t = bt._intent_text(text) if isinstance(text, str) else ""
    if (not t or _REPEAT_NOT_RE.search(t) or _REDO_RE.search(t)
            or not _DELIVER_RE.search(t)):
        return False
    # "tell the class about yourself" asks for the rehearsed intro itself, so
    # a line added to it is still the intro (guard_identity still checks it);
    # "tell the class what we'll cover" asks for something new.
    return _rehearsed_source(reply, messages, lenient=bool(_SELF_INTRO_ASK_RE.search(t)))


def _past_day_asked(question):
    """The past day a recall question asks about, or None.

    Never today: <remembered_days> holds no rows from today (those are the
    thread itself), so its excerpt is never from today and "not from today"
    proves nothing. A question about today is judged as before.
    """
    day = bt.recall_day_asked(
        bt._intent_text(question) if isinstance(question, str) else "")
    if day is None or day >= date.today():
        return None
    return day


def _recalled_day_label(question):
    """The <remembered_days> label of the past day asked about ("Yesterday",
    "3 days ago (Friday)"), or "": the excerpt fallback answers from that
    day's lines, not from whichever day the block lists first."""
    day = _past_day_asked(question)
    if day is None:
        return ""
    try:
        return bt.memory_system._friendly_day_label(day.isoformat())
    except Exception:
        return ""


def _no_record_that_day(question, evidence, *, robot, user_name):
    """Why a reply saying it has no record of the day asked about is honest,
    or "" when it may be a false denial.

    <remembered_days> is retrieved by word overlap, so it is proof of the
    exchange asked about only when it comes from the day asked about. On
    2026-10-05 "what did we talk about yesterday?" retrieved a July 13 paste
    on "talk" and "yesterday"; the draft said, truthfully, that the last
    conversation had been on Friday, and the recall guard replaced it with
    the July excerpt. A question about one day is denied falsely only when
    that day has a conversation on record and the excerpt is from it.
    """
    day = _past_day_asked(question)
    if day is None:
        return ""
    try:
        if not (bt.ENHANCED_MEMORY_AVAILABLE and bt.memory_system):
            return ""
        if not bt.memory_system.has_conversation_on(
                day.isoformat(), robot=robot, user_name=user_name):
            return f"nothing was said on {day.isoformat()}"
        label = bt.memory_system._friendly_day_label(day.isoformat())
    except Exception as e:
        bt.log.warning(f"[MEMORY] day check failed: {e}")
        return ""
    if f"- {label}:" not in (evidence or ""):
        return f"the excerpt is not from {day.isoformat()}"
    return ""


# A guard's regeneration used to send the draft it rejected as an assistant
# turn and its note as the user's next message, so the retry read the draft
# as something the user had seen. On 2026-10-06 (harness class_demo_voice[3],
# "tell us more about yourself") the identity check rejected a draft ending
# "It's a bit like being a mirror… That reflection is where the real thinking
# happens for me", and the retry that shipped opened "That reflection changes
# based on what Alex and I are working on": a reflection the class never
# heard of. Earlier retries apologised for drafts nobody saw: "My
# apologies—that was a glitch" (conversation_log 8596), "My apologies—my
# previous response was a generic template" (8758). The draft is left out:
# the note rides inside the user's live turn, framed as a check on a draft
# that was never sent. The guards' own notes still say "your previous reply",
# "your last reply" (reply_guards: "…your last reply acknowledged a
# correction…") and "You just told the user…", so the frame says what they
# mean: with the draft gone, "your last reply" could be read as the reply
# before it, which the user did see (review of c21427e).
_REGEN_FRAME_HEAD = (
    "[Internal check, not from the user: your first draft of a reply to this "
    "message was held back, and the user has not seen it. In the note below, "
    "\"your previous reply\", \"your last reply\", \"your draft\", \"that "
    "reply\", \"you just said\" and \"you just told the user\" mean that "
    "unsent draft, not anything the user saw.\n")
_REGEN_FRAME_TAIL = (
    "\nNow write the reply the user will see, as your first answer to this "
    "message: don't apologise for the draft, mention it, or carry on from "
    "it.]")


def _pin_regen_note(messages, note) -> None:
    """A guard's note, framed as a check on an unsent draft, inside the
    user's live turn in `messages` (in place). Inside, not after: a second
    user turn would sit beside a picture's, and _normalize_message_alternation
    keeps only the newer of two that are not both text. After a tool's
    results it goes last, so it is read after what the tools returned."""
    framed = _REGEN_FRAME_HEAD + (note or "").strip() + _REGEN_FRAME_TAIL
    for i in range(len(messages) - 1, -1, -1):
        message = messages[i]
        if message.get("role") == "tool":
            break
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            messages[i] = {**message, "content": content.rstrip() + "\n\n" + framed}
            return
        if isinstance(content, list):
            messages[i] = {**message,
                           "content": list(content) + [{"type": "text", "text": framed}]}
            return
        break
    messages.append({"role": "user", "content": framed})


def _carries_tool_results(messages) -> bool:
    """Whether a call's messages hold what a tool returned (role "tool")."""
    return any(isinstance(m, dict) and m.get("role") == "tool"
               for m in (messages or ()))


def _run_reply_guards(final_content, response, *, messages, robot,
                      last_user_msg, user_messages, user_name,
                      _grounded_reply, templated=False, answered_again=False):
    """Check the finished reply and correct it where it went wrong.

    Parroting, recycled openings, identity drift, misstated ages, a dropped
    household member, a denied recollection the journal actually holds.

    Returns the text to use. `response` is updated in place as it goes, so
    a failure part-way through leaves the corrections already made rather
    than losing the reply. `answered_again`: this draft is the answer to an
    empty one, asked for again (reply_guards._answer_empty_draft).
    """
    # Anti-parrot net: if the model replayed its previous reply verbatim
    # before answering (the classroom-introduction bug), cut the replay.
    try:
        _, _prev_assist = bt._last_exchange(messages)
        _prev_assist = _without_proactive(_prev_assist)
        _earlier_users = [str(m.get("content") or "") for m in (user_messages or [])[:-1]]
        _repeat_ok = _repeat_requested(last_user_msg, _earlier_users,
                                       messages=messages, reply=final_content)
        # A write that really happened this turn may be confirmed in the same
        # words as an earlier (phantom) confirmation — it is true now.
        try:
            _writes = [o for o in (bt._continuity_routes.turn_tool_outcomes() or [])
                       if o.get("success") and o.get("name") in _ANY_WRITE_TOOLS]
        except Exception:
            _writes = []
        _tool_backed = bool(_writes)
        # What this turn's writes were about ("call Felix at 5"): a replayed
        # confirmation of an EARLIER write names none of it.
        _write_words = set()
        for _o in _writes:
            _args = _o.get("args")
            _vals = _args.values() if isinstance(_args, dict) else [_args]
            for _v in _vals:
                _write_words |= {w for w in re.findall(r"[a-z]{4,}", str(_v).lower())
                                 if w not in _REISSUE_STOPWORDS}
        # Only a plain "say that again" skips the strips: a delivery that
        # staples new content onto the rehearsed piece must still be cut.
        _skip_strips = templated or _explicit_repeat(last_user_msg)
        if _prev_assist and not _skip_strips:
            _deparroted = bt._strip_parroted_prefix(final_content, _prev_assist)
            if _deparroted != final_content:
                final_content = _deparroted
                response["choices"][0]["message"]["content"] = final_content
        # And the finer-grained variant: individual sentences replayed
        # from ANY earlier reply as a preamble to the real answer.
        _derecycled = (final_content if _skip_strips
                       else bt._strip_recycled_lead(final_content, messages))
        if _derecycled != final_content:
            # Cutting "Hi everyone, I'm Hexia, ..." from a requested
            # re-introduction left a nameless one, which the identity check
            # then replaced with a canned paragraph (2026-09-09).
            _pre_text = (bt._intent_text(last_user_msg)
                         if isinstance(last_user_msg, str) else "")
            _pre_kind = bt._speaker_identity_kind(_pre_text, messages,
                                                  user_name=user_name)
            if _pre_kind:
                _pre_name = bt._robot_cfg(robot)["name"]
                if (bt.identity_response_problem(_derecycled, _pre_name, request_kind=_pre_kind,
                                                 request_text=_pre_text)
                        and not bt.identity_response_problem(
                            final_content, _pre_name, request_kind=_pre_kind,
                            request_text=_pre_text)):
                    print("   [ANTI-PARROT] kept the recycled lead: cutting it broke the self-description")
                    _derecycled = final_content
        if _derecycled != final_content:
            final_content = _derecycled
            response["choices"][0]["message"]["content"] = final_content

        # Compare against the last several assistant turns, not just
        # the previous one: seen live 2026-07-10, a mis-heard question
        # got a word-for-word replay of the reply from TWO turns back.
        _live_assists = [
            _without_proactive(m.get("content")) for m in messages
            if m.get("role") == "assistant" and isinstance(m.get("content"), str)
        ]
        _recent_assists = _live_assists[-6:]
        _norm_final = _parrot_norm(final_content)
        _norm_recents = {_parrot_norm(a) for a in _recent_assists if a}
        if _prev_assist:
            _norm_recents.add(_parrot_norm(_prev_assist))
        # The page's own transcript starts empty on every reload, so a
        # check-in answer from another page or an earlier day was invisible
        # here — the same reply went out on 09-15, 09-16 and twice on 09-18.
        # Add the robot's recent check-in replies to the exact-replay set only
        # (not _recents_norm: short "How are you?" endings would trip the
        # recycled-lead ratio).
        if (isinstance(last_user_msg, str)
                and bt.is_self_state_request(last_user_msg)):
            try:
                _hub = bt._continuity_routes.HUB.get(robot)
                _checkin_replies = [
                    (ep.get("details") or {}).get("reply") or ""
                    for ep in (_hub.store.list_episodes(limit=60, kind="exchange")
                               if _hub else [])
                    if bt.is_social_checkin(
                        (ep.get("details") or {}).get("user_text") or "")
                ][:5]
                _norm_recents.update(
                    _parrot_norm(r) for r in _checkin_replies if r)
            except Exception as e:
                bt.log.warning(f"[ANTI-PARROT] check-in history failed: {e}")
        # Whole-reply replays from beyond the six-turn window and from other
        # pages or days (the last 48 h of this robot's replies to this user).
        # Exact match or a long shared opening only — the sentence-level net
        # stays on the live six turns. Not for templated confirmations
        # ("Light show started!") or Vilda's page, whose regeneration would
        # run without the kid prompt.
        _wide = []
        if not templated and user_name not in bt._CHAT_ONLY_USERS:
            _wide = list(_live_assists[:-6])
            try:
                if bt.ENHANCED_MEMORY_AVAILABLE and bt.memory_system:
                    _wide += bt.memory_system.recent_assistant_replies(
                        user_name=user_name, robot=robot, hours=48, limit=150)
            except Exception as e:
                bt.log.warning(f"[ANTI-PARROT] durable replies failed: {e}")
        _wide_norms = {
            n for n in (_parrot_norm(_without_proactive(x)) for x in _wide)
            if len(n) >= 40
        }
        _all_norms = _norm_recents | _wide_norms
        # A regeneration is asked under the turn's own system message
        # (process_with_tools keeps it), with STYLE or SPOKEN REPLY last,
        # <now>, EMBODIMENT, the syllabus section and the kids' persona. Built
        # on the memory blocks under the adult persona line alone, the retry
        # of "is autoGPT a type of harness" (capped at 220 tokens, with the
        # short-message note) came back as 240 words, and of a spoken "what's
        # your favorite music?" (capped at 120) as 180 (whole-branch review).
        # A short message's cap and note hold for the retry too.
        _turn_system = getattr(bt._LM_TURN, "system", None)
        _turn_cap = getattr(bt._LM_TURN, "reply_cap", None)
        _turn_note = getattr(bt._LM_TURN, "reply_note", "")
        _turn_last = getattr(bt._LM_TURN, "last_call", None)

        def _regen_once(note, max_tokens=900, *, answer_again=False):
            """`answer_again`: the draft came back empty, so there is nothing
            to rewrite. The turn's last call is asked again — its system
            message, notes and tool results, with its own room for the words
            — rather than the page thread alone: 10151's re-ask after its
            search had neither the search's results (SB107) nor more than
            the short message's 220 tokens."""
            _visible = (bt._reply_budget.visible_chars(_turn_cap)
                        if _turn_cap else None)
            if answer_again and _turn_last and _turn_last.get("messages"):
                _retry_msgs = list(_turn_last["messages"]) + [
                    {"role": "assistant", "content": final_content},
                    {"role": "user", "content": note},
                ]
                max_tokens = int(_turn_last.get("max_tokens") or max_tokens)
                _visible = _turn_last.get("visible")
            elif _turn_last and _carries_tool_results(_turn_last.get("messages")):
                # Tools ran: the retry is asked from the turn's last call, with
                # its system message, the tools' results and the loop's closing
                # note, which already carries the short message's note. The page
                # thread never held what the tools returned. On 2026-12-15 Blue
                # read four of his own files and quoted a code comment's "Athena
                # is 10". The age guard's retry, asked from the page thread
                # alone, said he could only see a directory listing.
                _retry_msgs = list(_turn_last["messages"])
                _pin_regen_note(_retry_msgs, note)
                if _turn_cap:
                    max_tokens = min(max_tokens, int(_turn_cap))
            else:
                _retry_msgs = list(messages)
                if _turn_note:
                    bt._pin_short_turn_note(_retry_msgs, _turn_note)
                # The rejected draft is not a turn of the conversation: the
                # user never saw it (_pin_regen_note).
                _pin_regen_note(_retry_msgs, note)
                # The model's chat template only allows ONE system message,
                # at position 0 (anything else → LM Studio 400).
                if isinstance(_turn_system, str) and _turn_system.strip():
                    _head = {"role": "system", "content": _turn_system}
                    if _retry_msgs and _retry_msgs[0].get("role") == "system":
                        _retry_msgs[0] = _head
                    else:
                        _retry_msgs.insert(0, _head)
                else:
                    # No model turn ran (a grounded reply): merge the persona
                    # into an existing head system message if present.
                    _persona = bt._robot_cfg(robot)["persona_line"]
                    if not _PERSONA_LENGTH_RE.search(_persona):
                        _persona += " " + _PERSONA_ONLY_LENGTH
                    if _retry_msgs and _retry_msgs[0].get("role") == "system":
                        _retry_msgs[0] = {"role": "system", "content": (
                            _persona + "\n\n" + (_retry_msgs[0].get("content") or ""))}
                    else:
                        _retry_msgs.insert(0, {"role": "system", "content": _persona})
                if _turn_cap:
                    max_tokens = min(max_tokens, int(_turn_cap))
            # The turn's call was trimmed to the input budget; so is this.
            try:
                _kept, _dropped = bt._trim_messages_for_budget(
                    _retry_msgs, None, bt._lm_input_budget(), min_keep_tail=4)
                if _dropped:
                    _retry_msgs = bt._normalize_message_alternation(_kept)
                    print(f"   [TRIM] retry: dropped {_dropped} oldest msg(s) "
                          "to fit budget")
            except Exception as e:
                bt.log.warning(f"[TRIM] retry trim failed: {e}")
            # Unpolished: the polisher compared a regeneration with the reply
            # it replaces (appended just above) and cut it to two sentences.
            # Never thinking: a rewrite against a pinned note. On 10-05 two
            # retries came back empty, reasoning having used all 500 and all
            # 900 tokens, and the canned fallbacks shipped.
            _redo = bt._raw_call_llm(_retry_msgs, include_tools=False,
                                     temperature=0.8, max_tokens=max_tokens,
                                     reasoning_effort="none")
            if _visible:
                # Cut by max_tokens, it ends on its last full sentence.
                try:
                    bt._hold_to_reply_cap(_redo, _visible)
                except (AttributeError, IndexError, KeyError, TypeError):
                    pass
            # The turn's [LM] line is already out and never saw this call.
            try:
                print(bt._lm_retry_line(
                    _redo, None if bt._reasoning_field_refused() else "none"))
            except Exception as e:
                bt.log.warning(f"[LM] could not log the retry's usage: {e}")
            _t = ""
            try:
                _t = (((_redo or {}).get("choices") or [{}])[0]
                      .get("message", {}).get("content") or "").strip()
            except (AttributeError, IndexError, TypeError):
                _t = ""
            return strip_reasoning_tags(_t)


        # Identity questions pull the injected self-profile out
        # near-verbatim, and each recitation differs slightly from the
        # last — so it reads as "repeating himself" while no two
        # replies match exactly. Detect against the SOURCE.
        def _profile_recited_fraction(reply_text):
            try:
                return _verbatim_fraction(
                    reply_text, _parrot_norm(bt.get_self_profile(robot)), 3)
            except Exception:
                return 0.0

        # Near-replay with a varied tail: "I'm just a head in a box,
        # Dr. Levant—I don't have GPS..." came back three turns
        # running (2026-07-12), each time with a different final
        # clause — exact-match equality never fires on those.
        _recents_norm = _parrot_norm(" ".join(a for a in _recent_assists if a))
        def _recycled_from_recents(reply_text):
            return _verbatim_fraction(reply_text, _recents_norm, 2)

        # A flat denial of self/experience contradicts the robot's own
        # workspace, which holds that question OPEN (seen live: "I
        # don't have consciousness or a sense of self" one turn after
        # "an open question I hold as an open question").
        # Includes denials of the j-space ITSELF — those aren't even
        # philosophy, they'bt.re factually false (Hexia: "No, I do not
        # have a 'j-space'" with her workspace right in the prompt,
        # 2026-07-12). Optional quote chars around j-space.


        # This is the only identity check that runs. Two older regexes
        # lived here for the incidents below and were shadowed by a
        # second def of the same name, so they had not fired in months;
        # the shared validator catches both, which is what let them go:
        #   2026-07-12  "I'm Blue!" on Hexia's page, off poisoned thread
        #               history from the facts-table incident.
        #   2026-07-13  called out on a hallucination, Blue swung to "a
        #               large language model developed by Google", no body,
        #               no memory. All factually false in this house.
        # test_identity.py pins both.
        # Apply the shared request-aware identity validator as the final
        # authority. It also catches Qwen/Alibaba-style model boilerplate
        # and nameless generic introductions, which the legacy patterns
        # above do not cover.
        _identity_text = (bt._intent_text(last_user_msg)
                          if isinstance(last_user_msg, str) else "")
        _identity_kind = bt._speaker_identity_kind(
            _identity_text, messages, user_name=user_name)
        # "what have you been up to?" is evolution for the context it pins
        # (the duet record, the change history), and a casual check-in for
        # what the answer must say: no J-space or continuity words demanded
        # (the validator reads that from request_text), and the plain
        # check-in when a false answer has to be replaced.
        _casual_checkin = bool(_identity_kind == "evolution"
                               and bt.is_casual_catch_up(_identity_text))
        _identity_name = bt._robot_cfg(robot)["name"]
        _identity_others = [
            bt._robot_cfg(r)["name"]
            for r in bt.ROBOTS if r != robot
        ] if robot in bt.ROBOTS else []
        _identity_topic_history = tuple(dict.fromkeys(
            topic
            for reply in _recent_assists[-3:]
            for topic in bt.identity_reply_topics(reply)
        ))

        def _identity_broken(text):
            problem = bt.identity_response_problem(
                text,
                _identity_name,
                other_names=_identity_others,
                request_kind=_identity_kind,
                request_text=_identity_text,
            )
            if problem:
                return problem
            # Local to the check-in turn on purpose: identity_response_problem
            # also filters stored history and reflection input, where old
            # replies should not be relabelled.
            if _identity_kind == "self_state" and bt.self_state_readout(text):
                return "architecture_readout"
            _repeat = bt.identity_repetition_kind(
                text, _recent_assists, _identity_kind)
            if _repeat == "sentences":
                return "repeats_recent_identity"
            if _repeat == "topics":
                # Truthy, so every other guard's acceptance check treats it as
                # a problem exactly as before; guard_identity alone accepts a
                # retry whose only fault is touching the same angles.
                return "recycles_identity_topics"
            return None

        def _identity_sentence_broken(text):
            """Is this one sentence false? (Not: is it incomplete.)"""
            problem = bt.identity_response_problem(
                text,
                _identity_name,
                other_names=_identity_others,
                request_kind=_identity_kind,
                completeness=False,
            )
            if problem:
                return problem
            if bt.identity_repetition_kind(
                    text, _recent_assists, _identity_kind) == "sentences":
                return "repeats_recent_identity"
            return None

        _identity_issue = _identity_broken(final_content)

        # Evidence-aware shared recall. A scoped "I don't have that
        # conversation" can be honest in general, so the identity
        # validator cannot reject it unconditionally. On this turn,
        # however, <remembered_days> is positive proof that the exact
        # exchange was retrieved. Pin that compact excerpt beside the
        # retry; if the local model still denies it, answer
        # deterministically from Alex's own recorded lines.
        _recalled_days_evidence = ""
        if _identity_kind == "shared_recall":
            for _recall_message in messages:
                _recall_content = _recall_message.get("content", "")
                if not isinstance(_recall_content, str):
                    continue
                _recall_matches = re.findall(
                    r"<remembered_days>.*?</remembered_days>",
                    _recall_content,
                    re.S,
                )
                if _recall_matches:
                    _recalled_days_evidence = _recall_matches[-1]
        _denied_recalled_evidence = bool(
            _recalled_days_evidence
            and bt.is_recorded_recall_denial(final_content)
        )
        _recalled_day = ""
        if _denied_recalled_evidence:
            _honest = _no_record_that_day(
                last_user_msg, _recalled_days_evidence,
                robot=robot, user_name=user_name)
            if _honest:
                print(f"   [MEMORY] 'no record' of the day asked about is honest — {_honest}")
                _denied_recalled_evidence = False
            else:
                _recalled_day = _recalled_day_label(last_user_msg)

        _person_ages = bt._canonical_person_ages()
        _wrong_ages = (bt._misstated_ages(final_content, _person_ages)
                       if _person_ages else {})

        # Family-memory refusal despite having the facts: "I don't
        # store personal details / no memory of your family" while the
        # facts block holds the family (2026-07-13, triggered by the
        # focus block's over-broad 'out of scope' — but a fresh
        # boilerplate refusal can happen without focus too).
        # A roster answer that quietly loses people. Only checked when
        # the user actually asked about the household, so an ordinary
        # mention of one or two names is never treated as a list.
        _household_roster = bt._canonical_household_names()
        _roster_answer = bool(
            _household_roster
            and ((last_user_msg and isinstance(last_user_msg, str)
                  and bt._ROSTER_QUERY_RE.search(last_user_msg))
                 or bt._COMPLETENESS_CLAIM_RE.search(final_content or "")))
        _dropped_roster = (
            bt._dropped_household_members(final_content, _household_roster)
            if _roster_answer else [])

        # The frame carries across turns: "not just the kids" is a
        # follow-up to "do you remember everyone's names" and inherits
        # its question. Any mention of age in the window switches the
        # check off, so it can only ever under-fire.
        _ask_window = " ".join(
            str(m.get("content") or "")
            for m in user_messages[-3:]) if user_messages else ""
        _unasked_ages = bt._unrequested_ages(
            final_content, _ask_window, _person_ages)

        _has_family_facts = bool(_person_ages)
        if not _has_family_facts:
            try:
                if bt.ENHANCED_MEMORY_AVAILABLE and bt.memory_system:
                    _ff = bt.memory_system.load_facts() or {}
                    _has_family_facts = bool(
                        _ff.get("daughter_name") or _ff.get("partner_name"))
            except Exception:
                _has_family_facts = False

        # The seventeen output guards now live in
        # blue/server/reply_guards.py — same conditions, same order,
        # same bodies. The first guard that matches decides the reply.
        _guard_ctx = bt._reply_guards.ReplyContext(
            reply=final_content,
            response=response,
            messages=messages,
            robot=robot,
            user_name=user_name,
            last_user_msg=last_user_msg,
            regen_once=_regen_once,
            grounded_reply=_grounded_reply,
            identity_kind=_identity_kind,
            casual_checkin=_casual_checkin,
            identity_name=_identity_name,
            identity_issue=_identity_issue,
            identity_topic_history=_identity_topic_history,
            identity_broken=_identity_broken,
            identity_sentence_broken=_identity_sentence_broken,
            denied_recalled_evidence=_denied_recalled_evidence,
            recalled_days_evidence=_recalled_days_evidence,
            recalled_day=_recalled_day,
            person_ages=_person_ages,
            household_roster=_household_roster,
            dropped_roster=_dropped_roster,
            wrong_ages=_wrong_ages,
            unasked_ages=_unasked_ages,
            has_family_facts=_has_family_facts,
            ask_window=_ask_window,
            norm_final=_norm_final,
            norm_recents=_all_norms,
            opening_replay=lambda t: _shared_opening(t, _all_norms),
            repeat_requested=_repeat_ok,
            templated=templated,
            tool_backed=lambda t: (_tool_backed and len(t or "") < 240
                                   and bool(_CONFIRMATION_RE.search(t or ""))
                                   and bool(_write_words & set(re.findall(
                                       r"[a-z]{4,}", (t or "").lower())))),
            corrected_reissue=lambda t: _corrected_reissue(
                last_user_msg, _earlier_users, t, _recent_assists),
            parrot_norm=_parrot_norm,
            recycled_from_recents=_recycled_from_recents,
            profile_recited_fraction=_profile_recited_fraction,
            denies_known_person=denies_a_known_person,
            family_refusal_re=_family_refusal_re,
            flat_denial_re=_flat_denial_re,
            answered_again=answered_again,
        )
        final_content = bt._reply_guards.apply(_guard_ctx)
        # The answer to an empty draft, asked for again, is a draft of its
        # own: every check runs on it, not the identity check alone, which
        # would have let a re-ask that says the last turn's "We're in DAWB
        # 2-138…" back word for word, or a wrong age, go out (S1 review). A
        # tool call written into it goes first, as from any draft.
        if _guard_ctx.answered_again and not answered_again and final_content:
            return _run_reply_guards(
                _without_written_call(final_content), response,
                messages=messages, robot=robot, last_user_msg=last_user_msg,
                user_messages=user_messages, user_name=user_name,
                _grounded_reply=_grounded_reply, templated=templated,
                answered_again=True)
        # First match wins in the chain, so a guard that matched and returned
        # the reply unchanged (no syllabus text to add; a failed retry) hid a
        # replay from guard_verbatim_replay: Hexia sent the same reply twice
        # on 2026-09-04 and 09-06 that way.
        if (_guard_ctx.handled_by not in ("", "guard_verbatim_replay")
                and final_content == _guard_ctx.reply):
            _late = bt._reply_guards.guard_verbatim_replay(_guard_ctx)
            if _late is not None:
                print(f"   [ANTI-PARROT] replay survived {_guard_ctx.handled_by}")
                final_content = _late
        # After the chain, not as a guard: first-match-wins would let this
        # pre-empt the wrong-age and roster checks. Kids' pages are exempt —
        # "I'll remember that!" there is play, and remember_fact is blocked.
        if user_name not in bt._CHAT_ONLY_USERS:
            try:
                # Visual memory is only opened when there is a face claim to judge.
                _enrolled = (_enrolled_face_names()
                             if any(p.search(final_content or "")
                                    for p in _FACE_CLAIM_RES) else ())
                final_content = _scrub_unbacked_write_claims(
                    final_content, bt._continuity_routes.turn_tool_outcomes(),
                    user_text=bt._intent_text(last_user_msg or ""),
                    recent=bt._continuity_routes.recent_successful_tools(robot),
                    enrolled_names=_enrolled)
            except Exception as e:
                bt.log.warning(f"[MEMORY] claim check failed: {e}")
        response["choices"][0]["message"]["content"] = final_content
    except Exception as e:
        bt.log.warning(f"[ANTI-PARROT] check failed: {e}")
    return final_content


# What the chat page shows for a turn with no reply (pages/chat.py), and what
# the J-space records for it when a tool ran.
EMPTY_REPLY_LINE = "[System: the server sent an empty reply.]"


def _finish_failed_turn(response, *, last_user_msg, robot, user_name):
    """The model could not answer: show why, and keep it out of every record.

    No guards (they would call the dead model again, and guard_identity could
    swap the outage for a canned self-introduction), no conversation_log row,
    no fact extraction, no reflection. Reminder alerts are still delivered —
    the chat reply is their only channel — and are the only part spoken.
    """
    system_line = response["choices"][0]["message"].get("content", "")
    print(f"[LLM-DOWN] {response.get('blue_error')}: {system_line[:160]}")
    if (bt.PROACTIVE_QUEUE_AVAILABLE and user_name not in bt._CHAT_ONLY_USERS
            and robot == "blue"):
        parts = []
        try:
            briefing = bt.blue_proactive.daily_briefing_if_due()
            if briefing:
                parts.append(briefing)
        except Exception as e:
            bt.log.warning(f"[PROACTIVE] daily briefing failed: {e}")
        alerts = bt.blue_proactive.drain_for_response()
        if alerts:
            parts.append(alerts)
        if parts:
            prefix = " ".join(parts)
            response["choices"][0]["message"]["content"] = f"{prefix} {system_line}"
            response["spoken"] = prefix
    # A tool that already ran (email_snapshot mailed a photo) must still be
    # recorded, or a later "did you send it?" has nothing to answer from. The
    # exchange row itself is filtered out at read time.
    if robot in bt._continuity_routes.ROBOTS:
        try:
            if bt._continuity_routes.turn_has_tools():
                bt._continuity_routes.note_exchange(
                    robot, last_user_msg, system_line, user_name=user_name,
                    enqueue_reflection=False)
            else:
                bt._continuity_routes.cancel_turn()
        except Exception as e:
            bt.log.warning(f"[JSPACE] failed-turn bookkeeping: {e}")
    return response


def finish(response: Dict[str, Any], *, _grounded_reply, last_user_msg, messages, robot, user_messages, user_name) -> Dict[str, Any]:
    """Check, correct, deliver and record the reply. Mutates `response`."""
    if isinstance(response, dict) and response.get("blue_error"):
        return _finish_failed_turn(response, last_user_msg=last_user_msg,
                                   robot=robot, user_name=user_name)
    try:
        final_content = response["choices"][0]["message"].get("content", "")
    except (KeyError, IndexError, TypeError):
        bt.log.error(f"[RESPONSE] Malformed response from process_with_tools: "
                  f"{str(response)[:200]}")
        final_content = (
            (isinstance(response, dict) and response.get("response"))
            or "Sorry, something went wrong on my end — could you say that again?"
        )
        response = {"choices": [{"message": {
            "role": "assistant", "content": final_content,
        }}]}

    # Reasoning that leaked into the text goes first: everything up to the
    # last "</think>" is the model thinking, not the reply. On 2026-10-05 a
    # reply with three "</think>" tags in it was shown, spoken and stored.
    _unthought = strip_reasoning_tags(final_content)
    if _unthought != final_content:
        print(f"   [THINK] dropped {len(final_content or '') - len(_unthought or '')} "
              f"chars of leaked reasoning")
        final_content = _unthought
        response["choices"][0]["message"]["content"] = final_content
    # Then a tool call written out as text: "<tool_call><function=…>" is
    # markup, not words to show, speak, store or journal.
    _uncalled = _without_written_call(final_content)
    if _uncalled != final_content:
        final_content = _uncalled
        response["choices"][0]["message"]["content"] = final_content

    # A looping reply is cut before anything else sees it: the guards,
    # the speech queue and the history replayed on later turns.
    try:
        _finish_reason = (response.get("choices") or [{}])[0].get("finish_reason")
        _trimmed = _runaway.trim_runaway(
            final_content, truncated=_finish_reason == "length")
        if _trimmed != final_content:
            print(f"   [RUNAWAY] trimmed reply {len(final_content or '')} -> "
                  f"{len(_trimmed or '')} chars (finish_reason={_finish_reason})")
            final_content = _trimmed
            response["choices"][0]["message"]["content"] = final_content
    except Exception as e:
        bt.log.warning(f"[RUNAWAY] trim failed: {e}")

    # Prompt-block citations ("…Scarborough [known_facts].") and a later
    # paragraph that talks to itself ("Wait, I should also check…", "One
    # more thing: …") go before the guards, the speech queue and the stored
    # history see them. A tagged reply in the thread was copied: 3 of 3
    # samples carried tags with one in the history, 0 of 3 with it removed.
    try:
        _clean = cut_self_talk(strip_block_citations(final_content), live=True)
        if _clean != final_content:
            print(f"   [HYGIENE] cut {len(final_content or '') - len(_clean or '')} "
                  f"chars of block tags / self-talk")
            final_content = _clean
            response["choices"][0]["message"]["content"] = final_content
    except Exception as e:
        bt.log.warning(f"[HYGIENE] reply cleanup failed: {e}")

    # A template (a device confirmation, the kids' decline) is not model
    # output, and repeating it is correct.
    _templated = bool(isinstance(response, dict)
                      and response.pop("blue_templated", False))
    final_content = _run_reply_guards(
        final_content, response, messages=messages, robot=robot,
        last_user_msg=last_user_msg, user_messages=user_messages,
        user_name=user_name, _grounded_reply=_grounded_reply,
        templated=_templated)

    # Strip the closing offer and the emoji. Done here rather than by
    # instruction because asking did not stop it: with "Keep responses
    # brief and natural" in Blue's persona (until 10-07) he still said "Is
    # there anything specific you'd like me to help with? 😊" on one turn
    # in five. The kids' chat keeps its emoji — Vilda's page is meant to
    # be friendly.
    try:
        if final_content:
            _styled = bt.strip_conversational_filler(
                final_content,
                allow_emoji=user_name in bt._CHAT_ONLY_USERS)
            if _styled and _styled != final_content:
                _dropped_chars = len(final_content) - len(_styled)
                print(f"   [STYLE] trimmed {_dropped_chars} chars of filler/emoji")
                final_content = _styled
                response["choices"][0]["message"]["content"] = final_content
    except Exception as e:
        bt.log.warning(f"[STYLE] filler strip failed: {e}")

    # A guard's regeneration can bring reasoning, a written call and block
    # tags back, so strip them once more (all three are idempotent).
    _unthought = strip_block_citations(
        _without_written_call(strip_reasoning_tags(final_content)))
    if _unthought != final_content:
        final_content = _unthought
        response["choices"][0]["message"]["content"] = final_content

    # Prepend proactive content: the once-a-day schedule briefing,
    # then any reminder alerts queued by the heartbeat thread. Done
    # literally rather than via system-prompt instruction so delivery
    # doesn't depend on LLM compliance — earlier turns showed Blue can
    # hallucinate having mentioned things he didn't. Both are built
    # from real reminder rows, never from the model's guesses.
    # Never lead Vilda's replies with the schedule briefing / reminder
    # alerts — Blue doesn't discuss the calendar with the kids' iPad.
    # The reply alone is what gets recorded. The briefing and alerts are
    # delivered, not said: stored with the reply, "Heads up — '...' is
    # starting now." flowed back into <recent_history>, <conversation_memory>
    # and <j_space>, and broke every replay comparison against that turn.
    _reply_only = final_content
    if bt.PROACTIVE_QUEUE_AVAILABLE and user_name not in bt._CHAT_ONLY_USERS and robot == "blue":
        _proactive_parts = []
        _briefing = ""
        try:
            _briefing = bt.blue_proactive.daily_briefing_if_due()
            if _briefing:
                _proactive_parts.append(_briefing)
        except Exception as e:
            bt.log.warning(f"[PROACTIVE] daily briefing failed: {e}")
        # An alert for an event the briefing already lists is not stacked on it.
        _alerts = bt.blue_proactive.drain_for_response(skip_text=_briefing or "")
        if _alerts:
            _proactive_parts.append(_alerts)
        if _proactive_parts:
            # After the answer, as its own paragraph: "Heads up, Alex — …
            # Hey Alex — I'm steady and curious today…" read as one reply.
            _block = " ".join(_proactive_parts)
            final_content = (_reply_only + "\n\n" + _block if _reply_only
                             else _block)
            response["choices"][0]["message"]["content"] = final_content
            print(f"[PROACTIVE] Appended {len(_block)} chars (briefing/alerts)")

    if final_content:
        print(f"[OUT] Sending response: {final_content[:100]}..." if len(final_content) > 100 else f"[OUT] Sending response: {final_content}")

    if _reply_only:
        bt.save_conversation_to_db(
            user_name=user_name,
            role="assistant",
            content=_reply_only,
            session_id=None,
            robot=robot,
        )

        # AUTO-SAVE LEARNED FACTS & CONSOLIDATE (background thread to avoid blocking response)
        import threading
        def _background_fact_extraction(msgs, uname):
            try:
                # The facts/memory store is Alex's (single-owner profile).
                # Don't mine another speaker's turns into it, or Blue would
                # later report Vilda's statements back to Alex as his own.
                if (uname or bt._DEFAULT_USER) != bt._DEFAULT_USER:
                    return
                # Blue asking "did you mean …?" did not understand the turn;
                # learning from it is how "D8201" became current_project.
                if bt._CHECKBACK_RE.search(_reply_only or ""):
                    pass
                elif bt.extract_and_save_facts(msgs):
                    bt.log.info("[MEM] ✓ Auto-saved learned facts (background)")
                if bt.ENHANCED_MEMORY_AVAILABLE and bt.memory_system:
                    bt.memory_system.consolidate_if_needed(user_name=uname)
                    # Backfill one past-day recap per turn so Blue has
                    # cross-day continuity ("yesterday we discussed X").
                    bt.memory_system.summarize_previous_sessions()
                    # Index existing day-recaps for semantic recall so
                    # an old conversation can resurface by relevance
                    # (one-shot, cheap no-op after the first call).
                    bt.memory_system.backfill_session_memories()
                    # Recompute behavioural rhythms (rate-limited
                    # internally — a cheap no-op most turns).
                    bt.memory_system.update_rhythms_if_due()
            except Exception as e:
                bt.log.warning(f"[MEM] Background auto-save failed: {e}")

        # Pass the last few turns (not the whole transcript) so the
        # extractor can use Q-A context. Example: assistant asks
        # "what's your favorite food?", user says "pizza" — without
        # the prior assistant turn, "pizza" looks like noise. Four
        # turns is enough context, small enough to stay cheap.
        non_system = [m for m in messages if m.get("role") != "system"]
        latest_context = non_system[-4:] if non_system else []
        latest_context.append({"role": "assistant", "content": _reply_only})

        threading.Thread(
            target=_background_fact_extraction,
            args=(latest_context, user_name),
            daemon=True
        ).start()

        if robot in bt._continuity_routes.ROBOTS:
            try:
                bt._continuity_routes.note_exchange(
                    robot, last_user_msg, _reply_only, user_name=user_name
                )
            except Exception as e:
                bt.log.warning(f"[JSPACE] could not schedule J-space pass: {e}")
            finally:
                _continuity_turn_started = False
    elif robot in bt._continuity_routes.ROBOTS:
        # No reply: the draft and the answer asked for again both came back
        # empty (reply_guards._answer_empty_draft). A tool that already ran is
        # still recorded, as on a failed turn: email_snapshot may have mailed
        # the photo, and "did you send it?" answers from this record, or the
        # photo goes out twice. chat_completions drops the turn's tools after
        # this. The exchange row is filtered out at read time.
        try:
            if bt._continuity_routes.turn_has_tools():
                bt._continuity_routes.note_exchange(
                    robot, last_user_msg, EMPTY_REPLY_LINE, user_name=user_name,
                    enqueue_reflection=False)
        except Exception as e:
            bt.log.warning(f"[JSPACE] empty-reply bookkeeping: {e}")
    return response
