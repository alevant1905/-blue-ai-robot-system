"""A short message gets a short reply: the length follows the user's turn.

Run with: python -m pytest test_reply_budget.py

Live after 09-27 the median chat reply was 196 words, and 21 of 29 turns
without an attachment ran over 100 ("Is autoGPT a type of harness" -> 253).
On the 10-05 harness 20 of 98 turns of twelve words or fewer got more than
100 words, every one a turn that thought first: "what could go wrong?" 391,
"would you do it differently?" 392, "keep going" 618. A message of twelve
words or fewer that asks for nothing long now has its visible reply capped
(220 tokens typed, 120 spoken, the reasoning allowance on top), and a typed
question gets a short-message note beside its words.

The phrases are the 10-05 harness turns and real turns (conversation_log ids
where they are Alex's own words).

SAFETY: execute_tool and both model transports are stubbed (the chat fixture
from test_chat_pipeline); requests.post is replaced where the stream is
exercised. No request leaves for LM Studio.
"""

import json

import pytest

import bluetools as bt
from blue.server import runaway
from blue.server.reply_budget import (ACK_TURN_NOTE, GREETING_TURN_NOTE,
                                      IDEA_REPLY_TOKENS, IDEA_TURN_NOTE,
                                      SHORT_TURN_NOTE, SOCIAL_TURN_NOTE,
                                      SPOKEN_REPLY_TOKENS, TYPED_REPLY_TOKENS,
                                      reply_budget,
                                      short_turn_note, social_kind, turn_kind,
                                      visible_chars)
from blue.server.thinking import THINK_OFF, THINK_ON, THINKING_ALLOWANCE_TOKENS
from test_chat_pipeline import chat, reply_of  # noqa: F401  (fixture)


# --------------------------------------------------------------------------
# The decision
# --------------------------------------------------------------------------

CAPPED = [
    # the harness's long replies to short questions
    ("what could go wrong?", {}),
    ("would you do it differently?", {}),
    ("explain what an AI agent is in simple terms", {}),
    ("give me an example from everyday life", {}),
    ("do you ever disagree with me?", {}),
    ("ok, push back on something I've said today", {}),
    ("what's something you're curious about lately?", {}),
    ("Is autoGPT a type of harness", {}),                     # 10057
    # short already, and kept so
    ("hi blue", {}),
    ("where are you right now?", {}),
    ("what did I say I was using it for?", {}),
    ("its not lab 5", {}),                                    # 10021
    # words that only look like a request for length
    ("let's go on a walk later", {}),
    ("what's going on?", {}),
    ("i plan to grade tonight", {}),
]

SPOKEN = [
    ("how are you different from chat gpt?", {"voice": True}),
    ("tell everyone a bit about yourself", {"voice": True}),
    ("what's your favorite music?", {"voice": True}),
]

UNCAPPED = [
    # more of what was just said
    ("go on", {}), ("keep going", {}), ("tell me more", {}),
    ("cool. can you tell us more about that?", {}),
    ("what else?", {}), ("please go on", {}), ("continue", {}),
    ("try again, simpler", {}),
    ("say that again", {"voice": True}),
    # depth asked for in so many words
    ("explain agents in detail", {}),
    ("walk me through it", {}),
    ("go deeper on the second one", {}),
    ("break it down for me", {}),
    # something long by name
    ("write me a letter to the dean", {}),
    ("draft an email to Stella about friday", {}),
    ("summarize the chapter", {}),
    ("make a list of the readings", {}),
    ("I'd like a lesson plan for friday", {}),
    ("can you tell me a story about a dog", {"voice": True}),
    ("give me 5 examples", {}),
    ("three ideas for the lab", {}),
    ("read me the email from Sara", {}),
    # recall of something long he said: <earlier_answers> comes back whole
    ("what were those ideas?", {}),
    ("what were the lab ideas you gave me last night?", {}),
    ("what did we talk about yesterday?", {}),
    ("do you remember what we talked about with autogpt?", {}),
    # an article, a document, an image
    ("what do you think of this https://www.theguardian.com/technology/2026/"
     "sep/15/syd-barrett-ai", {}),
    ("what do you make of these notes?", {"has_attachment": True}),
    # the caller's own sign: "sure" after "want me to draft it?"
    ("sure", {"depth_cue": True}),
    # not a short message
    ("i'm thinking of having my DH399 students build an agent that reads the "
     "news and emails them a digest", {}),
]


@pytest.mark.parametrize("text,kwargs", CAPPED)
def test_a_short_message_gets_the_typed_cap(text, kwargs):
    assert reply_budget(text, **kwargs) == TYPED_REPLY_TOKENS


@pytest.mark.parametrize("text,kwargs", SPOKEN)
def test_a_spoken_one_gets_the_spoken_cap(text, kwargs):
    assert reply_budget(text, **kwargs) == SPOKEN_REPLY_TOKENS


@pytest.mark.parametrize("text,kwargs", UNCAPPED)
def test_asking_for_length_lifts_the_cap(text, kwargs):
    assert reply_budget(text, **kwargs) is None


# Real turns, conversation_log ids, whose logged replies were the work
# itself: capped at 220 tokens they were cut off.
ASKS_FOR_AN_ANALYSIS = [
    "I want u to analyze his encyclical and assess it",                 # 3214
    "discuss the blue project in relation to sofie lachapelle's book",   # 5198
    "Great. Deepen the analysis using Alex’s published work",            # 5208
    "revise your analysis of the similarities between them now",         # 5202
    "explain this further by distinguishing between dialectical and "
    "formal logic",                                                      # 6046
    "yes a longer one",                                                  # 5838
    "can I have the fuller version",
]


@pytest.mark.parametrize("text", ASKS_FOR_AN_ANALYSIS)
def test_asking_for_an_analysis_lifts_the_cap(text):
    assert reply_budget(text) is None


@pytest.mark.parametrize("text", [
    "What’s your assessment of the bill?",                               # 3220
    "how does her critique of ai affect your self-understanding",        # 7721
    "For real, tell me what you guys discussed.",                        # 7661
])
def test_the_nouns_of_an_analysis_stay_capped(text):
    """The verbs ask for one; "what's your assessment?" asks an opinion."""
    assert reply_budget(text) == TYPED_REPLY_TOKENS


TRANSCRIPT_OFFER = ("I can't save documents to your library directly. However, I "
                    "can paste the full transcript here so you can copy and save "
                    "it wherever you like. Want me to do that?")
MENU_OFFER = ("It simply lists them under the July 9 slot.\n\nWould you like me "
              "to:\n1. Draft a standard critical reading report for Terranova "
              "based on common academic structures?\n2. Look at previous "
              "examples if they exist in our focused documents?\n3. Summarize "
              "Terranova’s key arguments first, so you can decide on the "
              "structure?")
LONGER_OFFER = ("I don’t have subjective experience or feelings. If you’d like "
                "the longer academic version of my origins and design, I’ve got "
                "that documented too.")
SYLLABUS_OFFER = ("The focus on \"non-representational\" media makes it very "
                  "relevant.\nWould you like to dive into the syllabus to see "
                  "what we’re covering this week?")
CHANGELOG_OFFER = ("One thing worth noting — it's now a platform. If you want, I "
                   "can pull the changelog and see if any of those newer pieces "
                   "are relevant to your digest setup.")
