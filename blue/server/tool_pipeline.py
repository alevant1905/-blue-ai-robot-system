"""The tool half of a chat turn: deciding, running, and wording a tool call.

Three pieces lifted out of process_with_tools, which was 1,320 lines:

  template_response  formats a handful of tool results directly, skipping a
                     model round trip when the result speaks for itself.
  direct_execute     the fast path — when the selector is confident, the tool
                     runs BEFORE the model is called at all, and the model is
                     asked once to put the result into words.
  run_tool_loop      the slower path — offer the tools, let the model ask,
                     run what it asks for, then make it answer from the
                     results with tools switched off.

Both entry points return a finished response dict, or None to mean "not my
turn, carry on" — matching the fall-through the inlined blocks had. Whatever
they return then passes settle_written_call, so a tool call the model wrote
out as text is run (a lookup) or answered again, never shown.

This is the code that acts on a real house. A mistake here is not a clumsy
sentence, it is a photograph taken or an email sent that nobody asked for, or
a claim that one was. The bodies were moved verbatim and checked line by line
against the originals.
"""

from __future__ import annotations

from blue.logs import swallowed as _swallowed
import re
import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import bluetools as bt
from blue_relative_days import (ReminderPick, clock, names_reminder_time,
                                reminder_pick, reminder_when)
from blue_reply_text import (has_tool_markup, reads_as_deliberation,
                             strip_reasoning_tags, strip_tool_markup,
                             written_tool_calls)
from blue.server.thinking import THINK_OFF


def _missing_required_args(tool_name: str, tool_args: Dict[str, Any]) -> List[str]:
    """Required schema parameters that `tool_args` has no usable value for.

    Used to refuse a forced execution that would act on nothing. Unknown
    tools report nothing missing — this guards a known bad shape, it is not
    a validator."""
    for spec in bt.TOOLS:
        fn = spec.get("function", {}) if isinstance(spec, dict) else {}
        if fn.get("name") != tool_name:
            continue
        required = (fn.get("parameters") or {}).get("required") or []
        args = tool_args or {}

        def unusable(name: str) -> bool:
            if name not in args:
                return True
            value = args[name]
            # 0 and False are real values; "" and None are not.
            return value is None or (isinstance(value, str) and not value.strip())

        return [name for name in required if unusable(name)]
    return []


def template_response(tool_name, tool_args, tool_result):
    """Build a quick natural response from tool result without LLM."""
    try:
        data = json.loads(tool_result) if isinstance(tool_result, str) else tool_result
    except (json.JSONDecodeError, TypeError):
        data = {}

    success = data.get('success', True) if isinstance(data, dict) else True

    if not success:
        error = data.get('error', 'Something went wrong') if isinstance(data, dict) else tool_result
        return f"Sorry, that didn't work: {error}"

    if tool_name == 'control_music':
        action = tool_args.get('action', '')
        action_words = {
            'pause': 'Paused the music.',
            'resume': 'Resumed playback.',
            'next': 'Skipping to next track.',
            'previous': 'Going back to previous track.',
            'volume_up': 'Turned the volume up.',
            'volume_down': 'Turned the volume down.',
            'mute': 'Muted.',
        }
        return action_words.get(action, f"Done — {action}.")

    if tool_name == 'play_music':
        query = tool_args.get('query', 'music')
        msg = data.get('message', '') if isinstance(data, dict) else ''
        if msg:
            return msg
        return f"Playing {query} for you."

    if tool_name == 'control_lights':
        action = tool_args.get('action', '')
        mood = tool_args.get('mood', '')
        color = tool_args.get('color', '')
        if mood:
            return f"Set the lights to {mood} mood."
        if color:
            return f"Changed the lights to {color}."
        if action == 'on':
            return "Lights are on."
        if action == 'off':
            return "Lights are off."
        msg = data.get('message', '') if isinstance(data, dict) else ''
        return msg or "Lights updated."

    if tool_name == 'get_local_time':
        if isinstance(data, dict):
            time_str = data.get('time', data.get('local_time', ''))
            date_str = data.get('date', '')
            action = tool_args.get('action', 'get_time')
            if action == 'get_date' and date_str:
                return f"Today is {date_str}."
            elif action == 'get_date_time' and date_str and time_str:
                return f"It's {time_str} on {date_str}."
            elif time_str:
                return f"It's {time_str}."
        return f"The time is {tool_result}." if tool_result else "Here's the time."

    if tool_name == 'set_timer':
        msg = data.get('message', '') if isinstance(data, dict) else ''
        return msg or "Timer set."

    if tool_name == 'music_visualizer':
        return "Light show started! The lights are syncing with the music."

    # Fallback
    return None


# How a reply credits what it took from the library, by what the reply is.
# The note said "Put [filename] right after each claim taken from this text"
# on every read, so casual answers came back as documents: "Lineages of AI…
# The reading is Wooldridge, … "The Golden Age" [DH201_AL_2026F.docx]."
# (10118), "…the epistemology of connectionism [DH201_AL_2026F.docx]."
# (10129), and a reading report presented to the class carried 140-character
# PDF names in brackets (10098). A report or document keeps a short label per
# section; conversation says where something comes from in words; what is
# heard, or presented to a room, has no brackets at all. Only what the text
# says is credited (b5079b2: Alex's own office number came back with a
# syllabus citation).
_SOURCE_IN_WORDS = (
    "If the user asked for a report or a document, give each section's "
    "source one short label. Otherwise this is conversation: say in words "
    "where something comes from when it matters (the syllabus says…), with "
    "no brackets or filenames.")
_SOURCE_HEARD = (
    "This reply will be heard or presented to a room: no brackets, filenames "
    "or source labels at all; if a source matters, name it in words.")
_SOURCE_ONLY_TEXT = (
    " Credit only what this text says, never something the user just told "
    "you, the calendar, or yourself.")
# Presenting is speaking: "present your reading report as if you were a
# student in the class" (10079) names no class in the room.
_PRESENTS_RE = re.compile(
    r"\bpresent(?:ing)?\s+(?:it|this|that|them|your|my|our|the|a|an|his|her)\b"
    r"|\b(?:read|say)\s+(?:(?:it|this|that|them)\s+)?(?:aloud|out\s+loud)\b",
    re.I)
# Only when Blue is the one asked to present: "you" before the verb in its
# sentence ("i want you to present…", "pretend you are a student in the
# class and present…", 10081), or the verb opening its clause as an
# imperative does ("present your reading report to the class", 10097). "i
# will present the paper at the conference, write me a report on it with
# sources" is a written report for Alex.
_ASKED_OF_YOU_RE = re.compile(r"\b(?:you|u)\b", re.I)
# ...with nobody else between that "you" and the verb: "can you write me a
# reading report on castelle so i can present it in dh399" and "i want you to
# write a report with sources so i can present the findings to the dean" ask
# for a written report that Alex presents (whole-branch review).
_SOMEONE_ELSE_PRESENTS_RE = re.compile(
    r"\b(?:i|we|they|he|she|students)\b|\bhelp\s+(?:me|us)\b", re.I)
_OPENS_ITS_CLAUSE_RE = re.compile(
    r"(?:^|[,;:])\s*(?:(?:please|pls|now|then|so|ok(?:ay)?|and|also|just"
    r"|go\s+ahead\s+and)\s+)*$", re.I)


def _blue_presents(text: str) -> bool:
    """The user's words ask Blue to present, or to read something aloud."""
    for m in _PRESENTS_RE.finditer(text):
        sentence = re.split(r"[.!?\n]", text[:m.start()])[-1]
        yous = list(_ASKED_OF_YOU_RE.finditer(sentence))
        if yous and not _SOMEONE_ELSE_PRESENTS_RE.search(
                sentence[yous[-1].end():]):
            return True
        if _OPENS_ITS_CLAUSE_RE.search(sentence):
            return True
    return False


def source_credit_note(last_user_message, conversation_messages, *,
                       spoken=False) -> str:
    """How the answer to a library read credits its source: heard (a spoken
    turn, a class in the room, a presentation) or written (a short label
    per section for a report, words in conversation).

    Presenting is read from the user's own words: every syllabus he attaches
    or pastes says students "start off the discussion of each text by
    presenting a Reading Report", and that made a typed "write a reading
    report on the castelle chapter for dh399" a reply to a room. A message
    with an image is a list of parts."""
    words = bt._user_message_text({"content": last_user_message})
    heard = (spoken or _blue_presents(words)
             or bt._told_in_class(conversation_messages))
    return (_SOURCE_HEARD if heard else _SOURCE_IN_WORDS) + _SOURCE_ONLY_TEXT