LACHAPELLE_OFFER = ("Both approaches suggest that understanding the trick "
                    "matters.\n\nWould you like me to dig deeper into any "
                    "specific aspect of Lachapelle’s argument?")


@pytest.mark.parametrize("text,prev", [
    ("Yeah, okay.", TRANSCRIPT_OFFER),        # 5544: 7,595 characters logged
    ("1", MENU_OFFER),                        # 5356: 3,460
    ("the first one", MENU_OFFER),
    ("yes a longer one", LONGER_OFFER),       # 5838: 2,671
    ("Yeah sure do that.", SYLLABUS_OFFER),   # 1981: 1,499
    ("Surely", CHANGELOG_OFFER),              # 10063: 1,988
    ("Let's go.", LACHAPELLE_OFFER),          # 5262: 1,184
    ("thanks, go ahead", TRANSCRIPT_OFFER),
    ("Lift the focus", "If you want me to rewrite *I’m Blue: Lada Dee Lada "
     "Da* using all 61 documents, say “lift the focus” and I’ll switch to the "
     "full library. Otherwise I can keep working within the current scope."),
    # 6236: 7,604
])
def test_a_go_ahead_for_what_he_offered_lifts_the_cap(text, prev):
    """Its answer is the work. thinking.offer_accepted misses most of these,
    and there a miss only meant no reasoning; here it cut the work off."""
    assert reply_budget(text, prev_reply=prev) is None


@pytest.mark.parametrize("text,prev", [
    # turned down, or something else asked
    ("no thanks", TRANSCRIPT_OFFER),
    ("not now", TRANSCRIPT_OFFER),
    ("Okay sounds good thanks", TRANSCRIPT_OFFER),                       # 3774
    ("Great job, thanks.", TRANSCRIPT_OFFER),                            # 6114
    ("ok, what about cats?", TRANSCRIPT_OFFER),
    ("That's incorrect.", TRANSCRIPT_OFFER),                             # 2575
    ("Can you hear me OK.", TRANSCRIPT_OFFER),                           # 30
    ("introduce yourself to the class", "Want me to adjust the tone or "
     "focus for your class?"),                                           # 5434
    ("You keep repeating yourself.", TRANSCRIPT_OFFER),                  # 1899
    # no offer to take up
    ("sure", "Cloudy, 12 degrees."),
    ("Yeah, okay.", "What would you like to do?"),
    ("cool", "Three things could go wrong:\n1. Keys leak.\n2. Rate limits."),
])
def test_anything_else_after_an_offer_stays_capped(text, prev):
    assert reply_budget(text, prev_reply=prev) == TYPED_REPLY_TOKENS


def test_a_pick_from_a_list_lifts_the_cap_without_an_offer():
    prev = "Three things could go wrong:\n1. Keys leak.\n2. Rate limits.\n3. Bias."
    assert reply_budget("2", prev_reply=prev) is None
    assert reply_budget("2", prev_reply="It's 2 degrees out.") == TYPED_REPLY_TOKENS


@pytest.mark.parametrize("text", [
    "can you continue?", "could you go on with that?",
    "would you continue please", "ok can you continue",
])
def test_the_more_cue_asked_politely_lifts_the_cap(text):
    assert reply_budget(text) is None


def test_the_note_goes_with_a_typed_question_that_thinks():
    """Where the long replies were. A correction is short already, and a
    size in the note could pad it. A greeting gets the greeting note, which
    names no size."""
    assert short_turn_note("what could go wrong?", thinking=THINK_ON) == SHORT_TURN_NOTE
    assert short_turn_note("ok, push back on something I've said today",
                           thinking=THINK_ON) == SHORT_TURN_NOTE
    assert short_turn_note("hi blue", thinking=THINK_OFF) == GREETING_TURN_NOTE
    assert short_turn_note("its not lab 5", thinking=THINK_ON) == ""
    assert short_turn_note("how are you different from chat gpt?", voice=True,
                           thinking=THINK_ON) == ""
    assert short_turn_note("why is the sky blue?", kid=True, thinking=THINK_ON) == ""
    assert short_turn_note("what could go wrong?", thinking=None) == ""


def test_the_note_asks_for_a_ceiling_and_no_offer():
    """"about 100 words" is a target a one-line answer can be padded to; the
    offer to go deeper closed one reply in four on "If you want, I can…"."""
    assert "under 100 words" in SHORT_TURN_NOTE
    assert "offer" not in SHORT_TURN_NOTE.lower()


# --------------------------------------------------------------------------
# The kind of turn (spec S8): an idea gets room, small talk a reply its size
# --------------------------------------------------------------------------

IDEA_TURNS = [
    "what do you think we should cover for this topic",      # 10134
    "what do yo think?",                                      # 10136's typo
    "Do u think it’s worth fixing",                           # 10051
    "I wonder if it would be better than our current system", # 9375
    "why is that distinction so decisive?",                   # 8145
    "Why",                                                    # 9189
    "how would you grade something like that?",
    "what do you think makes a good lecture?",
    "any ideas for making the lab more hands-on?",
    "Do you really think you're a practical alternative to commercial AI systems?",
    "hi blue, what do you think of hexia?",
    "what if we skipped the install and used the browser?",
    "should we let them pick their own model?",
    # asked in so many words, with no "?"
    "thinking of using lm studio for the lab what do you think",  # 10136, short
    "I hope they like our research talk what do you think.",  # 1001
    # "actually" here is no correction
    "do you actually think it's worth it?",
    "ok, why?",
]

SOCIAL_TURNS = [
    "hi", "hi blue", "good morning.", "ok", "hmm", "cool", "never mind",
    "how are you", "how is your day going",
    "I'm doing okay. How about you?",                         # 9419
    "we are in the class rightnow",                           # 10148
    "we will do that in class",                               # 10132
    "i might take you with me to dh201 tomorrow",             # 10111
    "pretty tired, long week of teaching",
    "maybe. nori would like a long walk",
    "i had a rough day",
    "nori is here sleeping on the floor. everything is quiet",  # 9983
    "tomorrow we have dh399",                                 # 9985
    "working on dh399 today",                                 # 9105
    "good. we are on our way to dh399",                       # 9765
    "it was a good class. a few really knowledgeable students there",  # 9899
    "Felix is coming over today at 11 a.m.",                  # 3980
    "back home now after walk with nori",                     # 2946
]