def direct_execute(_DIRECT_EXEC_TOOLS, conversation_messages, improved_force_tool,
                   improved_tool_args, last_user_message, robot, *, thinking=None,
                   spoken=False):
    """The fast path. Returns (response, pending_force_tool).

    `thinking` is the turn's decision for bt.call_lm_studio. The two
    retries below (an answer that denied a read or dodged the results) are
    guard retries and never think; with no decision they send nothing.

    `spoken` means the reply will be read aloud (source_credit_note).

    `response` is a finished turn, or None to fall through to the loop.
    `pending_force_tool` is the one piece of state that crosses over: when the
    model claims an action it never called, this path queues the tool for the
    loop to force rather than answering here ("Fall through to the iteration
    loop; do NOT return", below). It was an ordinary local shared between two
    blocks of one function; it is now an explicit hand-off.
    """
    pending_force_tool = None
    # Inverted to a guard clause: the whole function exists for this one
    # condition, so the body reads better unnested.
    if not (improved_force_tool and improved_force_tool in _DIRECT_EXEC_TOOLS
                and improved_tool_args is not None and isinstance(improved_tool_args, dict)):
        return None, pending_force_tool

    print(f"\n[FAST-EXEC] Direct tool execution: {improved_force_tool} with {improved_tool_args}")
    tool_result = bt.execute_tool(improved_force_tool, improved_tool_args)
    print(f"   [OK] {improved_force_tool} completed")
    document_read_succeeded = (
        improved_force_tool == "search_documents"
        and bt._document_search_succeeded(tool_result)
    )
    document_self_reflection = bool(
        document_read_succeeded
        and bt.identity_request_kind(last_user_message) == "selfhood"
        and re.search(r"\b(?:reflect|relation)\w*\b", last_user_message, re.I)
    )
    self_reflection_grounding = ""
    if document_self_reflection:
        self_reflection_grounding = (
            " For this self-reflection, keep both sides grounded: you are "
            "Blue, Alex's physical Ohbot robot companion, built by Alex and "
            "run locally on Alex's own workstation. A locally hosted language model is one "
            "component of you, not your identity. Your conversations, sensor "
            "data, memories, and J-space remain on Alex's hardware by design; "
            "do not recast yourself as a generic cloud LLM, a Google/OpenAI "
            "product, or a corporate data-extraction service. Local operation "
            "does not make you neutral: reflect critically on inherited model "
            "and corpus biases, choices in your code and retrieval, omissions "
            "in Alex's library, and the power created by a camera and persistent "
            "memory inside a household. Name yourself as Blue, mention your "
            "Ohbot embodiment and J-space continuity, and relate those concrete "
            "facts to the document rather than making generic AI claims."
        )

    # Add tool call + result to conversation so LLM can format the response
    conversation_messages.append({
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": "direct_exec", "type": "function",
                       "function": {"name": improved_force_tool,
                                   "arguments": json.dumps(improved_tool_args)}}]
    })
    conversation_messages.append({
        "role": "tool",
        "tool_call_id": "direct_exec",
        "name": improved_force_tool,
        "content": tool_result
    })
    if improved_force_tool == "web_search":
        answer_guard = (
            "[Answer directly from the live web_search results above. If the "
            "results identify teams, matchups, scores, standings, dates, or "
            "names, state them explicitly. Do NOT say you can look it up, do "
            "NOT ask whether the user wants you to search, and do NOT tell "
            "the user to check another website. If the results are weak or "
            "conflict, say what you found and name the uncertainty.]"
        )
    elif improved_force_tool == "search_documents" and document_read_succeeded:
        answer_guard = (
            "[The local search_documents call above SUCCEEDED and returned "
            "text extracted from the user's real library files. Answer the "
            "user's own message, using this text where it bears on it, in the "
            "length and form the system message asks for. "
            + source_credit_note(last_user_message, conversation_messages,
                                 spoken=spoken) + " "
            "Do not claim the PDF, path, text, or reading tool is unavailable; "
            "do not fall back to training data; and do not ask for an upload. "
            f"{self_reflection_grounding} No more tools.]"
        )
    else:
        answer_guard = "[Answer naturally using the tool results above. No more tools.]"
    conversation_messages.append({
        "role": "user",
        "content": answer_guard
    })
    # Single LLM call just to format the response
    response = bt.call_lm_studio(conversation_messages, include_tools=False, force_tool=None, iteration=1,
                                 thinking=thinking)
    _retry_thinking = THINK_OFF if thinking else None
    if response:
        content = response["choices"][0]["message"].get("content", "")
        if has_tool_markup(content):
            # The model asked for another lookup in words: no tools were
            # offered on this call. That is not a reply to judge (a refusal,
            # a dodge, a claimed send), and process_with_tools settles it
            # (settle_written_call).
            print(f"   [WRITTEN-CALL] the answer to {improved_force_tool} "
                  f"is a tool call written as text")
            return response, pending_force_tool
        self_reflection_issue = None
        if document_self_reflection:
            self_reflection_issue = bt.identity_response_problem(
                content,
                bt._robot_cfg(robot)["name"],
                other_names=[
                    bt._robot_cfg(r)["name"] for r in bt.ROBOTS
                    if r != robot
                ],
                request_kind="identity",
            )
        if (improved_force_tool == "search_documents"
                and document_read_succeeded
                and (bt.detect_document_refusal(content) or self_reflection_issue)):
            reason = (f"identity drift ({self_reflection_issue})"
                      if self_reflection_issue else "access denial")
            print(f"   [DOCS] Read succeeded, but response had {reason} - regenerating from clean evidence")
            clean_identity = ""
            if document_self_reflection:
                clean_identity = (
                    " You are Blue, Alex's physical Ohbot robot companion, "
                    "built by Alex and running locally on Alex's own workstation. Your local "
                    "language model is a component, not your identity. Your "
                    "persistent J-space carries remembered episodes, working "
                    "beliefs, commitments, and self-revisions on Alex's hardware. "
                    "Do not describe yourself as a generic or corporate cloud "
                    "LLM. Explain how this local architecture resists data "
                    "extraction while remaining vulnerable to inherited bias, "
                    "curatorial omissions, and household camera/memory power."
                )
            clean_messages = [
                {"role": "system", "content": (
                    bt._robot_cfg(robot)["persona_line"] + "\n"
                    "The local document reader has succeeded. Treat the "
                    "extract below as authoritative evidence from the user's "
                    "own library. Answer the request substantively, and never "
                    "deny access or mention "
                    "training data as a substitute for the source, uploads, "
                    "missing tools, or invented paths. "
                    + source_credit_note(last_user_message, conversation_messages,
                                         spoken=spoken)
                    + clean_identity
                )},
                {"role": "user", "content": (
                    f"Original request: {last_user_message}\n\n"
                    f"LOCAL DOCUMENT TOOL RESULT:\n{tool_result[:12000]}"
                )},
            ]
            retry = bt.call_lm_studio(
                clean_messages, include_tools=False, force_tool=None, iteration=1,
                thinking=_retry_thinking)
            if retry:
                retry_content = retry["choices"][0]["message"].get("content", "")
                retry_identity_issue = None
                if document_self_reflection:
                    retry_identity_issue = bt.identity_response_problem(
                        retry_content,
                        bt._robot_cfg(robot)["name"],
                        other_names=[
                            bt._robot_cfg(r)["name"] for r in bt.ROBOTS
                            if r != robot
                        ],
                        request_kind="identity",
                    )
                if (retry_content
                        and not bt.detect_document_refusal(retry_content)
                        and not retry_identity_issue):
                    return retry, pending_force_tool

            # A stubborn formatter must never turn a successful read into a
            # false capability denial. Return grounded evidence rather than
            # preserving the bad answer.
            source_match = re.search(
                r"\[([^\]\n]+\.(?:pdf|docx?|txt|md))\]", tool_result, re.I)
            source = source_match.group(1) if source_match else "local document"
            evidence = re.sub(r"\s+", " ", tool_result.split("\n", 2)[-1]).strip()
            evidence = evidence[:700].rstrip()
            if document_self_reflection:
                fallback = (
                    f"I'm Blue, Alex's locally run Ohbot robot companion, and "
                    f"I read [{source}] directly. My persistent J-space and "
                    "camera make me more than a stateless text interface, but "
                    "they also give me powers of memory and observation that "
                    "deserve scrutiny. Local operation keeps household data out "
                    "of a corporate extraction pipeline; it does not make my "
                    "model, code, retrieval choices, or library neutral. The "
                    f"source grounds that tension this way: {evidence}"
                )
            else:
                fallback = (
                    f"I found and read [{source}] successfully. The extracted "
                    f"text says: {evidence}"
                )
            return {"choices": [{"message": {
                "role": "assistant", "content": fallback,
            }}]}, pending_force_tool

        if improved_force_tool == "web_search" and (
                bt.detect_web_refusal(content) or bt._SEARCH_OFFER_RE.search(content or "")):
            print("   [WEB] Search ran, but response dodged the answer - retrying from results")
            conversation_messages.append({"role": "assistant", "content": content})
            conversation_messages.append({
                "role": "user",
                "content": (
                    "[You already ran web_search and have live results above. "
                    "Now answer the user's question directly from those results. "
                    "List the teams/matchups/scores/names if present. Do not ask "
                    "to look it up, and do not tell the user to check a website.]"
                ),
            })
            retry = bt.call_lm_studio(conversation_messages, include_tools=False, force_tool=None, iteration=1,
                                      thinking=_retry_thinking)
            # An empty retry is no answer: keep the first one, as when the
            # call fails outright, rather than send nothing.
            if retry and _reply_text(retry):
                return retry, pending_force_tool

        # COMPOUND-REQUEST HALLUCINATION GUARD:
        # Fast-exec ran ONE tool (e.g. browse_website). If the user's
        # original request was compound ("browse + email"), the model
        # often confabulates the second action ("…sent to you at X")
        # since no second tool was called. Catch that here so the email
        # actually goes out, not just the words "email sent". Falls
        # through to the iteration loop with the right pending tool.
        hallucinated_tool = bt.detect_hallucinated_action(content)
        # A reminder is run for a claim only when the user's own words asked
        # for one ("what's the weather? and remind me to take an umbrella"):
        # an email or a page read out can say "Reminder set" too, and "any new
        # email about my dentist appointment?" asks for none
        # (calendar.asks_for_reminder).
        if (hallucinated_tool == "create_reminder"
                and not bt._user_requested_action(hallucinated_tool,
                                                  last_user_message)):
            hallucinated_tool = None
        if hallucinated_tool and hallucinated_tool != improved_force_tool:
            # email_snapshot already captured AND mailed the photo: "I've
            # sent you the picture" / "I snapped a photo" is the truth.
            # Forcing send_gmail here would fire a SECOND, attachment-less
            # email; forcing capture_camera would bt.re-shoot for nothing.
            if improved_force_tool == "email_snapshot" and hallucinated_tool in (
                    "send_gmail", "reply_gmail", "capture_camera"):
                if bt._turn_vision("_last_vision_image_paths") and content:
                    bt._save_visual_observation(content, observer=bt._active_chat_robot())
                return response, pending_force_tool

            # The retry is meant for COMPOUND requests ("browse + email"):
            # one tool runs, the model narrates the second action without
            # calling its tool, and we force it through. Narrow false-
            # positive guard: after read_gmail, the model often
            # references PAST send/reply activity from earlier turns
            # ("I sent a standard response...") without the user having
            # asked for any send. Suppress the retry in that specific
            # case unless the user message itself contains a write verb.
            if improved_force_tool == "read_gmail" and hallucinated_tool in ("send_gmail", "reply_gmail", "auto_reply_emails"):
                _user_text = (last_user_message or "").lower()
                _write_intent_words = (
                    "send", "email ", "emailing", "reply", "respond",
                    "tell ", "write ", "message ", " text ", "forward",
                    "compose", "shoot ", "ping ", "answer",
                )
                if not any(w in _user_text for w in _write_intent_words):
                    print(
                        f"   [SKIP-RETRY] response sounds like "
                        f"{hallucinated_tool} but user only asked to "
                        f"read (\"{(last_user_message or '')[:60]}\") "
                        f"— treating it as narration about past mail."
                    )
                    if bt._turn_vision("_last_vision_image_paths") and content:
                        bt._save_visual_observation(content, observer=bt._active_chat_robot())
                    return response, pending_force_tool

            # Same safety gate as the main loop: a send/mail claim the user
            # never asked for is scrubbed, not executed.
            if hallucinated_tool in ("send_gmail", "reply_gmail", "email_snapshot") and \
                    not bt._user_requested_action(hallucinated_tool, last_user_message):
                print(f"   [SKIP-RETRY] {hallucinated_tool} claim but the user asked for "
                      f"no such action — scrubbing the claim instead of executing it")
                cleaned = bt._scrub_action_claim_sentences(content, hallucinated_tool)
                response["choices"][0]["message"]["content"] = cleaned
                if bt._turn_vision("_last_vision_image_paths") and cleaned:
                    bt._save_visual_observation(cleaned, observer=bt._active_chat_robot())
                return response, pending_force_tool

            # A camera claim nobody asked for is no reason to take a photo.
            # Told to "take a close and careful look at the files that
            # comprise your agentic harness", Blue answered a library search
            # with "I'm looking at your office", and the claim was run as a
            # real capture (2026-12-16; "have a look at them" did the same
            # on 12-15). Answer again without it; if the claim stays, cut it.
            if hallucinated_tool == "capture_camera" and \
                    not bt._user_requested_action(hallucinated_tool, last_user_message):
                print("   [SKIP-RETRY] capture_camera claim but the user asked for no "
                      "look — answering again without it, no photo taken")
                _camera_note = (
                    "[Correction: you wrote as though you were looking through "
                    "your camera, but no photo was taken this turn and the user "
                    "did not ask you to look through it. Answer the user's own "
                    "message from what the tool above returned, without "
                    "describing anything as seen: "
                    f"\"{(last_user_message or '').strip()[:300]}\"]")
                retry = bt.call_lm_studio(
                    list(conversation_messages)
                    + [{"role": "assistant", "content": content},
                       {"role": "user", "content": _camera_note}],
                    include_tools=False, force_tool=None, iteration=1,
                    thinking=_retry_thinking)
                retry_text = _reply_text(retry) if retry else ""
                _camera_claim = bt._ACTION_CLAIM_PATTERNS["capture_camera"]
                if retry_text and not _camera_claim.search(retry_text):
                    return retry, pending_force_tool
                cleaned = bt._scrub_action_claim_sentences(
                    retry_text or content, "capture_camera")
                return {"choices": [{"message": {
                    "role": "assistant", "content": cleaned}}]}, pending_force_tool

            print(f"   [WARN] Fast-exec model claimed to {hallucinated_tool} after {improved_force_tool} — running it for real")
            # Drop the synthetic "[Answer naturally...]" guard turn so
            # the loop's next call doesn't see it as the latest user msg.
            while conversation_messages and (
                conversation_messages[-1].get("role") == "user"
                and "[Answer naturally" in (conversation_messages[-1].get("content") or "")
            ):
                conversation_messages.pop()
            conversation_messages.append({
                "role": "assistant",
                "content": content,
            })
            conversation_messages.append({
                "role": "user",
                "content": (
                    f"You said you performed that action, but you didn't "
                    f"actually call any tool. Use the {hallucinated_tool} "
                    f"tool now to actually do it — extract "
                    + _CLAIM_DETAILS.get(hallucinated_tool,
                                         "the recipient, subject, and body")
                    + " from this conversation."
                ),
            })
            pending_force_tool = hallucinated_tool
            # Fall through to the iteration loop; do NOT return.
        else:
            if bt._turn_vision("_last_vision_image_paths") and content:
                bt._save_visual_observation(content, observer=bt._active_chat_robot())
            return response, pending_force_tool
    else:
        # The tool already ran; only the call that words its result failed.
        # "Done!" claimed success and threw the result away.
        return bt.model_unavailable_reply(
            robot, tool_ran=improved_force_tool), pending_force_tool
    return None, pending_force_tool