NEITHER = [
    # a question for a fact, or a guess at one
    "what could go wrong?",
    "what are we doing in class today",                       # 10124
    "Okay, but where do you think we are right now?",         # 6373
    "who do you think i am",                                  # 6505
    "Which one do you think it is?",                          # 8027
    "what time do you think it is",
    "how many students do you think will come?",
    "how much is the house worth?",
    "i wonder where nori went",
    # the cause of what he reports, not a view
    "nori is barking, why",
    "Your eyes just changed color, why?",                     # 7131
    # what he wants to know is why Blue did something
    "why did you change lights to red",                       # 7727
    "why cant you access the text",                           # 6831
    "finally why did you make all those errors",              # 7767
    # a correction, or a remark that argues
    "wrong room",                                             # 10150
    "its not lab 5",                                          # 10021
    "i'm not so sure. a lot of it seems like hype to me",
    "not sure that distinction can hold up to scrutiny",      # 6885
    "looks like canada is flirting with fascism",             # 7949
    "anyways lm studio is sufficient. not a computer science class",  # 10140
    "it doesn't appear that you've updated Athena's age correctly.",  # 9229
    # a remark about Blue
    "you appear to have functional self-awareness and functional desires",  # 7363
    "you made all that up",                                   # 8631
    # a question or a request the detectors miss
    "any epiphanies about your self-understanding",           # 8235
    "if you're not neutral, what are you",                    # 6092
    "Cancel the meeting with bob",
    "i want to turn off thinking or reasoning but i cant",    # 9077
    # a class introduction stays brief
    "can you introduce this topic to the class",              # 10126
    "how would you introduce yourself to a audience of students",  # 2876
    "say hi to the students",
    # telling Blue to do something
    "focus on other aspects of yourself",                     # 7417
    "drawing on ilyenkov's texts in your library, describe who you are "
    "succinctly",                                             # 7277
    "turn off all the lights",
]


@pytest.mark.parametrize("text", IDEA_TURNS)
def test_asked_what_he_thinks_is_an_idea_turn(text):
    assert turn_kind(text) == "idea"


@pytest.mark.parametrize("text", SOCIAL_TURNS)
def test_a_greeting_an_ack_or_news_is_a_social_turn(text):
    assert turn_kind(text) == "social"


@pytest.mark.parametrize("text", NEITHER)
def test_a_question_a_correction_or_a_request_is_neither(text):
    assert turn_kind(text) == ""


def test_why_inside_a_sentence_asks_for_no_view():
    """781: a guessing game, small talk, not a view asked for."""
    assert turn_kind("you wanna take a guess as to why we named him nori.") != "idea"


@pytest.mark.parametrize("text", [
    "you made all that up",
    "not sure that distinction can hold up to scrutiny",
    "any epiphanies about your self-understanding",
])
def test_what_is_neither_gets_no_note(text):
    """The social note asks for a reply his size; a remark, pushback or a
    missed question keeps the reply of before, with no note at all."""
    for thinking in (THINK_ON, THINK_OFF):
        assert short_turn_note(text, thinking=thinking) == ""
        assert short_turn_note(text, voice=True, thinking=thinking) == ""
    assert reply_budget(text) == TYPED_REPLY_TOKENS


@pytest.mark.parametrize("text", IDEA_TURNS)
def test_an_idea_turn_gets_room_typed_but_not_spoken(text):
    """A paragraph or two with his reasons: SHORT_TURN_NOTE held "what do
    you think we should cover for this topic" to 79-93 words of plan. Spoken,
    SPOKEN REPLY's one or two sentences and its cap still hold, and the kids'
    page keeps its own short STYLE."""
    assert reply_budget(text) == IDEA_REPLY_TOKENS
    assert reply_budget(text, voice=True) == SPOKEN_REPLY_TOKENS
    assert reply_budget(text, kid=True) == TYPED_REPLY_TOKENS


def test_the_idea_room_still_lifts_for_length_asked_for():
    """The idea cap is a short message's: depth asked for lifts it."""
    assert reply_budget("what do you think, in detail?") is None
    assert reply_budget("what do you think of this https://example.org/a") is None


def test_each_kind_gets_its_note():
    assert short_turn_note("what do you think we should cover for this topic",
                           thinking=THINK_ON) == IDEA_TURN_NOTE
    # Whether the turn thinks or not: on a model that doesn't, the note is
    # what gives the reply its shape.
    assert short_turn_note("what do you think we should cover for this topic",
                           thinking=THINK_OFF) == IDEA_TURN_NOTE
    assert short_turn_note("ok", thinking=THINK_OFF) == ACK_TURN_NOTE
    assert short_turn_note("we are in the class rightnow",
                           thinking=THINK_OFF) == SOCIAL_TURN_NOTE
    # Spoken: the social note, but no idea note (SPOKEN REPLY sets its length).
    assert short_turn_note("i had a rough day", voice=True) == SOCIAL_TURN_NOTE
    assert short_turn_note("what do you think of hexia?", voice=True,
                           thinking=THINK_ON) == ""
    # The kids' page: none.
    assert short_turn_note("hi blue", kid=True) == ""
    assert short_turn_note("why is the sky blue?", kid=True, thinking=THINK_ON) == ""
    # A class introduction keeps the short note; a correction none.
    assert short_turn_note("can you introduce this topic to the class",
                           thinking=THINK_ON) == SHORT_TURN_NOTE
    assert short_turn_note("wrong room", thinking=THINK_ON) == ""


def test_the_notes_say_what_they_were_measured_saying():
    """The idea note gives a ceiling and reasons, and offers nothing; the
    social notes name no word count, which padded "hi blue" to 27-40
    words."""
    assert "under about 150 words" in IDEA_TURN_NOTE and "why" in IDEA_TURN_NOTE
    assert "offer" not in IDEA_TURN_NOTE.lower()
    for note in (SOCIAL_TURN_NOTE, GREETING_TURN_NOTE, ACK_TURN_NOTE):
        assert not any(ch.isdigit() for ch in note)
    assert "No question" in GREETING_TURN_NOTE
    assert "few words" in ACK_TURN_NOTE and "no offer" in ACK_TURN_NOTE
    assert "Nothing invented" in SOCIAL_TURN_NOTE


# One note for every social turn ("Reply to his last message at about his
# length; react first.") stopped holding: on 2026-11-16, over 81 scripted
# turns on qwen3.8-27b, "hi" got 32-42 words, "okay" 36 and "exactly" 72.
# Each kind now has its own.
@pytest.mark.parametrize("text, kind", [
    ("hi", "greeting"), ("Hi", "greeting"), ("hello", "greeting"),
    ("good morning", "greeting"), ("hi blue", "greeting"),
    ("okay", "ack"), ("ok", "ack"), ("true", "ack"), ("exactly", "ack"),
    ("Just putting the girls to bed", "news"),
    ("we are in the class rightnow", "news"),
    ("how is your day going", "news"),
    # Not social at all.
    ("what could go wrong?", ""), ("wrong room", ""),
    ("what do you think we should cover for this topic", ""),
])
def test_a_social_turn_is_a_greeting_an_acknowledgement_or_news(text, kind):
    assert social_kind(text) == kind


def test_news_past_the_short_length_keeps_the_reply_of_before():
    """Tried and not shipped (see reply_budget.ACK_TURN_NOTE's comment): a
    note for long news helped two replayed turns and lengthened a third."""
    long_news = (
        "they arrive at 3pm. stella leaves today to meet athena, who is at "
        "camp. its athena's first time at an overnight camp. me and emmy and "
        "vilda will come and meet up with stella and athena tomorrow")
    assert reply_budget(long_news) is None


# --------------------------------------------------------------------------
# The cut
# --------------------------------------------------------------------------

def test_a_reply_past_its_cap_ends_on_its_last_full_sentence():
    text = ("The digest will be confidently wrong. " * 20).strip()
    held = runaway.cut_to_length(text, 200)
    assert len(held) <= 200
    assert held.endswith("wrong.")