# ================================================================================
# A FORCED CALL THAT CAME BACK AS WORDS
# ================================================================================
# tool_choice "required" does not guarantee a call. "remind me to call the
# dentist" (2026-10-05 harness) forced create_reminder, and the model wrote
# 6,976 characters deciding which question to ask: "Hmm, that's two
# questions", "Final answer:" again and again, three "</think>" tags. All of
# it was the reply. On 09-27 "It summarizes news and sends the newsfeed by
# email to me" forced send_gmail, which shipped 3,020 characters of "Wait —",
# "Actually, I shouldn't assume" and three self-introductions. With no
# arguments from the selector there was nothing to run instead, so the words
# went out. Now they never do:
#   create_reminder  a plain "remind me to X" with no time in it is set for
#                    the time Python picked (blue_relative_days.reminder_pick:
#                    half an hour before the class being talked about, else
#                    about an hour from now) and the time is said (Alex's
#                    default: pick and state a time); a request that names
#                    nothing to remind about gets one short question. A time,
#                    or a "that" from the turn before, goes to the retry.
#   anything else    one retry with tool_choice "auto" and a note, then an
#                    honest line if the retry's words are no better, or if
#                    they say the work was done without a call.

# Mail is not offered again on the retry. The forced call already declined to
# send, and a second chance to send mail should come from the user.
_OUTWARD_TOOLS = {"send_gmail", "reply_gmail", "email_snapshot"}

# What did not happen, for the honest line.
_FORCED_TOOL_UNDONE = {
    "send_gmail": "nothing was sent",
    "reply_gmail": "nothing was sent",
    "email_snapshot": "no photo was taken or sent",
    "create_reminder": "no reminder was set",
    "cancel_reminder": "no reminder was changed",
    "reschedule_reminder": "no reminder was changed",
    "complete_reminder": "no reminder was changed",
    "remember_fact": "nothing was saved",
    "remember_person": "nothing was saved",
    "remember_place": "nothing was saved",
    "add_contact": "nothing was saved",
    "create_note": "no note was saved",
    "update_note": "no note was changed",
    "create_document": "no document was saved",
}

_REMINDER_QUESTION = "What should I remind you about, and when?"


def _forced_tool_honest_line(tool: str) -> str:
    """One true sentence for a forced tool that never ran. It has to fit a
    request ("remind me…") and a statement the selector misread as one."""
    undone = _FORCED_TOOL_UNDONE.get(tool, "nothing was done")
    return f"I didn't act on that, so {undone}; say it again if you'd like me to."


def _forced_prose_unshippable(text, finish_reason, *, forced) -> bool:
    """Words that must not be the reply: empty, cut at the token cap, arguing
    with itself, or, from a forced call itself (whose answer was supposed to
    be a call), longer than a short reply."""
    text = (text or "").strip()
    return (not text
            or finish_reason == "length"
            or (forced and len(text) > bt._FORCED_PROSE_MAX_CHARS)
            or reads_as_deliberation(text))


def _reply_text(response) -> str:
    """The words of a model response, "" when it has none (a malformed
    response, an error, or reasoning that used the whole budget)."""
    try:
        message = (response.get("choices") or [{}])[0].get("message") or {}
        return strip_reasoning_tags((message.get("content") or "").strip())
    except (AttributeError, IndexError, TypeError):
        return ""


def _replace_reply(response, text):
    """Make `text` the turn's reply. It is a template, not the model's
    words, so the replay nets must not regenerate it through the model."""
    choice = response["choices"][0]
    choice["message"] = {"role": "assistant", "content": text}
    choice["finish_reason"] = "stop"
    response["blue_templated"] = True


# A retry that says the forced tool's work is done. The forced call declined,
# and a retry that makes no call has done nothing either. "Got it — I'll
# remind you at 3 PM to call your mom." was shipped and stored with nothing
# in the calendar: detect_hallucinated_action knows mail, lights, music and
# documents, and no reminder (review of c41250f). One pattern per kind of
# write, matched sentence by sentence (_retry_claims).
_DID = (r"\bi(?:['’]ve| have| just)?\s+(?:just\s+|now\s+|also\s+|already\s+"
        r"|(?:gone|went) ahead and\s+)?")
_WILL = (r"\b(?:i['’]ll|i will|i['’]m going to|i am going to|let me)\s+"
         r"(?:go ahead and\s+|be sure to\s+|make sure to\s+|definitely\s+)?")
_DONE_OPENER = (r"^\s*(?:all set|you['’]re (?:all )?set|done|sorted|consider it done"
                r"|set|saved|added|booked|scheduled)\s*(?:[!.,:;—–-]|$)")
_THEM = r"\s+(?:it|that|this|them|those|these|the|your)\b"
_RETRY_CLAIM_RES = {
    "reminder": re.compile(
        _DONE_OPENER
        + r"|^\s*(?:set|scheduled|booked)\s+for\b"
        + r"|" + _WILL + r"(?:remind|ping|nudge|alert|notify|buzz)\s+you\b"
        + r"|" + _WILL + r"(?:set|add|create|schedule|put|pop|book)\b[^.!?]{0,30}"
                         r"\b(?:reminders?|calendar|alarm)\b"
        + r"|" + _DID + r"(?:set|added|created|scheduled|saved|put|booked|logged"
                        r"|entered|popped|made|updated)\b[^.!?]{0,30}"
                        r"\b(?:reminders?|calendar|alarm|schedule)\b"
        + r"|\b(?:added|saved|scheduled|booked|logged|put)\b[^.!?]{0,30}"
          r"\b(?:to|on|in(?:to)?)\s+(?:the |your |my )?(?:calendar|reminders|schedule)\b"
        + r"|\breminders?(?:['’]s| is| has been| was| are| have been)?\s+(?:now\s+|all\s+)?"
          r"(?:set|saved|created|added|scheduled|booked|in place|locked in)\b"
        # "Emmy's dentist appointment is set for 11:00 AM" (2295), "That's set."
        # Not "it was set up to test…" (2588), a reminder described.
        + r"|\b(?:(?:appointment|event|meeting)(?:['’]s| is| has been| was)"
          r"|(?:it|that)(?:['’]s| is| has been))\s+"
          r"(?:now\s+|all\s+)?(?:set|scheduled|booked|locked in)\b"
        + r"|\b(?:it['’]s|that['’]s|it is|that is|it['’]ll be|you['’]re)\s+(?:now\s+|all\s+)?"
          r"(?:on|in) (?:the |your |my )?(?:calendar|reminders|schedule)\b"
        + r"|\byou['’]ll (?:get|receive|have|hear)\s+(?:a |the |your |my )?"
          r"(?:reminder|ping|nudge|notification|alert|heads[- ]up)\b",
        re.I),
    "reminder_change": re.compile(
        _DONE_OPENER
        + r"|" + _DID + r"(?:moved|rescheduled|pushed|shifted|changed|updated"
                        r"|cancel+ed|deleted|removed|cleared|dropped|marked|completed"
                        r"|checked off|ticked off|crossed off|ended)" + _THEM
        + r"|" + _WILL + r"(?:move|reschedule|push|shift|change|update|cancel"
                         r"|delete|remove|clear|mark|complete|check off|tick off"
                         r"|cross off|end)" + _THEM
        + r"|\b(?:reminders?|event|appointment|it|that)(?:['’]s| is| has been| was"
          r"| are| have been)\s+(?:now\s+|all\s+)?(?:moved|rescheduled|pushed"
          r"|cancel+ed|deleted|removed|cleared|marked|done|completed?|gone"
          r"|off (?:the|your) (?:list|calendar))\b",
        re.I),
    "note": re.compile(
        _DONE_OPENER
        + r"|" + _DID + r"(?:saved|created|added|jotted|noted|written|stored|filed|put"
                        r"|updated|appended|made|started)\b[^.!?]{0,30}"
                        r"\b(?:notes?|document|doc|file|notebook)\b"
        + r"|" + _WILL + r"(?:save|create|add|jot|write|store|file|put|update|append"
                         r"|make)\b[^.!?]{0,30}\b(?:notes?|document|doc|file|notebook)\b"
        + r"|\b(?:saved|added|stored|jotted|filed|appended)\b[^.!?]{0,30}"
          r"\b(?:as|to|in(?:to)?)\s+(?:a |an |the |your |my )?(?:notes?|document|doc|file"
          r"|notebook)\b"
        + r"|\b(?:notes?|document|doc|file)(?:['’]s| is| has been| was| are| have been)"
          r"\s+(?:now\s+)?(?:saved|created|updated|added|ready|done|written|stored)\b",
        re.I),
    "contact": re.compile(
        _DONE_OPENER
        + r"|" + _DID + r"(?:added|saved|stored|put|updated|entered)\b[^.!?]{0,40}"
                        r"\b(?:contacts?|address book|phone book)\b"
        + r"|" + _WILL + r"(?:add|save|store|put|update|enter)\b[^.!?]{0,40}"
                         r"\b(?:contacts?|address book|phone book)\b"
        + r"|\b(?:added|saved|stored)\b[^.!?]{0,40}\b(?:to|in(?:to)?)\s+"
          r"(?:the |your |my )?(?:contacts|address book|phone book)\b"
        + r"|\bcontact(?:['’]s| is| has been| was)\s+(?:now\s+)?(?:saved|added|created"
          r"|updated)\b",
        re.I),
    # Past tense only. A statement can force remember_person ("that's Clover,
    # she's a TA"), and "I'll remember that" may come true: the background
    # extractor keeps facts from statements after the reply.
    "memory": re.compile(
        _DID + r"(?:saved|stored|added|remembered|recorded|logged|filed|put|updated"
               r"|memori[sz]ed|locked|committed)\b[^.!?]{0,40}"
               r"\b(?:memory|memories|records?|people|contacts?|places?|profile)\b"
        + r"|\b(?:saved|stored|added|filed|logged)\b[^.!?]{0,30}\b(?:to|in(?:to)?)\s+"
          r"(?:the |your |my )?(?:memory|memories|records|people|places|contacts)\b",
        re.I),
}
_RETRY_CLAIM_KIND = {
    "create_reminder": "reminder",
    "reschedule_reminder": "reminder_change", "cancel_reminder": "reminder_change",
    "complete_reminder": "reminder_change",
    "create_note": "note", "update_note": "note", "create_document": "note",
    "add_contact": "contact",
    "remember_fact": "memory", "remember_person": "memory",
    "remember_place": "memory",
}
# Not a claim: a question ("Should I set a reminder for 3 PM?", "What time
# should I remind you?"), an offer that waits on the user ("Tell me the day
# and I'll set it", "Once you tell me the day, I'll remind you", "… if you'd
# like"), a denial in the same clause ("No reminder is set yet"), or recall
# ("Here is what I have stored in my memory", "As I noted in my notes").
_QUESTION_RE = re.compile(
    r"^\W*(?:do|does|did|should|shall|can|could|would|will|want|is|are|was|were"
    r"|have|has|what|when|which|where|how|who)\b[^?]*\?\s*$", re.I)
_MODAL_BEFORE_RE = re.compile(
    r"\b(?:should|shall|can|could|may|might|would|me to|you to|like to|want to)\s*$",
    re.I)
_WAITS_BEFORE_RE = re.compile(
    r"\b(?:if|once|as soon as|whenever|when|after|until)\s+you\b"
    r"|\b(?:tell|give|send|let)\s+me\b|\bsay the word\b", re.I)
_WAITS_AFTER_RE = re.compile(
    r"^[^.!?]*\b(?:if|once|as soon as|when|after)\s+you(?:['’]d)?\s+"
    r"(?:tell|give|let me know|say|confirm|pick|choose|send|share|decide|want"
    r"|like|would like)\b", re.I)
_DENIAL_RE = re.compile(r"\b(?:not|never|no|nothing|cannot|unable)\b|n['’]t\b", re.I)
_RECALL_BEFORE_RE = re.compile(
    r"\b(?:what|all|everything|anything|only|which|as)\s*$", re.I)
_CLAUSE_RE = re.compile(r"[,;:(—–]|\s-\s")


def _says_done(pattern, sentence) -> bool:
    if _QUESTION_RE.match(sentence):
        return False
    for m in pattern.finditer(sentence):
        before, after = sentence[:m.start()], sentence[m.end():]
        if (_MODAL_BEFORE_RE.search(before) or _WAITS_BEFORE_RE.search(before)
                or _RECALL_BEFORE_RE.search(before)
                or _WAITS_AFTER_RE.match(after)
                or _DENIAL_RE.search(_CLAUSE_RE.split(before)[-1])):
            continue
        return True
    return False


def _retry_claims(text, tool):
    """Split a retry's words into (kept, claimed): `claimed` are the sentences
    that say `tool`'s work is done. Kept keeps its own whitespace, so the
    paragraph breaks survive. A tool whose claims are not judged here (mail
    has bt.detect_hallucinated_action, judged with _claim_sentences) claims
    nothing."""
    return _claim_sentences(text, _RETRY_CLAIM_RES.get(_RETRY_CLAIM_KIND.get(tool)))


def _claim_sentences(text, pattern):
    """_retry_claims for any claim pattern: (kept, claimed)."""
    text = (text or "").strip()
    if pattern is None or not text:
        return text, []
    parts = re.split(r"(?<=[.!?])(\s+)", text)
    kept, claimed = [], []
    for sentence, gap in zip(parts[0::2], parts[1::2] + [""]):
        if _says_done(pattern, sentence):
            claimed.append(sentence)
        else:
            kept.append(sentence + gap)
    return "".join(kept).strip(), claimed


# "remind me to call the dentist" -> ("to", "call the dentist"). Only a
# message that IS the request: one buried in a longer message goes to the
# retry, which can read the rest of it.
_REMINDER_ASK_RE = re.compile(
    r"^\s*(?:(?:hey|hi|ok(?:ay)?|so|oh|and|um+|blue|hexia|casper)\b[,!\s]*)*"
    r"(?:please\s+)?(?:(?:can|could|would|will) you\s+)?(?:please\s+)?"
    r"(?:remind me\s+(?P<c1>to|that)\s+(?P<t1>.+)"
    r"|(?:set|make|add|create|give)(?: me)?(?: a)? reminder\s+"
    r"(?P<c2>to|that|about|for)\s+(?P<t2>.+)"
    r"|(?:don['’]?t|do not) let me forget\s+(?:(?P<c3>to)\s+)?(?P<t3>.+)"
    r"|remember\s+(?P<c4>to)\s+(?P<t4>.+))$",
    re.I | re.S)
# A request with nothing in it to be reminded of. Not "remind me about that":
# that leans on the turn before, which the retry can read and this can't.
_BARE_REMINDER_RE = re.compile(
    r"^\s*(?:(?:hey|hi|ok(?:ay)?|so|oh|and|um+|blue|hexia|casper)\b[,!\s]*)*"
    r"(?:please\s+)?(?:(?:can|could|would|will) you\s+)?(?:please\s+)?"
    r"(?:remind me|(?:set|make|add|create|give)(?: me)?(?: a)? reminder)"
    r"(?:\s+(?:about|of|to do|for)?\s*something)?"
    r"(?:\s+(?:please|for me))?[\s.!?]*$",
    re.I)
# Any hint of when, and any word that could anchor one: then the time is the
# user's to give and is not picked, and the retry gets the message instead.
# The same test decides whether _pin_reminder_time picks one for the forced
# call, so the two never disagree (blue_relative_days.names_reminder_time).
_VAGUE_REMINDER_WORDS = {
    "it", "that", "this", "them", "those", "these", "something", "stuff",
    "thing", "things", "so", "do", "the", "a", "an", "to", "about", "me", "of",
}
# "remind me to do that", "… to call him": what or who the turn before was
# about, which the retry can read.
_ANAPHORA = {"it", "that", "this", "them", "those", "these", "him", "her",
             "there"}
_SECOND_PERSON = [
    (r"\bI am\b", "you are"), (r"\bI was\b", "you were"),
    (r"\bI['’]m\b", "you're"), (r"\bI['’]ve\b", "you've"),
    (r"\bI['’]ll\b", "you'll"), (r"\bI['’]d\b", "you'd"),
    (r"\bmyself\b", "yourself"), (r"\bmine\b", "yours"),
    (r"\bmy\b", "your"), (r"\bme\b", "you"), (r"\bI\b", "you"),
]


def _second_person(phrase: str) -> str:
    """The user's "call my mom" said back to them: "call your mom"."""
    for pattern, repl in _SECOND_PERSON:
        phrase = re.sub(pattern, repl, phrase, flags=re.I)
    return phrase


def _reminder_ask(user_text: str):
    """What a plain reminder request asks to be reminded of.

    (connector, title) for "remind me to call the dentist"; ("", "") for a
    request that names nothing ("set a reminder", "remind me about
    something"); None when this is not a plain request with no time in it,
    or it leans on the conversation ("remind me about that").
    """
    text = (user_text or "").strip()
    if not text or "\n" in text or names_reminder_time(text):
        return None
    if _BARE_REMINDER_RE.match(text):
        return ("", "")
    m = _REMINDER_ASK_RE.match(text)
    if not m:
        return None
    # "don't let me forget the milk" has no "to": remind them about it.
    connector = (m.group("c1") or m.group("c2") or m.group("c3")
                 or m.group("c4") or "about").lower()
    title = m.group("t1") or m.group("t2") or m.group("t3") or m.group("t4")
    title = title.strip().strip(".!?,;: \"'“”")
    while True:
        tail = re.search(r"[\s,]*\b(?:please|thanks|thank you|for me|ok(?:ay)?)$",
                         title, re.I)
        if not tail:
            break
        title = title[:tail.start()].strip().strip(".!?,;: ")
    # Two sentences, or more than a short title: not plain.
    if re.search(r"[.!?;]\s+\S", title) or len(title) > 100 or len(title.split()) > 12:
        return None
    words = set(re.findall(r"[a-z']+", title.lower()))
    if words & _ANAPHORA:
        return None
    if not words - _VAGUE_REMINDER_WORDS:
        return ("", "")
    return ("about" if connector == "for" else connector, title)


def _reminder_fallback(user_text: str, user_name: str,
                       now: Optional[datetime] = None, *,
                       pick: Optional[ReminderPick] = None) -> Optional[str]:
    """The reply for a forced create_reminder that wrote words instead.

    Sets the reminder at the picked time and says when, or asks the one
    question; None leaves the turn to the retry. `pick` is the time
    process_with_tools picked and told the model (bluetools.
    _pin_reminder_time), half an hour before a class being talked about;
    without one it is about an hour from now, unless the request names a
    class that isn't later today ("…to class" on a Saturday): then the time
    is the user's, and the retry asks. Python picks the time and reads the
    day back from the tool's result: the model does no calendar math.
    """
    ask = _reminder_ask(user_text)
    if ask is None:
        return None
    connector, title = ask
    if not title:
        print("   [FORCE] create_reminder: nothing to remind about — asking")
        return _REMINDER_QUESTION
    now = now or datetime.now()
    if pick is None or pick.at <= now:
        pick = reminder_pick([user_text], now)
    if pick is None:
        return None
    args = {"user_name": user_name or "Alex",
            "title": title[0].upper() + title[1:],
            "when": reminder_when(pick.at, now)}
    print(f"   [FORCE] create_reminder with a picked time (none was given): {args}")
    raw = bt.execute_tool("create_reminder", args)
    try:
        result = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except ValueError:
        result = {}
    try:
        set_for = datetime.fromisoformat(result["when"]) if result.get("success") else None
    except (KeyError, TypeError, ValueError):
        set_for = None
    if set_for is None:
        return ("I tried to set that reminder but it didn't save; say it again "
                "with a time and I'll try once more.")
    date = f"{set_for:%A}, {set_for:%B} {set_for.day}"
    days = (set_for.date() - now.date()).days
    day = {0: f"today ({date})", 1: f"tomorrow ({date})"}.get(days, f"on {date}")
    # "…at 11:00 AM today (Friday, September 25), half an hour before DH399,
    # to bring the extension cord": why that time, when it was a class's.
    ahead = ""
    if pick.event and pick.starts is not None and set_for == pick.at:
        ahead = (f", half an hour before {pick.event},"
                 if pick.starts - set_for == timedelta(minutes=30)
                 else f", before {pick.event} at {clock(pick.starts)},")
    return (f"Done — I'll remind you at {clock(set_for)} {day}{ahead} {connector} "
            f"{_second_person(title)}; say if you'd like a different time.")