def test_a_cut_inside_a_list_drops_the_dangling_number():
    text = ("1. Credentials leak into a repo.\n2. The API rate-limits the class."
            "\n3. The summary invents a headline nobody wrote anywhere at all")
    held = runaway.cut_to_length(text, len(text) - 30)
    assert held == "1. Credentials leak into a repo.\n2. The API rate-limits the class."


def test_a_reply_under_its_cap_is_left_alone():
    assert runaway.cut_to_length("Short and done.", 900) == "Short and done."


BULLETS = "Here are the risks:\n" + "\n".join(
    f"- risk number {i} is that the students lose their keys" for i in range(40))


def test_a_list_without_full_stops_ends_on_its_last_whole_line():
    """No sentence end in its second half: the cut fell at the limit,
    mid-word, and the truncated reply's trim added a second "…" (the chat
    page gave "…- risk number 17 i……")."""
    held = runaway.cut_to_length(BULLETS, 946)
    assert len(held) <= 946
    assert held.endswith("lose their keys…") and not held.endswith("……")
    assert runaway.trim_runaway(held, truncated=True) == held


def test_a_paragraph_without_full_stops_ends_on_a_whole_word():
    text = ("Here are the risks you would want to think about: "
            + "students lose track of credentials and keys, " * 40)
    held = runaway.cut_to_length(text, 946)
    assert len(held) <= 946
    assert held.endswith("…") and held[:-1].split()[-1] in text.split()
    assert runaway.trim_runaway(held, truncated=True) == held


# --------------------------------------------------------------------------
# The request
# --------------------------------------------------------------------------

@pytest.fixture
def fresh(monkeypatch):
    """No cached refusal, no budget lookup over HTTP."""
    monkeypatch.setattr(bt, "_REASONING_REFUSED_BY", set())
    monkeypatch.setattr(bt, "_lm_loaded_model", {"id": "qwen/qwen3.8-27b"})
    monkeypatch.setattr(bt, "_lm_input_budget", lambda: 100_000)


def _payload(thinking, reply_cap, **kw):
    kw.setdefault("include_tools", False)
    kw.setdefault("force_tool", None)
    return bt._lm_studio_payload([{"role": "user", "content": "why?"}],
                                 iteration=1, tool_scope="full",
                                 thinking=thinking, reply_cap=reply_cap, **kw)


def test_the_allowance_goes_on_top_of_the_cap(fresh):
    assert _payload(THINK_ON, 220)["max_tokens"] == 220 + THINKING_ALLOWANCE_TOKENS
    assert _payload(THINK_OFF, 220)["max_tokens"] == 220
    assert _payload(THINK_OFF, None)["max_tokens"] == bt._chat_max_tokens()


@pytest.mark.parametrize("tool,cap", [
    ("create_document", bt._LONG_ARGUMENT_MAX_TOKENS),
    ("create_reminder", bt._FORCED_SHORT_MAX_TOKENS),
])
def test_a_forced_call_keeps_its_own_room(fresh, tool, cap):
    payload = _payload(THINK_ON, 220, include_tools=True, force_tool=tool)
    assert payload["max_tokens"] == cap


def test_a_tool_that_carries_a_body_lifts_the_cap(fresh, monkeypatch):
    """A selector tie can offer send_gmail or create_document beside the
    reflex tools; at 220 tokens their call would be cut off mid-JSON."""
    def payload():
        return bt._lm_studio_payload(
            [{"role": "user", "content": "send it to stella"}], include_tools=True,
            force_tool=None, iteration=1, tool_scope="reflex", thinking=THINK_OFF,
            reply_cap=220)

    monkeypatch.setattr(bt._TURN_OFFER, "tools", (), raising=False)
    assert payload()["max_tokens"] == 220
    monkeypatch.setattr(bt._TURN_OFFER, "tools", ("send_gmail",), raising=False)
    assert payload()["max_tokens"] == bt._chat_max_tokens()


def _reply(content, finish_reason="stop", reasoning=0):
    return {"choices": [{"message": {"role": "assistant", "content": content},
                         "finish_reason": finish_reason}],
            "usage": {"prompt_tokens": 9000, "completion_tokens": reasoning + 50,
                      "completion_tokens_details": {"reasoning_tokens": reasoning}}}


LONG = " ".join(f"Point {i} is a whole sentence about what could go wrong."
                for i in range(40))


def test_a_thinking_reply_past_the_cap_is_held_to_it(fresh, monkeypatch, capsys):
    """Thinking, max_tokens is the cap plus 1,536: the words have room to run
    on, so they are held to the cap as well, at a sentence end."""
    sent = []

    def post(payload, timeout=120):
        sent.append(dict(payload))
        return _reply(LONG, reasoning=400)

    monkeypatch.setattr(bt, "_post_to_model", post)
    result = bt.call_lm_studio([{"role": "user", "content": "what could go wrong?"}],
                               include_tools=False, thinking=THINK_ON,
                               reply_cap=TYPED_REPLY_TOKENS)

    text = result["choices"][0]["message"]["content"]
    assert sent[0]["max_tokens"] == TYPED_REPLY_TOKENS + THINKING_ALLOWANCE_TOKENS
    assert len(text) <= visible_chars(TYPED_REPLY_TOKENS)
    assert text.endswith("wrong.") and text.startswith("Point 0")
    assert result["choices"][0]["finish_reason"] == "length"
    assert "[LENGTH] reply held to its cap" in capsys.readouterr().out


def test_a_model_that_refused_the_switch_keeps_its_room(fresh, monkeypatch):
    """Without reasoning_effort it may think by its own default, inside
    max_tokens: 220 tokens could all go to that. The words are held to the
    cap instead."""
    bt._REASONING_REFUSED_BY.add("qwen/qwen3.8-27b")
    sent = []

    def post(payload, timeout=120):
        sent.append(dict(payload))
        return _reply(LONG)

    monkeypatch.setattr(bt, "_post_to_model", post)
    result = bt.call_lm_studio([{"role": "user", "content": "what could go wrong?"}],
                               include_tools=False, thinking=THINK_ON,
                               reply_cap=TYPED_REPLY_TOKENS)
    assert "reasoning_effort" not in sent[0]
    assert sent[0]["max_tokens"] == bt._chat_max_tokens()
    assert len(result["choices"][0]["message"]["content"]) <= visible_chars(
        TYPED_REPLY_TOKENS)


def test_without_a_cap_a_long_reply_is_untouched(fresh, monkeypatch):
    monkeypatch.setattr(bt, "_post_to_model",
                        lambda payload, timeout=120: _reply(LONG, reasoning=400))
    result = bt.call_lm_studio([{"role": "user", "content": "go on"}],
                               include_tools=False, thinking=THINK_ON)
    assert result["choices"][0]["message"]["content"] == LONG


def test_a_reply_the_reasoning_starved_is_asked_again_without_thinking(
        fresh, monkeypatch, capsys):
    """With the cap, the reasoning has 1,536 tokens; two of the harness's
    short turns reasoned for 1,945 and 2,062. That reply would be empty."""
    sent = []

    def post(payload, timeout=120):
        sent.append(dict(payload))
        if len(sent) == 1:
            return _reply("", finish_reason="length", reasoning=1756)
        return _reply("A few things, mostly the email step.")

    monkeypatch.setattr(bt, "_post_to_model", post)
    bt._lm_turn_reset()
    result = bt.call_lm_studio([{"role": "user", "content": "any ideas?"}],
                               include_tools=False, thinking=THINK_ON,
                               reply_cap=TYPED_REPLY_TOKENS)

    assert result["choices"][0]["message"]["content"] == (
        "A few things, mostly the email step.")
    assert [(p["reasoning_effort"], p["max_tokens"]) for p in sent] == [
        ("low", TYPED_REPLY_TOKENS + THINKING_ALLOWANCE_TOKENS),
        ("none", TYPED_REPLY_TOKENS)]
    assert "asking again without thinking" in capsys.readouterr().out
    assert "2 calls" in bt._lm_turn_summary()


AFTER_SEARCH = [
    {"role": "user", "content": "wrong room"},
    {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {
            "name": "search_documents",
            "arguments": '{"query": "DH201 room location lecture hall"}'}}]},
    {"role": "tool", "tool_call_id": "c1", "name": "search_documents",
     "content": "[DH201_AL_2026F.docx] Wednesday 10:00am - 12:50pm in SB107."},
    {"role": "user", "content": "[Respond now using the tool results above. "
                                "No more tool calls.]"},
]


def test_an_answer_after_a_tool_that_the_reasoning_starved_is_asked_again(
        fresh, monkeypatch, capsys):
    """#10151, 10-07: the answer after "wrong room"'s search has no cap, and
    qwen3.6-35b-a3b reasoned for 12,166 characters and wrote nothing. Only a
    short message's reply was asked again, so the empty draft went on to the
    guards. Asked again without thinking, it keeps the chat cap and the same
    messages, the search's results among them."""
    sent = []

    def post(payload, timeout=120):
        sent.append(dict(payload))
        if len(sent) == 1:
            return _reply("", finish_reason="length", reasoning=3584)
        return _reply("My mistake — DH201 meets in SB107, not DAWB 2-138.")

    monkeypatch.setattr(bt, "_post_to_model", post)
    bt._lm_turn_reset()
    result = bt.call_lm_studio(AFTER_SEARCH, include_tools=False, iteration=2,
                               thinking=THINK_ON)

    assert result["choices"][0]["message"]["content"].startswith("My mistake")
    assert [(p["reasoning_effort"], p["max_tokens"]) for p in sent] == [
        ("low", bt._chat_max_tokens() + THINKING_ALLOWANCE_TOKENS),
        ("none", bt._chat_max_tokens())]
    assert sent[1]["messages"] == sent[0]["messages"]
    assert "SB107" in sent[1]["messages"][2]["content"]
    assert "asking again without thinking" in capsys.readouterr().out
    # What an empty draft would be asked again from (reply_guards).
    last = bt._LM_TURN.last_call
    assert last["messages"] is sent[1]["messages"]
    assert (last["max_tokens"], last["visible"]) == (bt._chat_max_tokens(), None)


def _overflow():
    import requests
    response = requests.models.Response()
    response.status_code = 400
    response._content = (b'{"error":"request (9100 tokens) exceeds the available '
                         b'context size (8192 tokens)"}')
    return requests.HTTPError("400 Client Error", response=response)


def test_an_answer_sent_again_after_an_overflow_is_the_turn_s_last_call(
        fresh, monkeypatch, tmp_path):
    """Trimmed and sent again, the answer after the search was returned
    straight away: an empty one would have been asked for again from the
    call before it, the forced search, without its results (S1 review)."""
    monkeypatch.chdir(tmp_path)        # a failed recovery writes a dump here
    sent = []

    def post(payload, timeout=120):
        sent.append(payload)
        if len(sent) == 1:
            raise _overflow()
        return _reply("My mistake — DH201 meets in SB107, not DAWB 2-138.")

    monkeypatch.setattr(bt, "_post_to_model", post)
    bt._lm_turn_reset()
    forced = {"messages": AFTER_SEARCH[:1], "max_tokens": 512, "visible": None}
    bt._LM_TURN.last_call = forced
    earlier = [{"role": role, "content": f"Earlier {role} turn. " + "x" * 2400}
               for _ in range(6) for role in ("user", "assistant")]
    result = bt.call_lm_studio(earlier + AFTER_SEARCH, include_tools=False,
                               iteration=2, thinking=THINK_ON)

    assert result["choices"][0]["message"]["content"].startswith("My mistake")
    assert len(sent[1]["messages"]) < len(earlier + AFTER_SEARCH), "not trimmed"
    last = bt._LM_TURN.last_call
    assert last is not forced
    assert last["messages"] is sent[1]["messages"]
    assert any("SB107" in str(m.get("content")) for m in last["messages"])
    assert "1 call" in bt._lm_turn_summary()


def test_an_answer_after_a_tool_that_had_words_is_not_asked_again(fresh, monkeypatch):
    """No cap to hold it to: words cut off by max_tokens are an answer, not
    a starved one."""
    sent = []

    def post(payload, timeout=120):
        sent.append(payload)
        return _reply(LONG, finish_reason="length", reasoning=1500)

    monkeypatch.setattr(bt, "_post_to_model", post)
    result = bt.call_lm_studio(AFTER_SEARCH, include_tools=False, iteration=2,
                               thinking=THINK_ON)
    assert len(sent) == 1
    assert result["choices"][0]["message"]["content"] == LONG


def _call(arguments, finish_reason):
    return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function",
         "function": {"name": "web_search", "arguments": arguments}}]},
        "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 9000, "completion_tokens": 1756,
                  "completion_tokens_details": {"reasoning_tokens": 1700}}}


def test_a_tool_call_the_reasoning_cut_off_is_asked_again_without_thinking(
        fresh, monkeypatch):
    """Before the cap a thinking turn had 3,584 tokens, now 1,756. A reflex
    call after 1,700 tokens of reasoning was cut mid-arguments, and the loop
    answers a cut call with "[System: that was cut off at the length
    limit…]"."""
    monkeypatch.setattr(bt._TURN_OFFER, "tools", (), raising=False)
    sent = []

    def post(payload, timeout=120):
        sent.append(dict(payload))
        if len(sent) == 1:
            return _call('{"query": "autog', "length")
        return _call('{"query": "autogpt harness"}', "tool_calls")

    monkeypatch.setattr(bt, "_post_to_model", post)
    result = bt.call_lm_studio([{"role": "user", "content": "is autogpt still around?"}],
                               include_tools=True, tool_scope="reflex",
                               thinking=THINK_ON, reply_cap=TYPED_REPLY_TOKENS)

    choice = result["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert json.loads(choice["message"]["tool_calls"][0]["function"]["arguments"]) == {
        "query": "autogpt harness"}
    assert [(p["reasoning_effort"], p["max_tokens"]) for p in sent] == [
        ("low", TYPED_REPLY_TOKENS + THINKING_ALLOWANCE_TOKENS),
        ("none", TYPED_REPLY_TOKENS)]