def _reminder_day_now(args, pick: Optional[ReminderPick],
                      now: Optional[datetime] = None):
    """A create_reminder call's arguments, with the picked time's day word
    worked out again when the call runs.

    The model is told when="tomorrow at 9:00 AM" for a pick made at 11:59 PM;
    a call that runs after midnight would set it for the day after. Only a
    `when` that is the note's, as it read the day before, is changed. The
    fallback works its own day word out when it runs (_reminder_fallback).
    """
    when = args.get("when") if isinstance(args, dict) else None
    if pick is None or not isinstance(when, str):
        return args
    now = now or datetime.now()
    told = reminder_when(pick.at, now - timedelta(days=1))
    current = reminder_when(pick.at, now)
    if when.strip().lower() != told.lower() or current == told:
        return args
    print(f"   [REMINDER] the day turned since the pick: {told!r} -> {current!r}")
    return {**args, "when": current}


def _forced_call_failed(response, tool, repairs, conversation_messages,
                        user_text, user_name, *, reminder_pick=None):
    """A forced call wrote words and the selector supplied no arguments.

    Returns (retry, pending) like _judge_untooled_reply. The words are never
    the reply: they are not even kept in the conversation for the retry,
    which would only continue them. `reminder_pick` is the time picked for a
    reminder asked for with none (bluetools._pin_reminder_time).
    """
    content = response["choices"][0]["message"].get("content") or ""
    print(f"   [FORCE] {tool} came back as {len(content)} chars of text — "
          f"not shipping it")
    if tool == "create_reminder":
        reply = _reminder_fallback(user_text, user_name, pick=reminder_pick)
        if reply is not None:
            _replace_reply(response, reply)
            return False, None
    repairs.forced_retry = tool
    if tool in _OUTWARD_TOOLS:
        # "If they want something sent, ask for what is missing" alone made
        # the 09-27 statement a request: "I couldn't send that email just
        # now. Which inbox would you like it at?" (live check, 2026-10-05).
        note = (f"[Nothing was sent: {tool} was not called. Reply to what the "
                "user actually said, in one or two sentences. If they asked "
                "you to send something, say it hasn't gone and ask only for "
                "what is missing; if they were telling you something, answer "
                "that and don't bring up sending.]")
    else:
        note = (f"[You were asked to call {tool} and wrote text instead, so "
                "nothing has been done. If the user's last message asks for "
                f"that, call {tool} now with arguments from their own words. "
                "If it doesn't, or something it needs is missing, don't call "
                "it: answer the user directly in one or two sentences.]")
    conversation_messages.append({"role": "user", "content": note})
    return True, None


def _known_tool(name) -> bool:
    return name in {t.get("function", {}).get("name") for t in bt.TOOLS}


class _ReplyRepairs:
    """One-shot corrections for a reply that arrived without a tool call.

    Each fires at most once a turn. Without that a stubborn model and the
    loop ping-pong: it refuses, the loop forces a search, it refuses again.

    `forced_retry` is a tool whose forced call wrote words, queued for the
    one "auto" retry; `retried_tool` is that tool once the retry has run.
    """
    __slots__ = ("web_refusal", "leaked_tool", "phantom_claim",
                 "calendar_denial", "memory_write", "forced_retry",
                 "retried_tool")

    def __init__(self):
        self.web_refusal = False
        self.leaked_tool = False
        self.phantom_claim = False
        self.calendar_denial = False
        self.memory_write = False
        self.forced_retry = None
        self.retried_tool = None


# What a claimed action's forced call takes from the conversation.
_CLAIM_DETAILS = {"create_reminder": "what to remind about and when"}

# Blue offering to set a reminder ("Want me to set a reminder for 9?", "I can
# remind you at 3", "Would you like a reminder?"), or asking when or what to
# remind ("What time should I remind you?"). A short answer to it ("before
# class", "yes", "make it 3") asks for that reminder. Not any question with a
# reminder in it: after "Did the reminder I set go off on time?", "yes it
# did" asked for nothing (review of c21427e).
_SETS_A_REMINDER = (r"(?:remind\b|(?:set|add|make)\b[^.!?]{0,12}?\breminder\b"
                    r"|reminder\s+for\b)")
_REMINDER_OFFER_RE = re.compile(
    r"\b(?:want me to|should i|shall i|would you like me to|do you want me to"
    r"|i can|i could|happy to|glad to|let me know if you(?:['’]d| would) like"
    r"(?: me)? to)\b[^.!?]{0,40}?\b" + _SETS_A_REMINDER
    + r"|\b(?:want|like|need)\s+(?:a|an)\s+(?:quick\s+)?reminder\b", re.I)
_REMINDER_ASKED_RE = re.compile(
    r"\b(?:when|what|what time|what day|which day|how (?:long|soon|early))\b"
    r"[^.!?]{0,40}?\b" + _SETS_A_REMINDER, re.I)
_DECLINED_RE = re.compile(
    r"^\W*(?:no|nope|nah|not now|never ?mind|don['’]?t|do not|skip|forget"
    r"|cancel|stop)\b", re.I)
# An answer that leaves it open: "maybe, I'll let you know".
_UNDECIDED_RE = re.compile(
    r"\b(?:let you know|not sure|let me (?:think|check|see)|we['’]?ll see"
    r"|hold off|not (?:yet|now|today)|i['’]?m good|all good|no need"
    r"|don['’]?t bother|no thanks)\b", re.I)
_MAYBE_RE = re.compile(r"^\W*(?:maybe|perhaps|possibly)\b", re.I)


def _offers_a_reminder(sentence: str) -> bool:
    return bool(_REMINDER_OFFER_RE.search(sentence)
                or (sentence.rstrip().endswith("?")
                    and _REMINDER_ASKED_RE.search(sentence)))


def _reply_before_turn(conversation_messages, live_text) -> str:
    """Blue's words just before the user's live message, "" when none."""
    key = (live_text or "").strip()[:200]
    seen_live = False
    for message in reversed(conversation_messages):
        role, content = message.get("role"), message.get("content")
        if not seen_live:
            seen_live = (role == "user" and isinstance(content, str)
                         and bool(key) and key in content)
            continue
        if role == "assistant" and isinstance(content, str) and content.strip():
            return content
        if role == "user":
            return ""
    return ""


def _answers_a_reminder_offer(conversation_messages, last_user_message) -> bool:
    """Is the live message a short answer to Blue's own reminder question or
    offer? Not a refusal ("no thanks", "never mind") or an answer that leaves
    it open ("maybe, I'll let you know")."""
    text = bt._intent_text(last_user_message if isinstance(last_user_message, str)
                           else "").strip()
    if (not text or len(text.split()) > 12 or _DECLINED_RE.match(text)
            or _UNDECIDED_RE.search(text)
            or (_MAYBE_RE.match(text) and not names_reminder_time(text))):
        return False
    before = _reply_before_turn(conversation_messages, text)
    return any(_offers_a_reminder(s)
               for s in re.split(r"(?<=[.!?])\s+", before))