def test_a_reply_that_stopped_short_is_not_asked_again(fresh, monkeypatch):
    """Over a third of the cap written: a shorter answer, ended on its last
    full sentence, not a retry."""
    sent = []
    words = "The email step is the risky one. Then the rate limits on the "

    def post(payload, timeout=120):
        sent.append(payload)
        return _reply(words * 6, finish_reason="length", reasoning=1500)

    monkeypatch.setattr(bt, "_post_to_model", post)
    result = bt.call_lm_studio([{"role": "user", "content": "any ideas?"}],
                               include_tools=False, thinking=THINK_ON,
                               reply_cap=TYPED_REPLY_TOKENS)
    assert len(sent) == 1
    assert result["choices"][0]["message"]["content"].endswith("risky one.")


class _FakeResponse:
    status_code = 200

    def __init__(self, lines):
        self._lines = lines
        self.read = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_lines(self):
        for line in self._lines:
            self.read += 1
            yield line


def test_the_stream_stops_once_the_words_pass_the_cap(monkeypatch):
    """The reasoning streams as reasoning_content and is not counted; the
    words are, and the model is not left to run on for another 1,500
    tokens."""
    pieces = [{"choices": [{"delta": {"reasoning_content": "Let me think. " * 50}}]}]
    pieces += [{"choices": [{"delta": {"content": f"Sentence {i} is short. "}}]}
               for i in range(200)]
    lines = [b"data: " + json.dumps(p).encode() for p in pieces] + [b"data: [DONE]"]
    response = _FakeResponse(lines)
    monkeypatch.setattr(bt.requests, "post", lambda *a, **k: response)

    seen = []
    result = bt._stream_from_model({"messages": []}, seen.append, visible_limit=300)

    text = result["choices"][0]["message"]["content"]
    assert 300 < len(text) < 340
    assert result["choices"][0]["finish_reason"] == "length"
    assert response.read < 40, "the stream ran on past the cap"


# --------------------------------------------------------------------------
# The chat page
# --------------------------------------------------------------------------

def _user_text(payload):
    return next(m["content"] for m in reversed(payload["messages"])
                if m.get("role") == "user")


def test_a_short_question_is_capped_and_noted(chat):
    chat.ask("what could go wrong?")
    payload = chat.model.main[-1]
    assert payload["max_tokens"] == TYPED_REPLY_TOKENS + THINKING_ALLOWANCE_TOKENS
    assert _user_text(payload).endswith(f"what could go wrong?\n\n[{SHORT_TURN_NOTE}]")
    # Not in the system message: STYLE stays the last thing there.
    system = payload["messages"][0]["content"]
    assert SHORT_TURN_NOTE not in system
    # The user's words alone are stored and replayed.
    assert SHORT_TURN_NOTE not in json.dumps(chat.saved)


def test_a_greeting_is_capped_with_the_greeting_note(chat):
    """The greeting fast path pins it too."""
    chat.ask("hi blue")
    payload = chat.model.main[-1]
    assert payload["max_tokens"] == TYPED_REPLY_TOKENS
    assert _user_text(payload) == f"hi blue\n\n[{GREETING_TURN_NOTE}]"


@pytest.mark.parametrize("text, note", [
    ("ok", ACK_TURN_NOTE), ("we are in the class rightnow", SOCIAL_TURN_NOTE)])
def test_an_ack_or_news_gets_its_note(chat, text, note):
    """"ok" after an idea got 28-64 words that carried the idea on (the
    10-05 harness's short_acks[2], replayed); with a note, 10-25."""
    chat.ask(text)
    payload = chat.model.main[-1]
    assert payload["max_tokens"] == TYPED_REPLY_TOKENS
    assert _user_text(payload) == f"{text}\n\n[{note}]"
    assert note not in payload["messages"][0]["content"]
    assert note not in json.dumps(chat.saved)


@pytest.mark.parametrize("text", [
    "you appear to have functional self-awareness and functional desires",
    "looks like canada is flirting with fascism",
])
def test_a_remark_is_capped_with_no_note(chat, text):
    """7363, 7949: no social note asking for a reply his size."""
    chat.ask(text)
    payload = chat.model.main[-1]
    assert payload["max_tokens"] - bt._thinking_allowance(payload) == TYPED_REPLY_TOKENS
    assert _user_text(payload) == text


def test_a_spoken_social_turn_gets_the_social_note(chat):
    chat.ask("i had a rough day", voice=True)
    payload = chat.model.main[-1]
    assert payload["max_tokens"] == SPOKEN_REPLY_TOKENS
    assert _user_text(payload).endswith(f"[{SOCIAL_TURN_NOTE}]")


def test_an_idea_turn_gets_its_room_and_note(chat):
    """#10134: "what do you think we should cover for this topic" was capped
    at 220 tokens under SHORT_TURN_NOTE (79-93 words of plan, replayed on
    qwen3.8-27b). The reasoning allowance goes on top of its own cap."""
    chat.ask("what do you think we should cover for this topic")
    payload = chat.model.main[-1]
    assert payload["reasoning_effort"] == "low"
    assert payload["max_tokens"] == IDEA_REPLY_TOKENS + THINKING_ALLOWANCE_TOKENS
    assert _user_text(payload).endswith(
        f"what do you think we should cover for this topic\n\n[{IDEA_TURN_NOTE}]")
    assert IDEA_TURN_NOTE not in payload["messages"][0]["content"]
    assert IDEA_TURN_NOTE not in json.dumps(chat.saved)


def test_an_idea_reply_is_held_to_the_idea_cap(chat):
    chat.model.queue(LONG)
    reply = reply_of(chat.ask("what do you think makes a good lecture?"))
    assert visible_chars(TYPED_REPLY_TOKENS) < len(reply) <= visible_chars(
        IDEA_REPLY_TOKENS)
    assert reply.endswith("wrong.")


def test_a_spoken_idea_turn_keeps_the_spoken_cap_and_no_note(chat):
    chat.ask("what do you think makes a good lecture?", voice=True)
    payload = chat.model.main[-1]
    assert payload["max_tokens"] - bt._thinking_allowance(payload) == SPOKEN_REPLY_TOKENS
    assert IDEA_TURN_NOTE not in _user_text(payload)


def test_the_kids_page_keeps_the_short_cap_and_no_note(chat):
    chat.client.post("/v1/chat/completions", json={
        "messages": [{"role": "user", "content": "why do you think dogs bark?"}],
        "robot": "blue"}, headers={"X-Blue-Device": "ipad"})
    payload = chat.model.main[-1]
    assert payload["max_tokens"] - bt._thinking_allowance(payload) == TYPED_REPLY_TOKENS
    text = _user_text(payload)
    assert IDEA_TURN_NOTE not in text and SOCIAL_TURN_NOTE not in text


def test_an_idea_turn_the_reasoning_starved_is_asked_again_with_its_room(
        fresh, monkeypatch):
    """The retry without thinking keeps the turn's own cap, not 220."""
    sent = []

    def post(payload, timeout=120):
        sent.append(dict(payload))
        if len(sent) == 1:
            return _reply("", finish_reason="length", reasoning=1986)
        return _reply("Start with why local matters, then one clean run.")

    monkeypatch.setattr(bt, "_post_to_model", post)
    bt._lm_turn_reset()
    bt.call_lm_studio([{"role": "user", "content": "what should we cover?"}],
                      include_tools=False, thinking=THINK_ON,
                      reply_cap=IDEA_REPLY_TOKENS)
    assert [(p["reasoning_effort"], p["max_tokens"]) for p in sent] == [
        ("low", IDEA_REPLY_TOKENS + THINKING_ALLOWANCE_TOKENS),
        ("none", IDEA_REPLY_TOKENS)]