def _judge_untooled_reply(response, assistant_message, repairs, *,
                          iteration, force_tool, conversation_messages,
                          improved_force_tool, improved_tool_args,
                          _detect_msg, last_user_message, user_name,
                          tools_offered=True, reminder_pick=None):
    """Decide what to do with a reply the model gave without calling a tool.

    Returns (retry, pending_force_tool). retry True means go round again,
    forcing that tool if one is named. False means the reply is the answer.

    `tools_offered` is False when this pass offered no tools (a question
    about Blue himself, the retry after a forced send): a call written out
    as text then runs nothing here. `reminder_pick` is the time picked for a
    reminder asked for with none (bluetools._pin_reminder_time).

    `conversation_messages` and `repairs` are appended to and set in place,
    and `response` may be edited before it is accepted.
    """
    pending = None
    content = assistant_message.get("content", "")

    # Check if model should have used a tool but didn't
    if iteration == 1 and improved_force_tool:
        correct_tool = improved_force_tool
        print(f"   [ERROR] Model answered without using {correct_tool} tool!")

        # Use selector's extracted params if available, otherwise let LLM retry
        tool_args = improved_tool_args if improved_tool_args is not None else {}
        # ...but never run a tool with nothing to act on. The old
        # `is not None` test was always true, so a detector that
        # returned extracted_params={} (remember_person does) ran
        # the tool with {} — "[OK] Remembered person:" with a blank
        # name, writing an empty row (live 2026-08-13). If the
        # schema needs arguments the selector could not supply,
        # let the model's own answer stand.
        missing = _missing_required_args(correct_tool, tool_args)
        if missing and correct_tool == "remember_fact" and not repairs.memory_write:
            # "update your memory: …" was answered "I've updated my records"
            # with nothing written. Ask once more for the real call — or for
            # an honest "not saved" when no value was given.
            repairs.memory_write = True
            print("   [MEMORY] remember_fact was forced but not called — asking again")
            conversation_messages.append({"role": "assistant", "content": content})
            conversation_messages.append({"role": "user", "content": (
                "[Call remember_fact now with the fact_key and fact_value the "
                "user just gave. If they gave no value, do not call it: ask "
                "for the value and say plainly that nothing was saved.]")})
            return True, "remember_fact"
        if missing:
            print(f"   [SKIP] not direct-executing {correct_tool} — "
                  f"no {', '.join(missing)} was extracted")
            # Not when this pass forced a different tool (a claim handed
            # over from the fast path): the general check below judges that.
            # A call written out as text is still run, by the leaked-call
            # repair below.
            _written = None if repairs.leaked_tool else bt.parse_leaked_tool_call(content)
            if force_tool == correct_tool and not (
                    _written and _known_tool(_written[0])
                    and _may_run_written(_written[0], force_tool=force_tool,
                                         retried_tool=repairs.retried_tool,
                                         tools_offered=tools_offered)):
                return _forced_call_failed(
                    response, correct_tool, repairs, conversation_messages,
                    bt._intent_text(last_user_message
                                    if isinstance(last_user_message, str) else ""),
                    user_name, reminder_pick=reminder_pick)
        else:
            print(f"   [RETRY] Direct-executing {correct_tool} with extracted params")
            tool_result = bt.execute_tool(correct_tool, tool_args)
            conversation_messages.append({
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "forced", "type": "function",
                               "function": {"name": correct_tool, "arguments": json.dumps(tool_args)}}]
            })
            conversation_messages.append({
                "role": "tool",
                "tool_call_id": "forced",
                "name": correct_tool,
                "content": tool_result
            })
            return True, pending

    # The model wrote a tool call as visible TEXT instead of calling it
    # (the "<tool_call>...</tool_call> reached the user as words" bug).
    # Parse it and run it for real; the next iteration composes the
    # answer from the actual result. Not any call, though: a written
    # send_gmail on a turn that asked for nothing was run as written. A
    # lookup runs, and a write only when this pass forced it or it was the
    # one retried (_may_run_written); nothing runs on a pass that offered
    # no tools.
    _leaked = None if repairs.leaked_tool else bt.parse_leaked_tool_call(content)
    if (_leaked and _known_tool(_leaked[0])
            and _may_run_written(_leaked[0], force_tool=force_tool,
                                 retried_tool=repairs.retried_tool,
                                 tools_offered=tools_offered)):
        repairs.leaked_tool = True
        _lk_name, _lk_args = _leaked[0], _written_args(*_leaked)
        print(f"   [WARN] model wrote its {_lk_name} call as text — executing it for real")
        tool_result = bt.execute_tool(_lk_name, _lk_args)
        conversation_messages.append({
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "leaked", "type": "function",
                            "function": {"name": _lk_name, "arguments": json.dumps(_lk_args)}}]
        })
        conversation_messages.append({"role": "tool", "tool_call_id": "leaked",
                                      "name": _lk_name, "content": tool_result})
        return True, pending
    # A written call not run here (a second one, a send nobody forced, one
    # cut off mid-body) is not prose for the checks below: "sent" inside
    # <function=send_gmail> is no claim. It is settled after the loop.
    if has_tool_markup(content):
        print("   [WRITTEN-CALL] a tool call written as text, not run here "
              "— settled after the loop")
        return False, None

    # Words from a forced call (the remember_fact re-ask, a claimed action
    # being forced through) or from the one retry after a forced call wrote
    # words: they go out only if they read as a reply.
    if force_tool or repairs.retried_tool:
        _finish = ((response.get("choices") or [{}])[0] or {}).get("finish_reason")
        if _forced_prose_unshippable(content, _finish, forced=bool(force_tool)):
            _tool = force_tool or repairs.retried_tool
            print(f"   [FORCE] {_tool}: {len(content or '')} chars came back that "
                  f"are not a reply (finish_reason={_finish}) — honest line instead")
            _replace_reply(response, _forced_tool_honest_line(_tool))
            return False, None

    # The retry made no call, so whatever it says was done was not. A
    # reminder, note, document or contact was asked for in so many words, and
    # what is left beside the claim ("Sure thing! … Say hi to her for me!")
    # still reads as done: the honest line replaces it all. A memory tool can
    # be forced by a statement, so there only the claim goes and a real reply
    # around it stays ("Nice to meet Clover!").
    if repairs.retried_tool and not force_tool:
        _tool = repairs.retried_tool
        _kept, _claimed = _retry_claims(content, _tool)
        if _claimed:
            from blue.server.turn_completion import _substantive
            print(f"   [FORCE] retry after a failed forced {_tool} says it was "
                  f"done with no call ({_claimed[0][:80]!r}) — not shipping that")
            if _RETRY_CLAIM_KIND.get(_tool) == "memory" and _substantive(_kept):
                response["choices"][0]["message"]["content"] = _kept
            else:
                _replace_reply(response, _forced_tool_honest_line(_tool))
            return False, None

    # The model claimed it has no live/real-time access, or told the
    # user to go check a website — but web_search exists precisely for
    # this. Run the search it dodged and make it answer from results.
    _memory_recall_turn = (
        bt.identity_request_kind(_detect_msg) in {
            "shared_recall", "self_memory", "evolution", "origin",
        }
        or bool(re.search(
            r"\b(?:remember|recall|what did you do|how was your day)\b",
            _detect_msg,
            re.I,
        ))
    )
    if (bt.detect_web_refusal(content) and not repairs.web_refusal
            and not _memory_recall_turn):
        repairs.web_refusal = True
        print("   [WARN] model claimed no live access — forcing web_search")
        _q = _detect_msg.strip()[:160]
        # A bare follow-up ("tell me the latest") carries no subject —
        # borrow it from the previous user turn.
        if len(re.findall(r"[a-z0-9]{3,}", _q.lower())) < 3:
            _prev_users = [m.get("content", "") for m in conversation_messages
                           if m.get("role") == "user" and isinstance(m.get("content"), str)]
            if len(_prev_users) >= 2:
                _q = f"{_prev_users[-2].strip()[:120]} {_q}".strip()
        search_result = bt.execute_tool("web_search", {"query": _q})
        conversation_messages.append({
            "role": "assistant",
            "content": "Let me actually look that up.",
            "tool_calls": [{"id": "forced", "type": "function", "function": {"name": "web_search", "arguments": json.dumps({"query": _q})}}]
        })
        conversation_messages.append({"role": "tool", "tool_call_id": "forced", "name": "web_search", "content": search_result})
        conversation_messages.append({
            "role": "user",
            "content": ("[Those are LIVE web results you just fetched yourself. Answer "
                        "the question directly from them. Do NOT say you lack live or "
                        "real-time access, and do NOT tell the user to check a website.]")
        })
        return True, pending

    # The model disowned the calendar it actually maintains ("I don't
    # have a persistent calendar", "read-only access", "add it manually
    # in your calendar app"). Load the REAL calendar and make him answer
    # from it — and, if Alex asked for a change, edit it with his tools.
    if (bt.ENHANCED_TOOLS_AVAILABLE and not repairs.calendar_denial
            and bt.detect_calendar_denial(content)
            and bt._CALENDAR_TOPIC_RE.search(last_user_message or "")):
        repairs.calendar_denial = True
        print("   [WARN] model disowned the calendar — loading the real one")
        _cal_user = user_name or "Alex"
        _cal_args = {"user_name": _cal_user, "hours_ahead": 24 * 365}
        cal_result = bt.execute_tool("get_upcoming_reminders", _cal_args)
        conversation_messages.append({
            "role": "assistant",
            "content": "Let me check the calendar I keep for you.",
            "tool_calls": [{"id": "calforce", "type": "function",
                            "function": {"name": "get_upcoming_reminders",
                                         "arguments": json.dumps(_cal_args)}}]
        })
        conversation_messages.append({"role": "tool", "tool_call_id": "calforce",
                                      "name": "get_upcoming_reminders", "content": cal_result})
        conversation_messages.append({
            "role": "user",
            "content": (
                "[Those are the entries from Alex's ACTUAL household calendar, which "
                "you DO maintain. You are NOT read-only and this is NOT an external "
                "app — you can add, reschedule, and cancel events yourself with your "
                "reminder tools. Answer from these entries. If Alex asked you to "
                "change one (for example, end a class/course on a date), call "
                "reschedule_reminder now with that event's title_query and the new "
                "fields (until=<date> to end a repeat). Never say you don't have a "
                "calendar, that it's read-only, or that Alex must do it manually.]"
            ),
        })
        pending = "reschedule_reminder" if bt._user_asked_calendar_edit(last_user_message) else None
        return True, pending

    # Check if model is hallucinating search results
    if bt.detect_hallucinated_search(content):
        print("   [WARN]  AI IS HALLUCINATING - forcing search")
        search_query = last_user_message.replace("search for", "").strip()[:100]
        search_result = bt.execute_tool("web_search", {"query": search_query})
        conversation_messages.append({
            "role": "assistant",
            "content": "Let me search for that.",
            "tool_calls": [{"id": "forced", "type": "function", "function": {"name": "web_search", "arguments": json.dumps({"query": search_query})}}]
        })
        conversation_messages.append({"role": "tool", "tool_call_id": "forced", "name": "web_search", "content": search_result})
        return True, pending

    # Check if model is claiming to have performed an action it
    # didn't actually call a tool for ("I sent the email", "I turned
    # off the lights", etc.). Stops the worst class of confabulation:
    # user thinks an email was sent when nothing happened.
    hallucinated_tool = bt.detect_hallucinated_action(content)
    # A completed email_snapshot earlier in this turn makes later
    # "sent the photo" / "took a picture" wording TRUE — bt.re-forcing
    # send_gmail would mail a duplicate without the photo.
    if hallucinated_tool in ("email_snapshot", "send_gmail",
                             "reply_gmail", "capture_camera") and any(
            m.get("role") == "tool" and m.get("name") == "email_snapshot"
            for m in conversation_messages):
        hallucinated_tool = None
    if hallucinated_tool and not force_tool and repairs.retried_tool:
        # The forced call declined to do this a moment ago, so the claim is
        # invented, and the retry is no second chance to act. Judged sentence
        # by sentence, as the reminder claims are: the retry was told to say
        # the mail hasn't gone, and "I haven't sent it yet — what should the
        # email say?" matched on "sent it" and was scrubbed to "To be clear —
        # I didn't actually send or do anything just now. What would you
        # like to know?" (S4 final review). A denial or a question is not a
        # claim. What a request leaves beside a claim still reads as done
        # ("Sure!"), so there the honest line replaces it all.
        _kept, _claimed = _claim_sentences(
            content, bt._ACTION_CLAIM_PATTERNS.get(hallucinated_tool))
        if not _claimed:
            hallucinated_tool = None
        else:
            from blue.server.turn_completion import _substantive
            print(f"   [WARN] retry after a failed forced {repairs.retried_tool} "
                  f"claims {hallucinated_tool} ({_claimed[0][:80]!r}) — not shipping that")
            if (_substantive(_kept)
                    and not bt._user_requested_action(hallucinated_tool,
                                                      last_user_message)):
                response["choices"][0]["message"]["content"] = _kept
            else:
                _replace_reply(response, _forced_tool_honest_line(repairs.retried_tool))
            return False, None
    if hallucinated_tool and not force_tool:
        # The force-retry below turns the claim into a REAL action —
        # only right when the user actually asked for one. A claim
        # nobody asked for ("I sent the introduction email to the
        # class", 2026-07-09) must be regenerated, and if the model
        # insists, scrubbed — NEVER executed. A reminder may have been
        # asked for a turn earlier: "before class", answering "When
        # should I remind you?", has no reminder word of its own.
        if not (bt._user_requested_action(hallucinated_tool, last_user_message)
                or (hallucinated_tool == "create_reminder"
                    and _answers_a_reminder_offer(conversation_messages,
                                                  last_user_message))):
            if repairs.phantom_claim:
                print(f"   [WARN] AI still claiming {hallucinated_tool} nobody asked for — scrubbing the claim")
                cleaned = bt._scrub_action_claim_sentences(content, hallucinated_tool)
                response["choices"][0]["message"]["content"] = cleaned
                if bt._turn_vision("_last_vision_image_paths") and cleaned:
                    bt._save_visual_observation(cleaned, observer=bt._active_chat_robot())
                return False, None
            repairs.phantom_claim = True
            print(f"   [WARN] AI claimed {hallucinated_tool} nobody asked for — regenerating, NOT executing")
            conversation_messages.append({
                "role": "user",
                "content": (
                    "[Correction: you claimed you performed an action, but the "
                    "user did not ask for any such action and no tool was called. "
                    "Nothing was sent or done. Do NOT perform or claim any "
                    "action. Just answer the user's actual question directly: "
                    f"\"{(last_user_message or '').strip()[:300]}\"]"
                ),
            })
            return True, pending
        print(f"   [WARN] AI claimed to {hallucinated_tool} but no tool called — forcing retry")
        # Replace the lying response with a marker that tells the
        # next iteration "you said you did this, now actually do it"
        # via a forced tool call. The carryover variable survives the
        # loop's `force_tool = None` reset AND the no-tools cap.
        conversation_messages.append({
            "role": "user",
            "content": (
                f"Wait — you said you performed that action, but you "
                f"didn't actually call any tool. Use the {hallucinated_tool} "
                f"tool now to actually do it. Get "
                + _CLAIM_DETAILS.get(hallucinated_tool,
                                     "the recipient, subject, and body")
                + " from the recent conversation."
            ),
        })
        pending = hallucinated_tool
        return True, pending

    # Detect if model is denying tool capabilities after tools succeeded
    if iteration > 1:
        content_lower = content.lower()
        denial_phrases = [
            "can't access", "cannot access", "don't have access",
            "unable to access", "can't browse", "cannot browse",
        ]
        is_denial = any(phrase in content_lower for phrase in denial_phrases)

        if is_denial:
            print(f"   [FIX] Model denying tool capabilities - forcing acknowledgment")
            # Find the most recent tool result
            last_tool_result = None
            last_tool_name = None
            for msg in reversed(conversation_messages):
                if msg.get("role") == "tool":
                    last_tool_result = msg.get("content", "")
                    last_tool_name = msg.get("name", "")
                    break

            if last_tool_result and last_tool_name:
                conversation_messages.append({
                    "role": "user",
                    "content": (
                        f"The {last_tool_name} tool already completed successfully. "
                        f"Results: {last_tool_result[:500]}\n\n"
                        f"Use these results to answer. Do not say you can't access anything."
                    )
                })
                print(f"   [RETRY] Added correction for {last_tool_name}")
                return True, pending

    # Auto-save visual observation if this response was about an image
    content = assistant_message.get("content", "")
    if bt._turn_vision("_last_vision_image_paths") and content:
        bt._save_visual_observation(content, observer=bt._active_chat_robot())

    print("[OK] Response complete (no tool calls)")
    return False, None