def test_a_spoken_question_is_capped_without_the_note(chat):
    chat.ask("how are you different from chat gpt?", voice=True)
    payload = chat.model.main[-1]
    assert payload["max_tokens"] == SPOKEN_REPLY_TOKENS + THINKING_ALLOWANCE_TOKENS
    assert SHORT_TURN_NOTE not in _user_text(payload)


@pytest.mark.parametrize("text,body", [
    ("pourquoi tu dis ça?", {}),
    ("what could go wrong?", {"language": "fr"}),
])
def test_a_turn_in_another_language_gets_the_cap_without_the_english_note(
        chat, text, body):
    chat.ask(text, **body)
    payload = chat.model.main[-1]
    assert payload["max_tokens"] - bt._thinking_allowance(payload) == TYPED_REPLY_TOKENS
    assert SHORT_TURN_NOTE not in _user_text(payload)


@pytest.mark.parametrize("text", ["go on", "write me a letter to the dean",
                                  "what were those ideas?"])
def test_asking_for_length_on_the_chat_page_lifts_both(chat, text):
    chat.model.queue("Here it is.")
    chat.ask(text)
    payload = chat.model.main[-1]
    assert payload["max_tokens"] in (bt._chat_max_tokens(),
                                     bt._chat_max_tokens() + THINKING_ALLOWANCE_TOKENS)
    assert SHORT_TURN_NOTE not in _user_text(payload)


def test_accepting_an_offer_of_real_work_lifts_the_cap(chat):
    payload = {"messages": [
        {"role": "user", "content": "i need something for friday's lab"},
        {"role": "assistant", "content": "Want me to sketch a lesson plan around it?"},
        {"role": "user", "content": "sure"}], "robot": "blue"}
    chat.client.post("/v1/chat/completions", json=payload)
    assert chat.model.main[-1]["max_tokens"] in (
        bt._chat_max_tokens(), bt._chat_max_tokens() + THINKING_ALLOWANCE_TOKENS)


def _after(chat, question, reply, turn):
    return chat.client.post("/v1/chat/completions", json={"messages": [
        {"role": "user", "content": question},
        {"role": "assistant", "content": reply},
        {"role": "user", "content": turn}], "robot": "blue"})


@pytest.mark.parametrize("question,offer,turn", [
    ("can you save the transcript of my talk to the library?",
     TRANSCRIPT_OFFER, "Yeah, okay."),                                   # 5544
    ("what do I need for the reading report?", MENU_OFFER, "1"),         # 5356
    ("who are you?", LONGER_OFFER, "yes a longer one"),                  # 5838
])
def test_a_go_ahead_on_the_chat_page_is_not_capped(chat, question, offer, turn):
    """Each was sent with max_tokens 220 and no reasoning."""
    _after(chat, question, offer, turn)
    payload = chat.model.main[-1]
    assert payload["max_tokens"] - bt._thinking_allowance(payload) == bt._chat_max_tokens()
    assert SHORT_TURN_NOTE not in _user_text(payload)


def test_can_you_continue_keeps_the_more_cue_and_no_cap(chat):
    """The note was pinned before the "more" cue read the turn, and the cue
    reads nothing over 60 characters: "can you continue?" lost "[This asks
    for MORE…]", the fix for the 2026-07-10 re-greeting, and got the cap."""
    _after(chat, "what is an AI agent?",
           "An agent is a model in a loop that can call tools. It plans, acts, "
           "and checks.", "can you continue?")
    payload = chat.model.main[-1]
    words = _user_text(payload)
    assert "[This asks for MORE" in words and words.endswith("can you continue?")
    assert SHORT_TURN_NOTE not in words
    assert payload["max_tokens"] - bt._thinking_allowance(payload) == bt._chat_max_tokens()


def test_the_note_is_pinned_after_the_more_cue_has_read_the_turn(chat, monkeypatch):
    """Whatever the cue makes of a capped turn, it reads the user's words."""
    seen = []
    real = bt._continuation_cue
    monkeypatch.setattr(bt, "_continuation_cue",
                        lambda text: seen.append(text) or real(text))
    _after(chat, "what is an AI agent?", "A model in a loop.", "what could go wrong?")
    assert seen and all(SHORT_TURN_NOTE not in text for text in seen)
    assert _user_text(chat.model.main[-1]).endswith(f"[{SHORT_TURN_NOTE}]")


def test_a_tie_that_offers_a_body_tool_is_neither_capped_nor_noted(
        chat, monkeypatch, capsys):
    """_lm_studio_payload never applied the cap there (send_gmail's call
    would be cut off mid-JSON), but the log said "reply cap 220t" and the
    note was pinned."""
    monkeypatch.setattr(bt._TURN_OFFER, "tools", (), raising=False)

    def choose(conversation_messages, last_user_message, **kw):
        bt._TURN_OFFER.tools = ("send_gmail", "create_reminder")
        return bt._ChatToolChoice(detect_msg=last_user_message)

    monkeypatch.setattr(bt, "_chat_choose_tool", choose)
    chat.ask("what could go wrong?")
    payload = chat.model.main[-1]
    out = capsys.readouterr().out
    assert payload["max_tokens"] - bt._thinking_allowance(payload) == bt._chat_max_tokens()
    assert SHORT_TURN_NOTE not in _user_text(payload)
    assert "send_gmail is offered — no reply cap" in out
    assert "reply cap 220t" not in out and "capped at" not in out


def test_a_reply_after_a_tool_has_run_is_not_capped(chat):
    """The model reached for a reflex tool itself: its answer is what the
    tool brought back, so only the first call has the cap."""
    chat.model.queue(
        {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {
                "name": "get_weather", "arguments": json.dumps({})}}]},
            "finish_reason": "tool_calls"}]},
        "Cloudy, 12 degrees.")
    chat.ask("should i bring a jacket?")

    assert [c["tool"] for c in chat.executed] == ["get_weather"]
    first, last = chat.model.main[0], chat.model.main[-1]
    assert first["max_tokens"] - bt._thinking_allowance(first) == TYPED_REPLY_TOKENS
    assert last["max_tokens"] - bt._thinking_allowance(last) == bt._chat_max_tokens()


def test_a_forced_tool_turn_is_not_capped(chat):
    chat.model.queue("Sent — Stella has your hello.")
    chat.ask("send an email to stella")
    assert all(p["max_tokens"] - bt._thinking_allowance(p) != TYPED_REPLY_TOKENS
               for p in chat.model.main)


def test_a_long_reply_on_the_chat_page_ends_within_the_cap(chat):
    chat.model.queue(LONG)
    reply = reply_of(chat.ask("what could go wrong?"))
    assert len(reply) <= visible_chars(TYPED_REPLY_TOKENS)
    assert reply.endswith("wrong.")


def test_a_long_list_on_the_chat_page_ends_on_a_whole_line(chat):
    """It came back "…- risk number 17 i……"."""
    chat.model.queue(BULLETS)
    reply = reply_of(chat.ask("what could go wrong?"))
    assert len(reply) <= visible_chars(TYPED_REPLY_TOKENS)
    assert reply.endswith("lose their keys…") and not reply.endswith("……")


def test_panel_has_no_cap(chat):
    """Panel calls process_with_tools with its own length contract."""
    bt.process_with_tools([{"role": "user", "content": "what could go wrong?"}],
                          user_name="Alex", voice=True)
    payload = chat.model.main[-1]
    assert payload["max_tokens"] == bt._chat_max_tokens()
    assert SHORT_TURN_NOTE not in _user_text(payload)


# --------------------------------------------------------------------------
# A guard's regeneration
# --------------------------------------------------------------------------

BOILERPLATE = ("As a large language model developed by OpenAI, I don't have a "
               "body, but yes, autoGPT is a kind of harness.")
LONG_RETRY = " ".join(f"Point {i} is a whole sentence about autoGPT as a harness."
                      for i in range(40))


def _system(payload):
    return next(m["content"] for m in payload["messages"] if m.get("role") == "system")


def test_a_retry_keeps_the_turns_system_message_cap_and_note(chat):
    """Whole-branch review: the identity guard's retry of "is autoGPT a type
    of harness" ran at 900 tokens on the memory blocks under the persona
    line: no STYLE, ENDINGS or <now>, no short-message note, and 240 words
    shipped."""
    chat.model.queue(BOILERPLATE, LONG_RETRY)
    reply = reply_of(chat.ask("is autoGPT a type of harness"))
    first, retry = chat.model.payloads[0], chat.model.payloads[1]
    assert _system(retry) == _system(first)
    assert _system(retry).rstrip().endswith(_system(first).rstrip()[-200:])
    assert "STYLE:" in _system(retry)
    assert retry["max_tokens"] <= TYPED_REPLY_TOKENS
    # The live turn: the user's words, the short-message note beside them,
    # then the guard's note (the rejected draft is not a turn of its own).
    live = [m["content"] for m in retry["messages"] if m.get("role") == "user"][-1]
    assert live.startswith("is autoGPT a type of harness")
    assert f"[{SHORT_TURN_NOTE}]\n\n[Internal check, not from the user" in live
    assert "OpenAI" not in reply
    assert len(reply) <= visible_chars(TYPED_REPLY_TOKENS)
    assert reply.endswith("harness.")


def test_a_retry_of_an_idea_turn_keeps_its_cap_and_note(chat):
    chat.model.queue("As a large language model developed by OpenAI, I don't "
                     "have a body, but a good lecture leaves a gap.", LONG_RETRY)
    reply = reply_of(chat.ask("what do you think makes a good lecture?"))
    retry = chat.model.payloads[1]
    assert TYPED_REPLY_TOKENS < retry["max_tokens"] <= IDEA_REPLY_TOKENS
    live = [m["content"] for m in retry["messages"] if m.get("role") == "user"][-1]
    assert f"[{IDEA_TURN_NOTE}]\n\n[Internal check, not from the user" in live
    assert "OpenAI" not in reply
    assert len(reply) <= visible_chars(IDEA_REPLY_TOKENS)


def test_a_spoken_retry_keeps_spoken_reply_and_its_cap(chat):
    chat.model.queue("As a large language model developed by OpenAI, I don't "
                     "have a body or tastes.", LONG_RETRY)
    reply = reply_of(chat.ask("what's your favorite music?", voice=True))
    retry = chat.model.payloads[1]
    assert "SPOKEN REPLY" in _system(retry)[-1200:]
    assert retry["max_tokens"] <= SPOKEN_REPLY_TOKENS
    assert len(reply) <= visible_chars(SPOKEN_REPLY_TOKENS)


def test_an_uncapped_retry_keeps_its_room(chat):
    chat.model.queue(BOILERPLATE, "AutoGPT is a harness: it loops a model "
                     "through goals and tools.")
    chat.ask("explain in detail whether autoGPT is a type of harness")
    retry = chat.model.payloads[1]
    assert _system(retry) == _system(chat.model.payloads[0])
    assert retry["max_tokens"] > TYPED_REPLY_TOKENS


def test_a_retry_with_no_turn_behind_it_still_asks_for_a_short_reply(
        chat, monkeypatch):
    """With no turn system message (a grounded reply), a retry runs under
    the persona line alone, and Blue's has set no length since 10-07: "Keep
    responses brief and natural" left it (S2 review). The retry says it;
    Hexia's and Casper's lines already do."""
    from blue.server import turn_completion as tc
    stub = type(chat.model)
    call = stub.__call__

    def no_turn_system(self, payload, timeout=120, main=False):
        result = call(self, payload, timeout, main)
        bt._LM_TURN.system = None
        return result

    monkeypatch.setattr(stub, "__call__", no_turn_system)
    chat.model.queue(BOILERPLATE, "AutoGPT is a harness.")
    chat.ask("is autoGPT a type of harness")
    retry = _system(chat.model.payloads[1])
    assert retry.startswith(bt.ROBOTS["blue"]["persona_line"]
                            + " " + tc._PERSONA_ONLY_LENGTH)
    for robot in ("hexia", "pico"):
        assert tc._PERSONA_LENGTH_RE.search(bt.ROBOTS[robot]["persona_line"])


# --------------------------------------------------------------------------
# A yes to an offer, by the same test as the cap
# --------------------------------------------------------------------------

def _system_after(prev_reply, answer):
    thread = [{"role": "user", "content": "i finally finished the grant draft"},
              {"role": "assistant", "content": prev_reply},
              {"role": "user", "content": answer}]
    return bt.build_dynamic_system_message(
        thread, bt.build_system_preamble(robot_name="Blue"), robot="blue")["content"]


@pytest.mark.parametrize("prev_reply,answer", [
    # thread6 and thread3 of the whole-branch review: nothing was offered
    ("Nice, that's a big one off the list. Which part fought you hardest?",
     "yeah the budget"),
    ("That sounds like a long one, after a full day of teaching. Was it the "
     "lecture?", "yeah long day"),
    ("That sounds like a long one, after a full day of teaching. Was it the "
     "lecture?", "yes"),
])
def test_an_answer_to_his_question_is_no_yes_to_an_offer(prev_reply, answer):
    """The system note said "says YES to your previous offer or question …
    Do what you offered, fully" while the turn was capped and noted "at
    about his length", and the anti-repetition list was dropped."""
    assert reply_budget(answer, prev_reply=prev_reply) is not None
    text = _system_after(prev_reply, answer)
    assert "CONTINUE, DON'T RESTART" not in text
    assert "You ALREADY said the following" in text


@pytest.mark.parametrize("prev_reply,answer", [
    ("I could sketch the budget justification next. Want me to draft it?", "yes"),
    ("The syllabus has the rubric for it. Would you like me to pull it up?",
     "sure, go ahead"),
    ("If you'd like, I can outline the narrative section the same way.",
     "yeah the narrative"),
])
def test_a_yes_to_an_offer_still_continues_it(prev_reply, answer):
    assert reply_budget(answer, prev_reply=prev_reply) is None
    text = _system_after(prev_reply, answer)
    assert "says YES to your previous offer" in text
    assert "You ALREADY said the following" not in text