# ================================================================================
# A TOOL CALL WRITTEN AS TEXT
# ================================================================================
# The calls that put a tool's result into words offer no tools: the fast
# path's one call, and the loop's last. The model still writes a call into
# its text when it wants another lookup, and nothing read those words as a
# call. On 2026-10-05 (harness, longform_reading_report[1]) the fast path
# searched the library for "follow the specific requirements of the
# assignment as stated in the syllabus", and the call that was to answer from
# the result came back as nothing but
#   <tool_call><function=search_documents><parameter=query>reading report
#   requirements assignment instructions format DH399</parameter>…</tool_call>
# which was shown, and would have been spoken, stored and journaled. On 08-29
# (conversation_log 9392) a browse was answered with a written web_search.
# The loop's repair above only ever saw the reply to a call that offered
# tools. settle_written_call sees every reply process_with_tools returns:
#   a read-only lookup the turn may make, when no written call has run yet:
#       run it once, then one call to answer from its result;
#   anything else (a send, a reminder, a lookup the turn may not make or has
#       made already): one regeneration with a note that nothing was run;
#   words that still hold a call: the words without it, or one honest
#       sentence.
# Neither call offers tools, and each sends reasoning_effort "none" when the
# turn sends one at all (the chat page does; Panel keeps the model default).
# A write is never run from here: the model asked for it where no tools were
# offered, and nothing has judged that the user wanted it (the claimed-action
# lessons above).

# Read-only lookups a written call may run: nothing that sends, saves, moves,
# plays, takes a picture or opens the inbox.
LOOKUP_TOOLS = frozenset({
    "search_documents", "web_search", "browse_website",
    "search_scholar", "get_paper", "read_paper",
    "get_weather", "get_local_time", "get_sunrise_sunset",
    "get_upcoming_reminders", "list_files", "read_file", "get_file_info",
    "search_notes", "get_tasks", "check_timers", "list_contacts",
    "find_contact", "who_do_i_know", "recall_visual_memory",
    # Who may read is decided in its handler (code_reader.permission), on
    # this path as on every other.
    "read_own_code",
})

# A code read usually wants a second look: a search names the function, the
# next read shows it. After a pass whose only calls read Blue's code, one
# more pass offers that tool alone before the answer — and nothing else, so
# no other tool rides along on code he has just read.
CODE_TOOL = "read_own_code"
_CODE_FOLLOWUPS = 1
_CODE_FOLLOWUP_NOTE = (
    "[If you need to see more of your code to answer — the function a search "
    "found, the rest of a range — call read_own_code once more. Otherwise "
    "answer the user now from what you read.]")

WRITTEN_LOOKUP_GAVE_UP = "I couldn't finish looking that up — want me to try again?"


def _may_run_written(name, *, force_tool, retried_tool, tools_offered=True) -> bool:
    """May the loop run a call the model wrote out? Only on a pass that
    offered tools: a question about Blue himself is answered without them,
    and a written web_search there was run anyway. Then a lookup, or the
    tool this pass forced (the selector judged the request), or the one the
    retry after a forced call offered again (never mail: that retry offers
    no tools). Nothing else: bt._user_requested_action takes any tool it has
    no words for as asked, so with it a written control_lights,
    auto_reply_emails or write_file ran on "what do you make of this book
    about memory?", and create_reminder on the "book" in it."""
    if not tools_offered:
        return False
    if name in LOOKUP_TOOLS or name == force_tool:
        return True
    return name == retried_tool and name not in _OUTWARD_TOOLS


# Arguments a written call never carries into the tool: read_paper's "save"
# files the article into Alex's library, a write the model asked for in words.
_WRITTEN_ARGS_DROPPED = {"read_paper": frozenset({"save"})}
_SCHEMA_TYPES = {"integer": int, "number": (int, float), "boolean": bool,
                 "array": list, "object": dict}


def _written_args(name, args):
    """A written call's arguments as the tool's schema types them.

    The Qwen form writes every value as text, and LM Studio's parser, which
    types them for a real call, never saw these: "3" for max_results, and
    "false" for a flag, which the tool's bool() reads as true. A value that
    does not read as its type is left out, so the tool uses its default."""
    props = next((((t.get("function") or {}).get("parameters") or {})
                  .get("properties") or {}
                  for t in bt.TOOLS
                  if (t.get("function") or {}).get("name") == name), {})
    dropped = _WRITTEN_ARGS_DROPPED.get(name, ())
    out = {}
    for key, value in (args or {}).items():
        if key in dropped:
            continue
        want = _SCHEMA_TYPES.get((props.get(key) or {}).get("type"))
        if want and isinstance(value, str):
            try:
                value = json.loads(value.strip().lower() if want is bool
                                   else value.strip())
            except ValueError:
                continue
            if not isinstance(value, want) or (want is not bool
                                               and isinstance(value, bool)):
                continue
        out[key] = value
    return out


def _turn_calls(conversation_messages):
    """(id, name, args) for each call made so far this turn."""
    for m in conversation_messages:
        if m.get("role") != "assistant":
            continue
        for call in m.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            fn = call.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except (TypeError, ValueError):
                args = None
            yield call.get("id"), fn.get("name"), args


def _claims_the_write(text, tool) -> bool:
    """Do these words say `tool`'s work was done?"""
    return bool(_retry_claims(text, tool)[1]
                or _claim_sentences(text, bt._ACTION_CLAIM_PATTERNS.get(tool))[1])


def _written_call_fallback(*candidates):
    """(reply, templated) for words that still hold a written call: the
    first candidate that says something once its calls are cut, else one
    honest sentence. A write's sentence says what was not done."""
    from blue.server.turn_completion import _substantive
    name = next((call.name for words in candidates
                 for call in written_tool_calls(words) if call.name), "")
    write = bool(name) and name not in LOOKUP_TOOLS and _known_tool(name)
    for words in candidates:
        kept = strip_tool_markup(words or "")
        if _substantive(kept) and not (write and _claims_the_write(kept, name)):
            return kept, False
    if write:
        return _forced_tool_honest_line(name), True
    return WRITTEN_LOOKUP_GAVE_UP, True


def written_call_fallback(*candidates) -> str:
    """The reply for words that still hold a tool call written as text
    (turn_completion.finish's backstop)."""
    return _written_call_fallback(*candidates)[0]


def settle_written_call(response, conversation_messages, *, tools_allowed,
                        user_name="", on_token=None, thinking=None):
    """The reply process_with_tools returns, never a tool call written as text.

    `tools_allowed` is the turn's policy: False where the turn answers
    without tools (a greeting, a question about Blue himself). Returns the
    response to send: `response` itself, edited or not, or the answer to a
    lookup run here. `conversation_messages` is appended to in place.
    """
    if not isinstance(response, dict) or response.get("blue_error"):
        return response
    text = _reply_text(response)
    calls = written_tool_calls(text)
    if not calls:
        return response
    call = next((c for c in calls if c.name), None)
    name = call.name if call else ""
    args = _written_args(name, call.args) if call else {}
    kid = (user_name or "").strip() in bt._CHAT_ONLY_USERS
    ran = list(_turn_calls(conversation_messages))
    write = False
    if (call and call.complete and name in LOOKUP_TOOLS and _known_tool(name)
            and tools_allowed and not (kid and name in bt._KID_BLOCKED_TOOLS)
            and not _missing_required_args(name, args)
            and not any(cid in ("leaked", "written") for cid, _n, _a in ran)
            and not any(n == name and a == args for _c, n, a in ran)):
        print(f"   [WRITTEN-CALL] {name} written as text where no tools were "
              f"offered — running it once")
        result = bt.execute_tool(name, args)
        conversation_messages.append({
            "role": "assistant", "content": "",
            "tool_calls": [{"id": "written", "type": "function",
                            "function": {"name": name,
                                         "arguments": json.dumps(args)}}]})
        conversation_messages.append({"role": "tool", "tool_call_id": "written",
                                      "name": name, "content": result})
        note = ("[Answer the user's message now from the tool results above, "
                "in plain words. No more tools: do not write a tool call.]")
    else:
        write = bool(name) and name not in LOOKUP_TOOLS and _known_tool(name)
        undone = (_FORCED_TOOL_UNDONE.get(name, "nothing was done") if write
                  else "nothing new was looked up")
        print(f"   [WRITTEN-CALL] {name or 'a tool call'} written as text — not "
              f"run; answering again without tools")
        note = (f"[A tool call you wrote out as text was not run, so {undone}. "
                "Answer the user's message now in plain words, from what is "
                "already above. Do not write a tool call, and do not say "
                "anything was done.]")
    conversation_messages.append({"role": "user", "content": note})
    again = bt.call_lm_studio(conversation_messages, include_tools=False,
                              force_tool=None, iteration=2, on_token=on_token,
                              thinking=THINK_OFF if thinking else None)
    words = _reply_text(again) if again else ""
    if words and not has_tool_markup(words) and not (
            write and _claims_the_write(words, name)):
        return again
    print("   [WRITTEN-CALL] still no answer in words — cutting the call out")
    reply, templated = _written_call_fallback(words, text)
    _replace_reply(response, reply)
    if not templated:
        response.pop("blue_templated", None)
    return response


def run_tool_loop(_detect_msg, _identity_kind, conversation_messages,
                  improved_force_tool, improved_tool_args, is_greeting,
                  last_user_message, max_iterations, on_token, user_name,
                  pending_force_tool=None, *, thinking=None, reply_cap=None,
                  spoken=False, reminder_pick=None):
    """Offer the tools, run what the model asks for, then make it answer.

    `thinking` is the turn's decision, passed to every call of the loop.

    `spoken` means the reply will be read aloud: a library read the model
    asked for is credited as direct_execute's is (source_credit_note).

    `reply_cap` is a short message's cap on the visible reply
    (blue/server/reply_budget.py). It goes to the first call when no tool is
    forced — the one that answers the message itself. After a tool has run,
    the answer is what the tool brought back, and a retry is a repair.

    `reminder_pick` is the time picked for a forced create_reminder whose
    request named none (bluetools._pin_reminder_time): the fallback sets it
    if the forced call writes words instead.

    Returns a finished response, or None if the loop ran out of iterations
    without producing one (the caller supplies the fallback, as before).

    The loop-carried state was initialised above the loop when this was
    inline; it is initialised here now. `iteration` in particular is
    incremented on entry, so it has to exist first.
    """
    iteration = 0
    _conversational_turn = False
    repairs = _ReplyRepairs()
    code_followups = _CODE_FOLLOWUPS
    last_ran = []           # the tools the previous pass ran, in order
    while iteration < max_iterations:
        iteration += 1
        print(f"\n[ITER] Iteration {iteration}")

        force_tool = None
        code_followup = False

        # ITERATION 1: Force correct tool based on clear intent
        if iteration == 1:
            if improved_force_tool:
                force_tool = improved_force_tool
                print(f"   [FORCE] Using tool from priority detection: {force_tool}")
            elif is_greeting:
                print("   [SKIP] Greeting detected - no tool needed")
                force_tool = None
                # A greeting is a conversational turn too: "do you want to
                # say hello to everyone?" was offered all 54 schemas, ~19.7k
                # prompt tokens against ~13k with the reflex set.
                _conversational_turn = True
            else:
                print("   [ALLOW] No clear tool intent - letting model decide")
                # Let it decide from the reflex set rather than all 53
                # schemas: they render after the system message and so are
                # re-prefilled every turn (~2.4s). A tool outside the set
                # that the model wanted is recovered by the hallucinated
                # action check below, which forces it on a retry.
                _conversational_turn = True

        # Carry over a force_tool set by the previous iteration's hallucination
        # detector — this MUST run with tools enabled, otherwise the retry is
        # pointless. Bypasses the no-tools cap below.
        retry_tool = None
        if pending_force_tool:
            force_tool = pending_force_tool
            pending_force_tool = None
            print(f"   [HALLUCINATION-RETRY] Forcing {force_tool} with tools enabled")
        # A forced call wrote words instead of calling: one more try, where
        # words are a fair answer (_forced_call_failed queued it).
        elif repairs.forced_retry:
            retry_tool = repairs.retried_tool = repairs.forced_retry
            repairs.forced_retry = None
            print(f"   [FORCE-RETRY] {retry_tool} not called — asking once more"
                  + (" without tools" if retry_tool in _OUTWARD_TOOLS
                     else " with tool_choice auto"))
        # The last pass only read Blue's code: one more read may follow
        # (search, then the function it found) before he answers.
        elif (iteration >= 2 and iteration < max_iterations and code_followups
                and last_ran and all(name == CODE_TOOL for name in last_ran)):
            code_followups -= 1
            code_followup = True
            print("   [CODE] offering one more read of his code before the answer")
        # After iteration 1, force text-only responses (no tools) to avoid
        # extra LLM round-trips — UNLESS we'bt.re retrying a hallucinated action,
        # in which case the whole point is to actually call the tool.
        elif iteration >= 2:
            print(f"   [LIMIT] Iteration {iteration} - forcing response without tools")
            conversation_messages.append({
                "role": "user",
                "content": "[Respond now using the tool results above. No more tool calls.]"
            })
            # After a call the model wrote out as text and the loop ran, the
            # answer does not think, as settle_written_call's does not: the
            # harness's written search came from a reply that thought.
            response = bt.call_lm_studio(
                conversation_messages, include_tools=False, force_tool=None,
                iteration=iteration, on_token=on_token,
                thinking=(THINK_OFF if thinking and repairs.leaked_tool
                          else thinking))
            if not response:
                # Tools ran this turn; say which, since the answer is lost.
                _ran = sorted({
                    (call.get("function") or {}).get("name") or "tool"
                    for m in conversation_messages
                    for call in (m.get("tool_calls") or [])
                    if isinstance(call, dict)
                })
                return bt.model_unavailable_reply(
                    bt._active_chat_robot(), user_name,
                    tool_ran=", ".join(_ran) or None)
            return response

        if retry_tool:
            _offer = retry_tool not in _OUTWARD_TOOLS
            _offered = _offer
            # A retry, so no reasoning, as for the guards' regenerations. On a
            # note or document it also has the forced call's 8,192-token
            # room, and reasoning there is out of reach of the prose stop.
            response = bt.call_lm_studio(
                conversation_messages,
                include_tools=_offer,
                force_tool=retry_tool if _offer else None,
                iteration=iteration,
                on_token=on_token,
                force_choice="auto",
                thinking=THINK_OFF if thinking else None,
            )
        elif code_followup:
            # read_own_code alone, and words are a fair answer: this call is
            # the reply when the model has read enough.
            _offered = True
            response = bt.call_lm_studio(
                conversation_messages,
                include_tools=True,
                force_tool=CODE_TOOL,
                iteration=iteration,
                on_token=on_token,
                force_choice="auto",
                thinking=thinking,
            )
        else:
            _include_tools = _offered = not (_identity_kind and not force_tool)
            if not _include_tools and iteration == 1:
                print("   [IDENTITY] Self/continuity question — answering from prompt state without tools")
            response = bt.call_lm_studio(
                conversation_messages,
                include_tools=_include_tools,
                force_tool=force_tool,
                iteration=iteration,
                on_token=on_token,
                tool_scope=("reflex" if _conversational_turn and not force_tool
                            else "full"),
                thinking=thinking,
                reply_cap=(reply_cap if iteration == 1 and not force_tool
                           else None),
            )

        if not response:
            return bt.model_unavailable_reply(bt._active_chat_robot(), user_name)

        # A malformed reply must degrade, not raise. LM Studio can answer with
        # {"error": ...} or an empty choices list — an unloaded model, a
        # context overflow that survived the retrim, a template rejection. The
        # bare subscript here turned all of those into an IndexError that
        # escaped to a 500, which is precisely the path that makes Ohbot say
        # "I'm having trouble connecting" instead of anything useful.
        assistant_message = None
        if isinstance(response, dict):
            choices = response.get("choices")
            if isinstance(choices, list) and choices:
                first = choices[0]
                if isinstance(first, dict) and isinstance(first.get("message"), dict):
                    assistant_message = first["message"]
        if assistant_message is None:
            bt.log.error(f"[LLM] Unusable response shape: {str(response)[:300]}")
            return {"choices": [{"message": {
                "role": "assistant",
                "content": "Sorry — my language model returned something I "
                           "couldn't read. Could you say that again?",
            }}]}
        tool_calls = assistant_message.get("tool_calls", [])

        if not tool_calls:
            retry, pending_force_tool = _judge_untooled_reply(
                response, assistant_message, repairs,
                iteration=iteration, force_tool=force_tool,
                conversation_messages=conversation_messages,
                improved_force_tool=improved_force_tool,
                improved_tool_args=improved_tool_args,
                _detect_msg=_detect_msg,
                last_user_message=last_user_message,
                user_name=user_name,
                tools_offered=_offered,
                reminder_pick=reminder_pick)
            if retry:
                continue
            return response

        print(f"[TOOL] Model requested {len(tool_calls)} tool call(s)")

        # A call cut off by the token cap has truncated JSON arguments —
        # half a document, half an email. Running it would save or send the
        # fragment; parsing it used to raise straight to a 500.
        if (response.get("choices") or [{}])[0].get("finish_reason") == "length":
            print("   [LLM] tool call cut off at the length limit — not running it")
            return {"choices": [{"message": {"role": "assistant", "content": (
                "[System: that was cut off at the length limit before it could "
                "be saved or sent. Nothing was done — ask for a shorter version "
                "or in parts.]")}, "finish_reason": "length"}],
                "blue_error": "length"}

        # Check if model is using tools when it shouldn't
        if is_greeting and not force_tool:
            print(f"   [WARN] Model called tool for greeting/casual chat - this is unnecessary!")
            # Let it proceed but warn in logs

        conversation_messages.append(assistant_message)

        read_library = False
        last_ran = []
        for tool_call in tool_calls:
            function_name = tool_call["function"]["name"]
            last_ran.append(function_name)
            try:
                function_args = json.loads(tool_call["function"]["arguments"] or "{}")
            except (ValueError, TypeError) as exc:
                bt.log.warning(f"[TOOL] unreadable {function_name} arguments: {exc}")
                conversation_messages.append({
                    "role": "tool", "tool_call_id": tool_call["id"],
                    "name": function_name,
                    "content": json.dumps({"success": False, "error":
                        "The call's arguments were not valid JSON; nothing was run."}),
                })
                continue
            if function_name == "create_reminder":
                function_args = _reminder_day_now(function_args, reminder_pick)
            tool_result = bt.execute_tool(function_name, function_args)
            conversation_messages.append({
                "role": "tool",
                "tool_call_id": tool_call["id"],
                "name": function_name,
                "content": tool_result
            })
            read_library = read_library or (
                function_name == "search_documents"
                and bt._document_search_succeeded(tool_result))

            # Gmail operation reminders (prevents confusing read/reply/send)
            _gmail_reminders = {
                "read_gmail": "[You just READ emails. Summarize what you found. Don't say you replied or sent.]",
                "reply_gmail": "[You just REPLIED to emails. Confirm what you did.]",
                "send_gmail": "[You just SENT an email. Confirm what you did.]",
            }
            if function_name in _gmail_reminders:
                try:
                    result_data = json.loads(tool_result)
                    if result_data.get("success"):
                        reminder = _gmail_reminders[function_name]
                        # Fanmail: add personalized reply hint
                        if function_name == "read_gmail" and "fanmail" in str(function_args).lower() and result_data.get("emails"):
                            reminder += " Compose a personalized reply referencing specific details from their message."
                        conversation_messages.append({"role": "user", "content": reminder})
                except Exception:
                    _swallowed()

        if (iteration == 1 and code_followups and iteration < max_iterations - 1
                and last_ran and all(name == CODE_TOOL for name in last_ran)):
            conversation_messages.append({"role": "user",
                                          "content": _CODE_FOLLOWUP_NOTE})
        elif iteration == 1:
            # A read the model asked for ("isnt there another reading too?",
            # 10120) is credited as the fast path's is.
            credit = (" " + source_credit_note(
                last_user_message, conversation_messages, spoken=spoken)
                if read_library else "")
            conversation_messages.append({
                "role": "user",
                "content": ("[Answer the user naturally using the tool results "
                            f"above. Do not call more tools.{credit}]")
            })

        # CRITICAL FIX: After executing all tools, loop back to get the model's response to the tool results
        # Without this continue, the code falls through to the error return statement below
        continue
    return None
